import { useEffect, useState } from 'react';
import type { StageKey } from '../constants/stages';
import type { Task, TaskPhase } from '../types/task';
import { executing, formatElapsed, issueAdvice, phaseDetail, phaseLabels, progressLabel } from '../utils/executionProgress';

type Navigate = (stage: StageKey) => void;

export function Elapsed({ start, deadline }: { start?: string | null; deadline?: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  if (!start) return null;
  const elapsed = Math.max(0, now - Date.parse(start));
  return <span className="execution-elapsed">
    {formatElapsed(elapsed)}
    {deadline && elapsed >= deadline * 800
      ? <strong> · {elapsed >= deadline * 1000 ? '等待超时结果同步' : '接近超时'}</strong> : null}
  </span>;
}

export function PhaseList({ phases, finished, active }: {
  phases: TaskPhase[];
  finished?: string | null;
  active?: boolean;
}) {
  return <ol className="phase-list">
    {phases.map((step, index) => {
      const end = phases[index + 1]?.started_at || finished;
      const detail = phaseDetail(step);
      return <li key={index} className={!end && active ? 'current' : ''}>
        <span>{phaseLabels[step.phase] ?? step.phase}</span>
        {end ? <time>{formatElapsed(Date.parse(end) - Date.parse(step.started_at))}</time>
          : active && <Elapsed start={step.started_at} />}
        {detail && <small>{detail}</small>}
      </li>;
    })}
  </ol>;
}

export function ProblemAdvice({ task, onNavigate, onSelect, onRecover }: {
  task: Task;
  onNavigate: Navigate;
  onSelect?: (taskId: string) => void;
  onRecover?: (taskId: string, attempt?: number) => void;
}) {
  const advice = issueAdvice(task);
  return <div className="problem-advice">
    <strong>{task.task_id} · {advice.title}</strong>
    <span>{advice.detail}</span>
    <div className="btn-row">
      {onSelect && <button className="btn sm" onClick={() => onSelect(task.task_id)}>查看节点</button>}
      {advice.stage !== 'orchestrate' && <button className="btn sm" onClick={() => onNavigate(advice.stage)}>{advice.action}</button>}
      {onRecover && task.can_recover && <button className="btn sm" onClick={() => onRecover(task.task_id)}>
        重新排队 {task.task_id}
      </button>}
      {onRecover && task.can_reconcile_timeout && <button className="btn sm" onClick={() => {
        if (window.confirm(`已核对 ${task.task_id} 第 ${task.attempt_id} 次调用，确认重新排队？原请求可能已计费，再次调用可能重复计费。系统会先检查调用记录与文件，排队后点击「运行至完成」继续。`)) {
          onRecover(task.task_id, task.attempt_id);
        }
      }}>核对后重新排队 {task.task_id}</button>}
    </div>
  </div>;
}

const guide: [StageKey, string, string][] = [
  ['requirements', '需求理解有偏差', '需求与方案'],
  ['spec', '接口或设计边界不对', '规格与计划'],
  ['orchestrate', '修改任务、依赖或验收条件', '编排与执行'],
  ['agents', '查看失败测试或给待执行节点留言', 'Agent 执行'],
  ['overview', '模型超时、限流或密钥失效', '项目总览 · 模型设置'],
  ['observation', '定位慢请求与重试', '观测与回溯'],
];

interface MonitorProps {
  tasks: Task[];
  onSelect: (taskId: string) => void;
  onNavigate: Navigate;
  onRecover?: (taskId: string, attempt?: number) => void;
  stale?: boolean;
}

export function ExecutionMonitor({ tasks, onSelect, onNavigate, onRecover, stale }: MonitorProps) {
  const live = tasks.filter(executing);
  const problems = tasks.filter((t) => t.status === 'FAILED' || (t.status === 'BLOCKED'
    && !t.blocked_reason?.startsWith('upstream_failed:') && !['decision_route_not_taken', 'requirement_removed'].includes(t.blocked_reason ?? '')));
  if (!tasks.length) return null;
  return <section className="execution-monitor" aria-label="执行进度">
    <div className="monitor-head">
      <strong>{stale ? '同步中断 · 最近快照' : live.length ? `执行中 · ${live.length} 个节点` : '执行进度'}</strong>
      <span>通过 {tasks.filter((t) => t.status === 'SUCCEEDED').length}/{tasks.length}</span>
      <span>待派发 {tasks.filter((t) => t.status === 'READY').length}</span>
      {problems.length > 0 && <span className="danger-text">{problems.length} 处需处理</span>}
      <button className="text-link" onClick={() => onNavigate('observation')}>查看调用耗时</button>
    </div>
    {live.map((task) => {
      const model = task.progress?.filter((phase) => phase.phase === 'model').at(-1);
      const waiting = model && ['model', 'receive'].includes(task.progress?.at(-1)?.phase ?? '');
      const previous = task.attempts.at(-1)?.note;
      return <button key={task.task_id} className="live-task" onClick={() => onSelect(task.task_id)}>
        <b>{task.task_id}</b>
        <strong>{progressLabel(task)}</strong>
        {waiting && model.delivery_stage && <span>{model.delivery_stage}</span>}
        {!stale && <Elapsed start={waiting ? model.started_at : task.progress?.at(-1)?.started_at || task.started_at}
          deadline={waiting ? model.timeout_seconds : undefined} />}
        {waiting && model.model && <span>{model.model}</span>}
        {waiting && model.timeout_seconds && <span>超时 {model.timeout_seconds} 秒</span>}
        <span title={previous}>第 {task.attempt_id} 次尝试</span>
        <span className="live-goal" title={task.goal}>{task.goal}</span>
        <span>详情 ›</span>
      </button>;
    })}
    {problems.length > 0 && <div className="monitor-problems">
      {problems.map((task) => <ProblemAdvice key={task.task_id} task={task}
        onNavigate={onNavigate} onSelect={onSelect} onRecover={onRecover} />)}
    </div>}
    <details className="execution-guide">
      <summary>运行中发现问题，该去哪里处理？</summary>
      <p>需要调整计划时先暂停派发。已派发的节点会收尾，修改后保存为新版本，当前运行保留原记录。</p>
      <div>{guide.map(([stage, problem, destination]) =>
        <button key={stage} type="button" onClick={() => onNavigate(stage)}>
          <span>{problem}</span><strong>{destination} ›</strong>
        </button>)}</div>
    </details>
  </section>;
}

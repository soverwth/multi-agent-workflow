/**
 * B05-D25 任务详情面板
 *
 * 点击任务后展示：人工介入入口、输入、输出、依赖、验收条件、测试编号、日志、提交、缺陷。
 * 只渲染传入的数据；控制动作通过回调交给 App → API，不在前端直接改任务状态。
 */

import { useState, type ReactNode } from 'react';
import { statusColors } from '../constants/status';
import type { StageKey } from '../constants/stages';
import { executing, formatElapsed, problemRoot, progressLabel } from '../utils/executionProgress';
import { Elapsed, PhaseList, ProblemAdvice } from './ExecutionProgress';
import type { DataSource, Task } from '../types/task';
import type { TaskContent } from '../utils/taskPlanFields';
import { TaskNodeEditor } from './TaskNodeEditor';

interface Props {
  task: Task | null;
  tasks: Task[];
  onNavigate: (stage: StageKey) => void;
  onRecover?: (taskId: string) => void;
  dataSource?: DataSource;
  onFeedback?: (taskId: string) => void;
  onClose?: () => void;
  /** 点击任务编号 / 依赖任务时联动定位（与 DAG、时间线共用）。 */
  onSelectTask?: (taskId: string) => void;
  /** 真实运行下可用的控制指令。 */
  onStep?: () => void;
  onRun?: () => void;
  canControl?: boolean;
  busy?: boolean;
  onEditTask?: (taskId: string, changes: TaskContent) => void;
}

const BLOCK_LABELS: Record<string, string> = {
  B01: 'B01 规格与计划',
  B02: 'B02 任务编排',
  B03: 'B03 状态持久化',
  B04: 'B04 Agent 执行',
  B05: 'B05 交互展示',
  B06: 'B06 质量验收',
};

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="detail-section">
      <h4 className="detail-section-title">{title}</h4>
      <div className="detail-section-body">{children}</div>
    </section>
  );
}

function Chips({
  items,
  empty,
  onItemClick,
}: {
  items: string[];
  empty: string;
  onItemClick?: (item: string) => void;
}) {
  if (!items.length) return <span className="muted">{empty}</span>;
  return (
    <div className="chip-row">
      {items.map((item) =>
        onItemClick ? (
          <button type="button" key={item} className="chip chip-button" onClick={() => onItemClick(item)}>
            {item}
          </button>
        ) : (
          <code key={item} className="chip">
            {item}
          </code>
        ),
      )}
    </div>
  );
}

export function TaskDetailPanel({
  task,
  tasks,
  onNavigate,
  onRecover,
  dataSource = 'simulation',
  onFeedback,
  onClose,
  onSelectTask,
  onStep,
  onRun,
  canControl = false,
  busy = false,
  onEditTask,
}: Props) {
  const [editingId, setEditingId] = useState<string | null>(null);
  if (!task) {
    return (
      <aside className="detail-panel detail-panel-empty">
        <p className="muted">点击任务节点查看详情</p>
      </aside>
    );
  }

  const color = statusColors[task.status] || statusColors.PENDING;
  const findings = (task.review?.findings ?? []).filter((item) => item.severity === 'blocking');
  const isReal = dataSource === 'real';
  const needsAttention = task.status === 'FAILED' || task.status === 'BLOCKED';
  const root = needsAttention ? problemRoot(task, tasks) : undefined;
  const waiting = task.depends_on.filter((id) => tasks.find((t) => t.task_id === id)?.status !== 'SUCCEEDED');
  const lastFailure = task.attempts.filter((attempt) => attempt.result === 'failure').at(-1);
  const live = isReal && executing(task);

  return (
    <aside className="detail-panel" aria-label={`任务 ${task.task_id} 详情`}>
      <header className="detail-header">
        <strong>{task.task_id}</strong>
        <span className="status-pill" style={{ background: color }}>
          {progressLabel(task)}
        </span>
        <span className={`source-tag ${isReal ? 'real' : 'sim'}`} title="数据来源：真实后端或本地模拟">
          {isReal ? '真实接口' : '模拟数据'}
        </span>
        {onClose && (
          <button type="button" onClick={onClose} aria-label="关闭详情" className="icon-button">
            ×
          </button>
        )}
      </header>

      {onFeedback && !task.removed && (task.node_type ?? 'task') === 'task' &&
        <button type="button" className="btn" onClick={() => onFeedback(task.task_id)}>反馈问题与定向返工</button>}
      {onEditTask && editingId === task.task_id ? (
        <TaskNodeEditor
          key={task.task_id}
          task={task}
          onCancel={() => setEditingId(null)}
          onApply={(changes) => {
            onEditTask(task.task_id, changes);
            setEditingId(null);
          }}
        />
      ) : (
        <>
          <p className="detail-goal">{task.goal}</p>
          {onEditTask && (
            <div className="detail-actions">
              <button type="button" className="btn" onClick={() => setEditingId(task.task_id)}>编辑节点</button>
            </div>
          )}
        </>
      )}

      {(task.attempt_id > 0 || task.started_at || Boolean(task.progress?.length)) && <Section title="执行过程">
        {task.attempt_id > 0 && <div>
          第 {task.attempt_id} 次尝试 · 已重试 {task.retry_count}/{task.retry_budget ?? 0} 次
          {live && task.started_at && <> · <Elapsed start={task.started_at} /></>}
        </div>}
        {task.progress?.length ? <PhaseList phases={task.progress} active={live} finished={task.finished_at} />
          : task.started_at && <div className="hint">本次记录没有分步计时，可查看尝试历史和事件流。</div>}
        {(live || task.status === 'READY') && lastFailure?.note &&
          <div className="hint">上次未通过 · {lastFailure.note.replace(/^technical_recovery:/, '')}</div>}
        {task.status === 'SUCCEEDED' && <div className="hint">
          {task.review?.decision === 'ACCEPT' ? '质量门已通过' : '此节点已完成'} · {task.outputs.length} 个产物
        </div>}
      </Section>}

      <Section title="下一步与人工介入">
        {root && root.task_id !== task.task_id ? (
          <div className="alert blocked">
            先解决上游 <button className="text-link" onClick={() => onSelectTask?.(root.task_id)}>{root.task_id}</button>
            的问题。此节点无需重复执行。
          </div>
        ) : root ? (
          <>
            <ProblemAdvice task={root} onNavigate={onNavigate} onRecover={onRecover} />
            <div className="danger-text">{findings[0]?.message || task.error || task.blocked_reason}</div>
            {onRecover && task.can_recover && <small>重新排队会保留已通过的节点。之后点击「运行至完成」继续。</small>}
          </>
        ) : needsAttention ? (
          <div className="hint">{task.removed ? '对应需求已移除。' : '请核对依赖关系与判定节点选择的分支。'}</div>
        ) : waiting.length > 0 && task.status !== 'SUCCEEDED' ? (
          <><div className="hint">等待以下上游完成验收</div><Chips items={waiting} empty="" onItemClick={onSelectTask} /></>
        ) : (
          <div className="hint">
            {task.status === 'SUCCEEDED' ? '可查看下方文件、测试和验收记录。'
              : task.status === 'REVIEWING' ? '质量门正在核对候选提交、规定测试与历史缺陷。'
              : task.status === 'RUNNING' ? '执行完成后自动送验。若要调整目标，请先暂停后续派发。'
              : '等待调度器派发。单步会按依赖顺序推进一个就绪任务。'}
          </div>
        )}
        {canControl ? (
          <div className="control-grid detail-controls">
            <button type="button" onClick={onStep} disabled={busy}>
              推进一步
            </button>
            <button type="button" onClick={onRun} disabled={busy}>
              运行至完成
            </button>
          </div>
        ) : !isReal && <div className="hint">切到「真实接口」后可操作。</div>}
      </Section>

      <Section title="负责与追踪">
        <div>{BLOCK_LABELS[task.block_id ?? ''] || task.block_id || '—'}</div>
        <div>
          角色 {task.role_id || task.assignee || '—'} · 能力 {task.capability || '—'} · 优先级 {task.priority || '—'}
        </div>
        <div>
          尝试 #{task.attempt_id} · 重试 {task.retry_count}
          {typeof task.duration_seconds === 'number' ? ` · 耗时 ${task.duration_seconds.toFixed(2)}s` : ''}
        </div>
        <div className="mono">输入快照 {task.input_snapshot || '—'}</div>
      </Section>

      <Section title="依赖（上游任务）">
        <Chips items={task.depends_on} empty="无依赖（根任务）" onItemClick={onSelectTask} />
      </Section>

      <Section title="输入">
        <Chips items={task.inputs ?? []} empty="未声明输入" />
      </Section>

      <Section title="预期输出">
        <Chips items={task.planned_outputs ?? []} empty="未声明预期输出" />
      </Section>

      <Section title="输出产物">
        {task.outputs.length ? (
          <ul className="plain-list">
            {task.outputs.map((artifact) => (
              <li key={`${artifact.path}-${artifact.version}`}>
                <code>{artifact.path}</code>
                {artifact.version ? <span className="muted"> · {artifact.version}</span> : null}
              </li>
            ))}
          </ul>
        ) : (
          <span className="muted">尚无产物</span>
        )}
      </Section>

      <Section title="验收条件">
        <Chips items={task.acceptance ?? []} empty="未声明验收条件" />
      </Section>

      <Section title="规定测试编号">
        <Chips items={task.required_test_ids ?? []} empty="未声明测试编号" />
      </Section>

      <Section title="证据与测试">
        {task.evidence.length ? (
          <ul className="plain-list">
            {task.evidence.map((item) => (
              <li key={item.case_id}>
                <strong>{item.case_id}</strong> {item.passed ? '通过' : '未通过'}
                {item.detail ? ` · ${item.detail}` : ''}
              </li>
            ))}
          </ul>
        ) : (
          <span className="muted">尚无证据</span>
        )}
      </Section>

      <Section title="日志">
        {task.logs && task.logs.length ? (
          <ul className="plain-list">
            {task.logs.map((log) => (
              <li key={log.name}>
                <code>{log.name}</code>
                <span className="muted"> {log.sha256.slice(0, 12)}</span>
              </li>
            ))}
          </ul>
        ) : (
          <span className="muted">尚无日志</span>
        )}
      </Section>

      <Section title="提交">
        {task.candidate_commit ? <code>{task.candidate_commit}</code> : <span className="muted">尚无候选提交</span>}
      </Section>

      <Section title="缺陷 / 异议">
        {task.objections.length ? (
          <ul className="plain-list">
            {task.objections.map((item) => (
              <li key={item.id} className={item.status === 'open' ? 'danger-text' : ''}>
                <strong>{item.from}</strong> {item.reason}（{item.status === 'open' ? '未关闭' : '已关闭'}）
              </li>
            ))}
          </ul>
        ) : (
          <span className="muted">无缺陷</span>
        )}
        {findings.length > 0 && (
          <ul className="plain-list danger-text">
            {findings.map((item) => (
              <li key={`${item.code}-${item.message}`}>
                {item.code}: {item.message}
              </li>
            ))}
          </ul>
        )}
      </Section>

      {task.blocked_reason && (
        <Section title="阻塞原因">
          <span className="danger-text">{task.blocked_reason}</span>
        </Section>
      )}

      <Section title="尝试历史">
        {task.attempts.length ? (
          <ul className="plain-list">
            {task.attempts.map((attempt) => (
              <li key={`${attempt.attempt_id}-${attempt.started_at}`}>
                第 {attempt.attempt_id} 次 · {attempt.result === 'success' ? '通过' : attempt.result === 'failure' ? '未通过' : '进行中'}
                {attempt.finished_at && ` · ${formatElapsed(Date.parse(attempt.finished_at) - Date.parse(attempt.started_at))}`}
                {attempt.fault && <div className="hint">{attempt.fault.code} · 证据 {attempt.fault.evidence_ref}</div>}
                {attempt.repair_job && <a href={'/?repairs='+attempt.repair_job} target="_blank" rel="noreferrer">查看本次修复差异和审批</a>}
                {attempt.note ? ` · ${attempt.note}` : ''}
                {attempt.progress?.length && (attempt.attempt_id !== task.attempt_id || !task.progress?.length)
                  ? <details><summary>查看分步耗时</summary>
                    <PhaseList phases={attempt.progress} finished={attempt.finished_at} /></details> : null}
              </li>
            ))}
          </ul>
        ) : (
          <span className="muted">尚无尝试记录</span>
        )}
      </Section>
    </aside>
  );
}

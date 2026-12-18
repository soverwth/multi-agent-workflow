/**
 * B05-D25 任务详情面板
 *
 * 点击任务后展示：人工介入入口、输入、输出、依赖、验收条件、测试编号、日志、提交、缺陷。
 * 只渲染传入的数据；控制动作通过回调交给 App → API，不在前端直接改任务状态。
 */

import { useState, type ReactNode } from 'react';
import { agentLabel, blockName, capabilityLabel } from '../constants/agentLabels';
import { statusColors, statusLabels } from '../constants/status';
import type { DataSource, Task } from '../types/task';
import type { TaskContent } from '../utils/taskPlanFields';
import { TaskNodeEditor } from './TaskNodeEditor';

interface Props {
  task: Task | null;
  dataSource?: DataSource;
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
  dataSource = 'simulation',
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

  return (
    <aside className="detail-panel" aria-label={`任务 ${task.task_id} 详情`}>
      <header className="detail-header">
        <strong>{task.task_id}</strong>
        <span className="status-pill" style={{ background: color }}>
          {statusLabels[task.status]}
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

      <Section title="人工介入">
        {needsAttention ? (
          <div className={`alert ${task.status === 'BLOCKED' ? 'blocked' : 'error'}`}>
            <strong>{task.status === 'BLOCKED' ? '任务被阻断' : '任务失败'}</strong>
            <div>{task.error || task.blocked_reason || '未提供具体原因，可在操作记录中查看经过。'}</div>
            <div className="hint">已重试 {task.retry_count} 次。</div>
          </div>
        ) : task.status === 'REVIEWING' ? (
          <div className="alert info">
            <strong>等待验收</strong>
            <div>验收结论：{task.review?.decision === 'approved' ? '通过' : task.review?.decision === 'rejected' ? '未通过' : task.review?.decision || '待返回'}</div>
            {findings.map((item) => (
              <div key={`${item.code}-${item.message}`} className="hint">
                {item.code}: {item.message}
              </div>
            ))}
          </div>
        ) : (
          <div className="hint">当前无需人工处理，可逐步推进查看进度。</div>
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
        ) : (
          <div className="hint">演示数据不支持控制操作；切到「真实接口」后可操作。</div>
        )}
      </Section>

      <Section title="分工与进度">
        <div>{blockName(task.block_id) || '—'}</div>
        <div>
          角色 {agentLabel(task.role_id || task.assignee)} · 能力 {capabilityLabel(task.capability) || '—'} · 优先级 {task.priority || '—'}
        </div>
        <div>
          第 {task.attempt_id ?? 1} 次尝试 · 重试 {task.retry_count} 次
          {typeof task.duration_seconds === 'number' ? ` · 耗时 ${task.duration_seconds.toFixed(2)}s` : ''}
        </div>
      </Section>

      <Section title="前置任务">
        <Chips items={task.depends_on} empty="无依赖（根任务）" onItemClick={onSelectTask} />
      </Section>

      <Section title="输入内容">
        <Chips items={task.inputs ?? []} empty="未声明输入" />
      </Section>

      <Section title="预期成果">
        <Chips items={task.planned_outputs ?? []} empty="未声明预期成果" />
      </Section>

      <Section title="产出文件">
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

      <Section title="要求测试">
        <Chips items={task.required_test_ids ?? []} empty="未声明要求测试" />
      </Section>

      <Section title="测试结果">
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
          <span className="muted">暂无测试结果</span>
        )}
      </Section>

      <Section title="日志">
        {task.logs && task.logs.length ? (
          <ul className="plain-list">
            {task.logs.map((log) => (
              <li key={log.name} title={`SHA-256: ${log.sha256}`}>
                <code>{log.name}</code>
              </li>
            ))}
          </ul>
        ) : (
          <span className="muted">尚无日志</span>
        )}
      </Section>

      <Section title="提交记录">
        {task.candidate_commit ? <code>{task.candidate_commit}</code> : <span className="muted">暂无提交</span>}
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

      <Section title="执行记录">
        {task.attempts.length ? (
          <ul className="plain-list">
            {task.attempts.map((attempt) => (
              <li key={`${attempt.attempt_id}-${attempt.started_at}`}>
                第 {attempt.attempt_id} 次 · {attempt.result}
                {attempt.retry_count > 0 ? ` · 重试 ${attempt.retry_count} 次` : ''}
                {attempt.note ? ` · ${attempt.note}` : ''}
              </li>
            ))}
          </ul>
        ) : (
          <span className="muted">暂无执行记录</span>
        )}
      </Section>
    </aside>
  );
}

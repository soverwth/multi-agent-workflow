import { Handle, Position } from '@xyflow/react';
import type { CSSProperties } from 'react';
import { agentLabel, blockName } from '../constants/agentLabels';
import { statusColors, statusLabels } from '../constants/status';
import type { TaskStatus } from '../types/task';

export interface TaskNodeData extends Record<string, unknown> {
  task: {
    task_id: string;
    status: TaskStatus;
    assignee: string;
    attempt_id: number;
    retry_count: number;
    input_snapshot?: string;
    goal?: string;
    block_id?: string;
    priority?: string;
    duration_seconds?: number | null;
    blocked_reason?: string | null;
    node_type?: 'task' | 'decision' | 'checkpoint' | 'join';
    edge_type?: 'dep' | 'pass' | 'fail' | 'loop';
    route?: { on?: string; pass?: string[]; fail?: string[] };
  };
}

function formatDuration(seconds: number | null | undefined): string | null {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) return null;
  if (seconds < 1) return `${Math.round(seconds * 1000)}ms`;
  return `${seconds.toFixed(1)}s`;
}

export function TaskNode({ data, selected }: { data: TaskNodeData; selected?: boolean }) {
  const { task } = data;
  const color = statusColors[task.status] || statusColors.PENDING;
  const isRunning = task.status === 'RUNNING';
  const isReviewing = task.status === 'REVIEWING';
  const isRetrying = task.status === 'RETRYING';
  const isFailed = task.status === 'FAILED' || task.status === 'BLOCKED';
  const hasRetried = task.retry_count > 0;
  const duration = formatDuration(task.duration_seconds);
  const blockLabel = task.block_id ? blockName(task.block_id) : null;
  const nodeType = task.node_type || 'task';
  const semanticLabel = nodeType === 'decision' ? '◆ 判定' : nodeType === 'checkpoint' ? '◆ 检查点' : nodeType === 'join' ? '◆ 汇总' : null;
  const classes = [
    'task-node', `task-node-${nodeType}`, selected && 'is-selected', isRunning && 'is-running',
    (isReviewing || isRetrying) && 'is-dashed',
  ].filter(Boolean).join(' ');

  return (
    <div
      title={[task.goal, task.blocked_reason].filter(Boolean).join('\n')}
      className={classes}
      style={{ '--node-status': color } as CSSProperties}
    >
      <Handle type="target" position={Position.Left} className="task-node-handle" />

      {semanticLabel && <span className="task-node-kind">{semanticLabel}</span>}

      <div className="task-node-heading">
        <strong>{task.task_id}</strong>
        <span className="task-node-status">
          {statusLabels[task.status]}
        </span>
      </div>

      {/* 负责 Block + 执行角色（D24：展示负责 Block） */}
      <span className="task-node-owner">
        {blockLabel ? `${blockLabel} · ` : ''}
        {agentLabel(task.assignee)}
      </span>

      <div className="task-node-evidence">
        <span title="第几次尝试">第 {task.attempt_id || 1} 次</span>
        {hasRetried && (
          <span title="重试次数" className="task-node-retry">
            重试 {task.retry_count} 次
          </span>
        )}
        {duration && <span title="耗时">{duration}</span>}
        {task.priority && <span title="优先级">{task.priority}</span>}
      </div>

      {isFailed && (
        <span className="task-node-error">
          {task.status === 'BLOCKED'
            ? `⛔ ${task.blocked_reason || '上游失效，暂停放行'}`
            : '⚠ 需返修'}
        </span>
      )}

      {nodeType === 'decision' ? (
        <>
          <Handle id="pass" type="source" position={Position.Right} className="task-node-handle task-node-handle-pass" />
          <Handle id="fail" type="source" position={Position.Right} className="task-node-handle task-node-handle-fail" />
        </>
      ) : (
        <Handle type="source" position={Position.Right} className="task-node-handle" />
      )}
    </div>
  );
}

import { Handle, Position } from '@xyflow/react';
import type { CSSProperties } from 'react';
import { statusColors } from '../constants/status';
import type { Task } from '../types/task';
import { progressLabel } from '../utils/executionProgress';
import { Elapsed } from './ExecutionProgress';

export interface TaskNodeData extends Record<string, unknown> {
  task: Task;
}

const BLOCK_LABELS: Record<string, string> = {
  B01: 'B01 计划',
  B02: 'B02 编排',
  B03: 'B03 黑板',
  B04: 'B04 执行',
  B05: 'B05 展示',
  B06: 'B06 质量',
};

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
  const blockLabel = task.block_id ? BLOCK_LABELS[task.block_id] || task.block_id : null;
  const nodeType = task.node_type || 'task';
  const semanticLabel = nodeType === 'decision' ? '◆ 判定' : nodeType === 'checkpoint' ? '⚓ 检查点' : nodeType === 'join' ? '⇉ 汇合' : null;
  const classes = [
    'task-node', `task-node-${nodeType}`, selected && 'is-selected', isRunning && 'is-running',
    (isReviewing || isRetrying) && 'is-dashed',
  ].filter(Boolean).join(' ');

  return (
    <div
      title={[task.goal, task.error, task.blocked_reason].filter(Boolean).join('\n')}
      className={classes}
      style={{ '--node-status': color } as CSSProperties}
    >
      <Handle type="target" position={Position.Left} className="task-node-handle" />

      {semanticLabel && <span className="task-node-kind">{semanticLabel}</span>}

      <div className="task-node-heading">
        <strong>{task.task_id}</strong>
        <span className="task-node-status">
          {progressLabel(task)}
        </span>
      </div>

      {/* 负责 Block + 执行角色（D24：展示负责 Block） */}
      <span className="task-node-owner">
        {blockLabel ? `${blockLabel} · ` : ''}
        {task.assignee}
      </span>

      {/* 可追踪：当前尝试 + 重试次数 + 耗时 + 输入版本 */}
      <div className="task-node-evidence">
        <span title="派发编号 attempt_id">#{task.attempt_id || 0}</span>
        {hasRetried && (
          <span title="失败重派次数 retry_count" className="task-node-retry">
            retry {task.retry_count}
          </span>
        )}
        {(isRunning || isReviewing) && task.source === 'real' && task.started_at
          ? <Elapsed start={task.started_at} /> : duration && <span title="耗时">{duration}</span>}
        {task.priority && <span title="优先级">{task.priority}</span>}
        {task.input_snapshot && (
          <span title="输入快照版本" style={{ marginLeft: 'auto', fontFamily: 'monospace' }}>
            {task.input_snapshot.slice(0, 7)}
          </span>
        )}
      </div>

      {isFailed && (
        <span className="task-node-error">
          {task.status === 'BLOCKED'
            ? task.blocked_reason?.startsWith('upstream_failed:') ? `受阻于 ${task.blocked_reason.split(':')[1]}` : '查看分支与依赖'
            : '查看失败原因与处理建议'}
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

import { useState, type FormEvent } from 'react';
import type { Task } from '../types/task';
import { taskContentLabels, type TaskContent } from '../utils/taskPlanFields';

const lineFields = ['inputs', 'planned_outputs', 'acceptance', 'required_test_ids'] as const;

export function TaskNodeEditor({ task, onApply, onCancel }: {
  task: Task;
  onApply: (changes: TaskContent) => void;
  onCancel: () => void;
}) {
  const [error, setError] = useState('');

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const value = (key: keyof TaskContent) => String(values.get(key) ?? '').trim();
    const lines = (key: typeof lineFields[number]) => [...new Set(value(key).split(/\r?\n/).map((line) => line.trim()).filter(Boolean))];
    if (!value('goal')) {
      setError('请输入任务目标。');
      return;
    }
    const empty = lineFields.find((key) => task[key]?.length && !lines(key).length);
    if (empty && (!task.node_type || task.node_type === 'task' || empty === 'inputs')) {
      setError(`请至少填写一项${taskContentLabels[empty]}。`);
      return;
    }
    onApply({
      goal: value('goal'),
      inputs: lines('inputs'),
      planned_outputs: lines('planned_outputs'),
      acceptance: lines('acceptance'),
      required_test_ids: lines('required_test_ids'),
      priority: value('priority') || undefined,
    });
  }

  return (
    <form className="task-node-editor" aria-label="编辑任务节点" onSubmit={submit}>
      <label>任务目标<textarea name="goal" defaultValue={task.goal} rows={3} required /></label>
      <label>
        优先级
        <select name="priority" defaultValue={task.priority ?? ''}>
          {!task.priority && <option value="">未设置</option>}
          <option>P0</option><option>P1</option><option>P2</option>
        </select>
      </label>
      <p className="muted">以下字段每行填写一项。</p>
      {lineFields.map((field) => (
        <label key={field}>
          {taskContentLabels[field]}
          <textarea name={field} defaultValue={task[field]?.join('\n')} rows={3} />
        </label>
      ))}
      {error && <p className="danger-text" role="alert">{error}</p>}
      <div className="task-node-editor-actions">
        <button type="button" className="btn" onClick={onCancel}>取消</button>
        <button type="submit" className="btn primary">应用到草稿</button>
      </div>
    </form>
  );
}

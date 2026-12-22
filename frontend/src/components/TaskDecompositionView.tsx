import { useEffect, useState } from 'react';
import { fetchPlanDocument } from '../api/taskRunApi';
import type { Task } from '../types/task';
import { progressLabel } from '../utils/executionProgress';

type Plan = Awaited<ReturnType<typeof fetchPlanDocument>>;

export function TaskDecompositionView({ apiBase, planId, planVersion, tasks, selectedId, onSelectTask }: {
  apiBase: string;
  planId?: string;
  planVersion?: string;
  tasks: Task[];
  selectedId: string | null;
  onSelectTask: (taskId: string) => void;
}) {
  const [plan, setPlan] = useState<Plan>();
  const [error, setError] = useState('');
  const [requirementId, setRequirementId] = useState('');

  useEffect(() => {
    if (!planId) return;
    const controller = new AbortController();
    void fetchPlanDocument(apiBase, planId, false, controller.signal).then(setPlan, (caught: unknown) => {
      if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : String(caught));
    });
    return () => controller.abort();
  }, [apiBase, planId]);

  const spec = plan?.source_spec;
  const requirements = spec?.requirements ?? [];
  const designs = (spec?.design_entries ?? []).filter((entry) => !requirementId || entry.req_refs.includes(requirementId));
  const designIds = new Set(designs.map((entry) => entry.design_id));
  const byId = new Map(tasks.map((task) => [task.task_id, task]));
  const order = [...new Set([...(plan?.topological_order ?? []), ...byId.keys()])];
  const visibleTasks = order.flatMap((id) => {
    const task = byId.get(id);
    if (!task || (requirementId && (task.removed || !(task.req_refs?.includes(requirementId)
      || task.design_refs?.some((ref) => designIds.has(ref)))))) return [];
    return [task];
  });

  return (
    <section className="decomposition-view" aria-label="规格任务分解">
      <header className="decomposition-header">
        <div>
          <h2>{spec?.title || '规格任务分解'}</h2>
          <p className="muted">
            {[plan && `计划版本 v${plan.revision}`, planVersion && `当前版本 ${planVersion}`].filter(Boolean).join(' · ') || '按需求与设计拆分的任务清单'}
          </p>
        </div>
        {requirements.length > 0 && <label>
          筛选需求
          <select value={requirementId} onChange={(event) => setRequirementId(event.target.value)}>
            <option value="">全部需求</option>
            {requirements.map((item) => <option key={item.req_id} value={item.req_id}>{item.req_id} · {item.title}</option>)}
          </select>
        </label>}
      </header>
      {error && <p className="alert error" role="alert">无法读取来源文档。{error}</p>}
      <div className="decomposition-columns">
        <section className="decomposition-column">
          <h3>需求 <span>{requirements.length}</span></h3>
          <ul className="decomposition-list">
            {requirements.filter((item) => !requirementId || item.req_id === requirementId).map((item) => (
              <li key={item.req_id}>
                <code>{item.req_id}</code>
                <strong>{item.title}</strong>
                {item.description && item.description !== item.title && <p>{item.description}</p>}
              </li>
            ))}
          </ul>
          {!spec && <p className="muted">{planId && !plan && !error ? '正在读取需求…' : '这个计划没有关联的设计规格。'}</p>}
        </section>
        <section className="decomposition-column">
          <h3>设计要点 <span>{designs.length}</span></h3>
          <ul className="decomposition-list">
            {designs.map((entry) => <li key={entry.design_id}>
              <code>{entry.design_id}</code>
              <strong>{entry.module}</strong>
              {entry.rule && <p>{entry.rule}</p>}
              {entry.req_refs.length > 0 && <small>来源 {entry.req_refs.join('、')}</small>}
            </li>)}
          </ul>
          {spec && !designs.length && <p className="muted">当前范围没有独立的设计要点。</p>}
        </section>
        <section className="decomposition-column">
          <h3>任务 <span>{visibleTasks.length}</span></h3>
          <ul className="decomposition-list">
            {visibleTasks.map((task) => <li key={task.task_id} className={selectedId === task.task_id ? 'selected' : undefined}>
              <button type="button" className="decomposition-task" data-task-id={task.task_id} aria-pressed={selectedId === task.task_id} onClick={() => onSelectTask(task.task_id)}>
                <code>{task.task_id} · {progressLabel(task)}</code>
                <strong>{task.goal}</strong>
              </button>
              {Boolean(task.design_refs?.length || task.req_refs?.length) && <small>来源 {[...(task.req_refs ?? []), ...(task.design_refs ?? [])].join('、')}</small>}
              <small>{task.depends_on.length ? `依赖 ${task.depends_on.join('、')}` : '起始节点'}</small>
            </li>)}
          </ul>
          {!visibleTasks.length && <p className="muted">没有匹配的任务节点。</p>}
        </section>
      </div>
    </section>
  );
}

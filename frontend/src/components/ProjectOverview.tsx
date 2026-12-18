/**
 * B05 项目总览：项目名称 / 目标 / 阶段 / 完成进度（需求文档第 2 条、验收第 1 条）
 *
 * 真实模式下只读取 B02 的 /api/runs 与 /api/task-runs；
 * 模拟模式下读取由真实编排器产出的本地 fixture，并明确标注。
 */

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import {
  deleteHistory,
  listDiscussionRuns,
  listTaskRuns,
  type DiscussionRun,
  type HistoryRecordRef,
  type TaskRunSummary,
} from '../api/workbenchApi';
import {
  narrativeForDiscussionStage,
  narrativeForDiscussionStatus,
  narrativeForStatus,
  progressPercent,
} from '../constants/naturalLanguage';
import type { DataSource } from '../types/task';

export interface CurrentProject {
  runId: string;
  projectId?: string;
  status?: string;
  completed?: number;
  total?: number;
  specVersion?: string;
}

interface Props {
  apiBase: string;
  source: DataSource;
  currentProject: CurrentProject | null;
  simulationProjects: CurrentProject[];
  selectedRunId: string;
  modelSettings: ReactNode;
  onOpenRun: (runId: string) => void;
  onOpenDiscussion: (runId: string) => void;
  onDeleted?: (entries: HistoryRecordRef[]) => void;
}

function runStatusText(run: TaskRunSummary): string {
  const status = run.status ?? 'PENDING';
  if (status === 'RUNNING') {
    if ((run.active_tasks ?? 0) > 0) return '正在执行';
    if (run.execution_mode === 'mock') return '计划已生成，等待执行';
    return '等待继续执行';
  }
  return narrativeForStatus(status);
}

/** 每个项目只展示一个代表运行：同一计划优先真实运行，同一项目优先最新已完成的运行。 */
function pickProjectRuns(runs: TaskRunSummary[]): TaskRunSummary[] {
  const byPlan = new Map<string, TaskRunSummary>();
  const ordered = [...runs].sort((left, right) => (right.created_at ?? '').localeCompare(left.created_at ?? ''));
  for (const run of ordered) {
    const key = run.plan_id || run.run_id;
    const existing = byPlan.get(key);
    if (!existing) {
      byPlan.set(key, run);
      continue;
    }
    const preferRunner = run.execution_mode === 'runner' && existing.execution_mode !== 'runner';
    const sameModeNewer = run.execution_mode === existing.execution_mode
      && (run.created_at ?? '') > (existing.created_at ?? '');
    if (preferRunner || sameModeNewer) byPlan.set(key, run);
  }
  const byProject = new Map<string, TaskRunSummary>();
  for (const run of byPlan.values()) {
    const key = run.project_id || run.plan_id || run.run_id;
    const existing = byProject.get(key);
    if (!existing) {
      byProject.set(key, run);
      continue;
    }
    const runScore = run.status === 'SUCCEEDED' ? 2 : 1;
    const existingScore = existing.status === 'SUCCEEDED' ? 2 : 1;
    if (runScore > existingScore || (runScore === existingScore
      && (run.created_at ?? '') > (existing.created_at ?? ''))) {
      byProject.set(key, run);
    }
  }
  return [...byProject.values()].sort((left, right) => (right.created_at ?? '').localeCompare(left.created_at ?? ''));
}

function DeleteDiscussionDialog({ run, busy, error, onCancel, onConfirm }: {
  run: DiscussionRun;
  busy: boolean;
  error: string;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const element = dialog.current;
    if (!element) return undefined;
    element.showModal();
    cancel.current?.focus();
    return () => element.close();
  }, []);
  return (
    <dialog
      ref={dialog}
      className="modal-dialog"
      aria-labelledby="discussion-delete-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onCancel();
      }}
    >
      <h2 id="discussion-delete-title">删除需求讨论</h2>
      <p><strong>{run.idea}</strong> <span className="id-text">{run.run_id}</span></p>
      <p>确认后将删除该讨论及其关联的记录，删除后无法恢复。</p>
      {error && <div className="alert error" role="alert">{error}</div>}
      <div className="modal-actions">
        <button ref={cancel} type="button" className="btn" disabled={busy} onClick={onCancel}>取消</button>
        <button type="button" className="btn danger" disabled={busy} onClick={onConfirm}>
          {busy ? '正在删除…' : '确认删除'}
        </button>
      </div>
    </dialog>
  );
}

export function ProjectOverview({
  apiBase,
  source,
  currentProject,
  simulationProjects,
  selectedRunId,
  modelSettings,
  onOpenRun,
  onOpenDiscussion,
  onDeleted,
}: Props) {
  const isReal = source === 'real';
  const [discussions, setDiscussions] = useState<DiscussionRun[]>([]);
  const [taskRuns, setTaskRuns] = useState<TaskRunSummary[]>([]);
  const [error, setError] = useState('');
  const [pendingDelete, setPendingDelete] = useState<DiscussionRun | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState('');

  const loadProjects = useCallback(async (signal?: AbortSignal) => {
    const [discussionData, taskData] = await Promise.all([
      listDiscussionRuns(apiBase, signal),
      listTaskRuns(apiBase, signal),
    ]);
    return { discussions: discussionData.runs ?? [], taskRuns: taskData.runs ?? [] };
  }, [apiBase]);

  const applyProjects = useCallback((data: {
    discussions: DiscussionRun[];
    taskRuns: TaskRunSummary[];
  }) => {
    setDiscussions(data.discussions);
    setTaskRuns(data.taskRuns);
    setError('');
  }, []);

  useEffect(() => {
    if (!isReal) return undefined;
    const controller = new AbortController();
    let active = true;
    void loadProjects(controller.signal)
      .then((data) => { if (active) applyProjects(data); })
      .catch((caught: unknown) => {
        if (active && !controller.signal.aborted) {
          setError(caught instanceof Error ? caught.message : String(caught));
        }
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [applyProjects, isReal, loadProjects]);

  const handleDeleteDiscussion = useCallback(async () => {
    if (!pendingDelete || deleting) return;
    setDeleting(true);
    setDeleteError('');
    try {
      const entry: HistoryRecordRef = { kind: 'discussion', run_id: pendingDelete.run_id };
      const result = await deleteHistory(apiBase, [entry]);
      if (result.failed?.length) throw new Error(result.failed[0].error || '删除失败');
      onDeleted?.([entry]);
      setPendingDelete(null);
      applyProjects(await loadProjects());
    } catch (caught) {
      setDeleteError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setDeleting(false);
    }
  }, [apiBase, applyProjects, deleting, loadProjects, onDeleted, pendingDelete]);

  const percent = currentProject ? progressPercent(currentProject.completed, currentProject.total) : 0;
  const visibleTaskRuns = useMemo(() => pickProjectRuns(taskRuns), [taskRuns]);

  return (
    <div className="stage-panel">
      <div className="page-head">
        <div className="page-head-text">
          <h2>项目总览</h2>
          <p>汇总平台里的项目：需求讨论、开发任务、当前阶段和完成进度。</p>
        </div>
      </div>

      {modelSettings}

      {error && <div className="alert error" role="alert">读取项目列表失败：{error}</div>}

      <div className="project-current-card">
        <div className="project-current-head">
          <div>
            <h3>当前项目</h3>
            <p className="muted">
              {currentProject
                ? `运行编号 ${currentProject.runId}${currentProject.projectId ? ` · ${currentProject.projectId}` : ''}`
                : '尚未打开项目：请到「编排与执行」加载任务，或从下方列表进入。'}
            </p>
          </div>
          {currentProject && <span className="project-percent">{percent}%</span>}
        </div>
        {currentProject && (
          <>
            <div className="progress-track"><div className="progress-fill" style={{ width: `${percent}%` }} /></div>
            <div className="project-facts">
              <span>完成任务：{currentProject.completed ?? 0} / {currentProject.total ?? 0}</span>
              <span>当前状态：{narrativeForStatus(currentProject.status ?? 'PENDING')}</span>
              {currentProject.specVersion && <span>规格版本：{currentProject.specVersion}</span>}
            </div>
          </>
        )}
      </div>

      {!isReal && simulationProjects.length > 0 && (
        <section className="project-section">
          <h3>演示项目</h3>
          <div className="project-grid">
            {simulationProjects.map((project) => {
              const value = progressPercent(project.completed, project.total);
              return (
                <button
                  type="button"
                  key={project.runId}
                  className={`project-card${selectedRunId === project.runId ? ' active' : ''}`}
                  onClick={() => onOpenRun(project.runId)}
                >
                  <span className="project-card-kind">演示运行</span>
                  <strong>{project.runId}</strong>
                  <small>{project.projectId ?? '演示项目'}</small>
                  <div className="progress-track"><div className="progress-fill" style={{ width: `${value}%` }} /></div>
                  <span className="project-card-meta">{narrativeForStatus(project.status ?? 'PENDING')} · {value}%</span>
                </button>
              );
            })}
          </div>
        </section>
      )}

      {isReal && (
        <>
          <section className="project-section">
            <h3>需求讨论（{discussions.length}）</h3>
            {discussions.length === 0 ? (
              <p className="empty-state">还没有讨论项目。请到「项目主理人」提交想法创建。</p>
            ) : (
              <div className="project-grid">
                {discussions.map((run) => (
                  <div className="project-card-shell" key={run.run_id}>
                    <button
                      type="button"
                      className="project-card"
                      onClick={() => onOpenDiscussion(run.run_id)}
                    >
                      <span className="project-card-kind">需求讨论</span>
                      <strong>{run.idea}</strong>
                      <small>{run.run_id}</small>
                      <span className="project-card-desc">{run.constraints || '未填写约束与目标'}</span>
                      <span className="project-card-meta">
                        {narrativeForDiscussionStage(run.stage)} · {narrativeForDiscussionStatus(run.status)}
                      </span>
                    </button>
                    <button
                      type="button"
                      className="project-delete-btn"
                      aria-label={`删除需求讨论 ${run.run_id}`}
                      title="删除需求讨论"
                      onClick={() => {
                        setDeleteError('');
                        setPendingDelete(run);
                      }}
                    >
                      删除
                    </button>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="project-section">
            <h3>开发任务（{visibleTaskRuns.length}）</h3>
            {visibleTaskRuns.length === 0 ? (
              <p className="empty-state">还没有开发任务。可从需求结论或设计规格创建。</p>
            ) : (
              <div className="project-grid">
                {visibleTaskRuns.map((run) => (
                  <button
                    type="button"
                    key={run.run_id}
                    className={`project-card${selectedRunId === run.run_id ? ' active' : ''}`}
                    onClick={() => onOpenRun(run.run_id)}
                  >
                    <span className="project-card-kind">{run.execution_mode === 'runner' ? '开发任务' : '计划快照'}</span>
                    <strong>{run.plan_title?.trim() || run.project_id || run.plan_id || '未命名项目'}</strong>
                    <small>{run.run_id}{run.project_id ? ` · ${run.project_id}` : ''}</small>
                    <span className="project-card-meta">
                      {runStatusText(run)} · {run.plan_version ?? '版本未知'}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </section>
        </>
      )}
      {pendingDelete && (
        <DeleteDiscussionDialog
          run={pendingDelete}
          busy={deleting}
          error={deleteError}
          onCancel={() => {
            setPendingDelete(null);
            setDeleteError('');
          }}
          onConfirm={() => void handleDeleteDiscussion()}
        />
      )}
    </div>
  );
}

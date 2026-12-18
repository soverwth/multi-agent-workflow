/**
 * B05 项目总览：项目名称 / 目标 / 阶段 / 完成进度（需求文档第 2 条、验收第 1 条）
 *
 * 真实模式下只读取 B02 的 /api/runs 与 /api/task-runs；
 * 模拟模式下读取由真实编排器产出的本地 fixture，并明确标注。
 */

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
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
  simulationProjects: (CurrentProject & { scenarioKey: string })[];
  selectedRunId: string;
  modelSettings: ReactNode;
  onOpenSimulation: (key: string) => void;
  onOpenRun: (runId: string) => void;
  onOpenDiscussion: (runId: string, linkedTaskRunId?: string) => void;
  onCreate: (payload: {
    idea: string;
    constraints: string;
    scenario: string;
    max_rounds: number;
  }, automatic: boolean) => Promise<void>;
  onDeleted?: (entries: HistoryRecordRef[]) => void;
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
      <p>确认后将删除该讨论运行及其关联的会话、基线和观测记录，删除后无法恢复。</p>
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

const SCENARIOS = [
  { value: 'normal', label: '正常收敛（评审达成一致）' },
  { value: 'value_conflict', label: '价值分歧（自动辩论后判定）' },
  { value: 'budget_exhaustion', label: '预算耗尽（诚实停止）' },
  { value: 'agent_failure', label: 'Agent 失败（阻断）' },
];

export function ProjectOverview({
  apiBase,
  source,
  currentProject,
  simulationProjects,
  selectedRunId,
  modelSettings,
  onOpenSimulation,
  onOpenRun,
  onOpenDiscussion,
  onCreate,
  onDeleted,
}: Props) {
  const isReal = source === 'real';
  const [discussions, setDiscussions] = useState<DiscussionRun[]>([]);
  const [taskRuns, setTaskRuns] = useState<TaskRunSummary[]>([]);
  const [error, setError] = useState('');
  const [idea, setIdea] = useState('');
  const [constraints, setConstraints] = useState('');
  const [scenario, setScenario] = useState('normal');
  const [automatic, setAutomatic] = useState(true);
  const [submitting, setSubmitting] = useState(false);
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

  const handleCreate = useCallback(async () => {
    if (submitting || idea.trim().length < 3) return;
    setSubmitting(true);
    try {
      await onCreate({
        idea: idea.trim(),
        constraints: constraints.trim(),
        scenario,
        max_rounds: 2,
      }, automatic);
      setIdea('');
      setConstraints('');
      applyProjects(await loadProjects());
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setSubmitting(false);
    }
  }, [applyProjects, automatic, constraints, idea, loadProjects, onCreate, scenario, submitting]);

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
  const discussionIdeas = new Map(discussions.map((run) => [run.run_id, run.idea]));

  return (
    <div className="stage-panel">
      <div className="page-head">
        <div className="page-head-text">
          <h2>项目总览</h2>
          <p>
            汇总平台里的项目：需求讨论、任务运行、当前阶段和完成进度。
            所有数据来自后端接口或本地真实编排器产物，页面不会自行生成项目。
          </p>
        </div>
      </div>

      <div className={`source-note ${isReal ? 'real' : 'sim'}`}>
        {isReal
          ? '真实数据：正在读取 B02 的 /api/runs 与 /api/task-runs。'
          : '演示数据：来自真实编排器生成的本地快照，不写入后端，也不标记为真实执行结果。'}
      </div>

      {modelSettings}

      {error && <div className="alert error" role="alert">读取项目列表失败：{error}</div>}

      <div className="project-create-card">
        <div>
          <h3>创建新项目</h3>
          <p>默认自动推进需求讨论，遇到关键取舍或即将定稿时会询问你。启用模型后会调用已配置的接口。</p>
        </div>
        <label className="field-label" htmlFor="project-idea">项目想法</label>
        <textarea
          id="project-idea"
          value={idea}
          onChange={(event) => setIdea(event.target.value)}
          placeholder="例如：做一个实验室设备借用工具"
          rows={2}
          maxLength={500}
          disabled={!isReal || submitting}
        />
        <label className="field-label" htmlFor="project-constraints">约束与目标（可选）</label>
        <input
          id="project-constraints"
          value={constraints}
          onChange={(event) => setConstraints(event.target.value)}
          placeholder="例如：首期只做报名与签到，不接入支付"
          disabled={!isReal || submitting}
        />
        <div className="project-create-row">
          <select aria-label="讨论推进方式" value={automatic ? 'auto' : 'manual'}
            disabled={!isReal || submitting} onChange={event => setAutomatic(event.target.value === 'auto')}>
            <option value="auto">自动推进 · 关键步骤询问我</option>
            <option value="manual">手动逐步推进</option>
          </select>
          <select
            aria-label="演示场景"
            value={scenario}
            onChange={(event) => setScenario(event.target.value)}
            disabled={!isReal || submitting}
          >
            {SCENARIOS.map((item) => (
              <option key={item.value} value={item.value}>{item.label}</option>
            ))}
          </select>
          <button
            type="button"
            className="primary-button"
            onClick={() => void handleCreate()}
            disabled={!isReal || submitting || idea.trim().length < 3}
          >
            {submitting ? '正在创建…' : '提交想法，创建项目'}
          </button>
          {!isReal && <span className="hint">创建项目会写入后端，请先切换到「真实接口」。</span>}
        </div>
      </div>

      <div className="project-current-card">
        <div className="project-current-head">
          <div>
            <h3>当前运行的项目</h3>
            <p className="muted">
              {currentProject
                ? `${currentProject.runId}${currentProject.projectId ? ` · ${currentProject.projectId}` : ''}`
                : '尚未加载运行：请到「编排与执行」输入运行编号，或从下方项目列表进入。'}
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
          <h3>演示项目（本地快照）</h3>
          <div className="project-grid">
            {simulationProjects.map((project) => {
              const value = progressPercent(project.completed, project.total);
              return (
                <button
                  type="button"
                  key={project.runId}
                  className={`project-card${selectedRunId === project.runId ? ' active' : ''}`}
                  onClick={() => onOpenSimulation(project.scenarioKey)}
                >
                  <span className="project-card-kind">演示运行</span>
                  <strong>{project.runId}</strong>
                  <small>{project.projectId ?? '本地快照项目'}</small>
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
            <h3>需求讨论项目（{discussions.length}）</h3>
            {discussions.length === 0 ? (
              <p className="empty-state">后端还没有讨论运行。请到「项目主理人」提交项目想法创建。</p>
            ) : (
              <div className="project-grid">
                {discussions.map((run) => (
                  <div className="project-card-shell" key={run.run_id}>
                    <button
                      type="button"
                      className="project-card"
                      onClick={() => onOpenDiscussion(run.run_id, taskRuns.find(task => task.source_discussion_run_id === run.run_id)?.run_id)}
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
            <h3>开发任务运行（{taskRuns.length}）</h3>
            {taskRuns.length === 0 ? (
              <p className="empty-state">后端还没有任务运行。可从讨论结论或设计规格创建。</p>
            ) : (
              <div className="project-grid">
                {taskRuns.map((run) => (
                  <button
                    type="button"
                    key={run.run_id}
                    className={`project-card${selectedRunId === run.run_id ? ' active' : ''}`}
                    onClick={() => onOpenRun(run.run_id)}
                  >
                    <span className="project-card-kind">任务运行</span>
                    <strong>{discussionIdeas.get(run.source_discussion_run_id ?? '') || run.plan_title || run.project_id || run.run_id}</strong>
                    <small>{run.run_id}{run.project_id ? ` · ${run.project_id}` : ''}</small>
                    <span className="project-card-meta">
                      {narrativeForStatus(run.status ?? 'PENDING')} · {run.plan_version ?? '版本未知'}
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

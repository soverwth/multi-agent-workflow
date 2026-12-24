/**
 * B05 历史项目页（需求文档第 8 条、验收第 5 条）
 *
 * 展示本机讨论、任务运行与仓库中的归档成果；仅本机运行参与删除操作。
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  deleteHistory,
  listArchivedRuns,
  listDiscussionRuns,
  listTaskRuns,
  type ArchivedRun,
  type DiscussionRun,
  type HistoryRecordRef,
  type TaskRunSummary,
} from '../api/workbenchApi';
import {
  formatDateTime,
  narrativeForDiscussionStage,
  narrativeForDiscussionStatus,
  narrativeForStatus,
} from '../constants/naturalLanguage';
import type { StageKey } from '../constants/stages';
import type { DataSource } from '../types/task';

interface HistoryEntry extends HistoryRecordRef {
  title: string;
}

type OpenDiscussion = (runId: string, linkedTaskRunId?: string) => void;

function recordKey({ kind, run_id }: HistoryRecordRef): string {
  return `${kind}:${run_id}`;
}

interface Props {
  apiBase: string;
  source: DataSource;
  onOpenDiscussion: OpenDiscussion;
  onOpenRequirements: OpenDiscussion;
  onOpenRun: (runId: string, view?: 'orchestrate' | 'delivery') => void;
  onOpenArchive: (archive: ArchivedRun, stage: StageKey) => void;
  onDeleted: (entries: HistoryRecordRef[]) => void;
}

function SelectAllHistory({ label, selected, total, onChange }: {
  label: string;
  selected: number;
  total: number;
  onChange: (checked: boolean) => void;
}) {
  const checkbox = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (checkbox.current) checkbox.current.indeterminate = selected > 0 && selected < total;
  }, [selected, total]);

  return (
    <input
      ref={checkbox}
      type="checkbox"
      aria-label={label}
      disabled={total === 0}
      checked={total > 0 && selected === total}
      onChange={(event) => onChange(event.target.checked)}
    />
  );
}

function DeleteHistoryDialog({ entries, busy, errors, onCancel, onConfirm }: {
  entries: HistoryEntry[];
  busy: boolean;
  errors: string[];
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    element.showModal();
    cancel.current?.focus();
    return () => element.close();
  }, []);

  return (
    <dialog
      ref={dialog}
      className="modal-dialog"
      aria-labelledby="history-delete-title"
      aria-describedby="history-delete-description"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onCancel();
      }}
    >
      <h2 id="history-delete-title">删除 {entries.length} 条历史记录</h2>
      {entries.length === 1 ? (
        <p><strong>{entries[0].title}</strong> <span className="id-text">{entries[0].run_id}</span></p>
      ) : (
        <details>
          <summary>查看选中的记录</summary>
          <ul className="history-delete-items">
            {entries.map((entry) => (
              <li key={recordKey(entry)}><span className="id-text">{entry.run_id}</span> {entry.title}</li>
            ))}
          </ul>
        </details>
      )}
      <p id="history-delete-description">确认后将删除所选记录及工作台保存在本机的关联文件。删除后无法恢复。</p>
      {errors.length > 0 && (
        <ul className="alert error history-delete-items" role="alert">
          {errors.map((error) => <li key={error}>{error}</li>)}
        </ul>
      )}
      <div className="modal-actions">
        <button ref={cancel} type="button" className="btn" disabled={busy} onClick={onCancel}>取消</button>
        <button type="button" className="btn danger" disabled={busy} onClick={onConfirm}>
          {busy ? '正在删除…' : '确认删除'}
        </button>
      </div>
    </dialog>
  );
}

export function HistoryView({ apiBase, source, onOpenDiscussion, onOpenRequirements, onOpenRun, onOpenArchive, onDeleted }: Props) {
  const isReal = source === 'real';
  const [discussions, setDiscussions] = useState<DiscussionRun[]>([]);
  const [runs, setRuns] = useState<TaskRunSummary[]>([]);
  const [archives, setArchives] = useState<ArchivedRun[]>([]);
  const [archiveError, setArchiveError] = useState('');
  const [error, setError] = useState('');
  const [selected, setSelected] = useState<Set<string>>(() => new Set());
  const [pending, setPending] = useState<HistoryEntry[]>([]);
  const [deleting, setDeleting] = useState(false);
  const [deletionErrors, setDeletionErrors] = useState<string[]>([]);
  const [notice, setNotice] = useState('');

  const load = useCallback(async (signal?: AbortSignal) => {
    const [discussionData, taskData] = await Promise.all([
      listDiscussionRuns(apiBase, signal),
      listTaskRuns(apiBase, signal),
    ]);
    return { discussions: discussionData.runs ?? [], runs: taskData.runs ?? [] };
  }, [apiBase]);

  useEffect(() => {
    if (!isReal) return undefined;
    const controller = new AbortController();
    let active = true;
    void listArchivedRuns(apiBase, controller.signal)
      .then((data) => {
        if (!active) return;
        setArchives(data.archives ?? []);
        setArchiveError('');
      })
      .catch((caught: unknown) => {
        if (active && !controller.signal.aborted) setArchiveError(caught instanceof Error ? caught.message : String(caught));
      });
    void load(controller.signal)
      .then((data) => {
        if (!active) return;
        setDiscussions(data.discussions);
        setRuns(data.runs);
        setError('');
      })
      .catch((caught: unknown) => {
        if (active && !controller.signal.aborted) {
          setError(caught instanceof Error ? caught.message : String(caught));
        }
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [apiBase, isReal, load]);

  const discussionEntries = discussions.map((run): HistoryEntry => ({
    kind: 'discussion', run_id: run.run_id, title: run.idea || '需求讨论',
  }));
  const discussionTitles = new Map(discussionEntries.map(({ run_id, title }) => [run_id, title]));
  const taskEntries = runs.map((run): HistoryEntry => ({
    kind: 'task', run_id: run.run_id,
    title: run.case_title || discussionTitles.get(run.source_discussion_run_id ?? '') || run.plan_title?.trim() || run.project_id || '任务运行',
  }));
  const taskIds = new Set(taskEntries.map((entry) => entry.run_id));
  const archivedDiscussions = archives.filter(({ source_discussion_run_id: id }) => id && !discussionTitles.has(id));
  const archivedTasks = archives.filter(({ run_id: id }) => !taskIds.has(id));
  const discussionCount = discussions.length + archivedDiscussions.length;
  const taskCount = runs.length + archivedTasks.length;
  const selectedDiscussions = discussionEntries.filter((entry) => selected.has(recordKey(entry)));
  const selectedTasks = taskEntries.filter((entry) => selected.has(recordKey(entry)));
  const selectedEntries = [...selectedDiscussions, ...selectedTasks];

  const openDiscussion = (runId: string, open: OpenDiscussion) => {
    open(runId, runs.find((run) => run.source_discussion_run_id === runId)?.run_id);
  };

  const updateSelection = (entries: HistoryRecordRef[], checked: boolean) => {
    setSelected((current) => {
      const next = new Set(current);
      for (const entry of entries) {
        const key = recordKey(entry);
        if (checked) next.add(key);
        else next.delete(key);
      }
      return next;
    });
  };

  const openDeletion = (entries: HistoryEntry[]) => {
    setNotice('');
    setDeletionErrors([]);
    setPending(entries);
  };

  const confirmDeletion = async () => {
    if (!pending.length || deleting) return;
    setDeleting(true);
    setDeletionErrors([]);
    try {
      const result = await deleteHistory(apiBase, pending.map(({ kind, run_id }) => ({ kind, run_id })));
      const removed = [...result.deleted, ...result.missing];
      const removedKeys = new Set(removed.map(recordKey));
      setDiscussions((current) => current.filter((run) => !removedKeys.has(recordKey({ kind: 'discussion', run_id: run.run_id }))));
      setRuns((current) => current.filter((run) => !removedKeys.has(recordKey({ kind: 'task', run_id: run.run_id }))));
      updateSelection(removed, false);
      if (removed.length) onDeleted(removed);
      const summary = [];
      if (result.deleted.length) summary.push(`已删除 ${result.deleted.length} 条历史记录及其本地文件。`);
      if (result.missing.length) summary.push(`${result.missing.length} 条记录已不存在，列表已更新。`);
      setNotice(summary.join(''));
      setPending(pending.filter((entry) => !removedKeys.has(recordKey(entry))));
      setDeletionErrors(result.failed.map((entry) => `${entry.run_id} · ${entry.error}`));
    } catch (caught) {
      setDeletionErrors([caught instanceof Error ? caught.message : String(caught)]);
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div className="stage-panel">
      <div className="stage-panel-head">
        <h2>历史项目</h2>
      </div>

      {error && <div className="alert error" role="alert">读取历史记录失败：{error}</div>}
      {archiveError && <div className="alert error" role="alert">读取成果归档失败：{archiveError}</div>}
      {notice && <div className="alert success-alert" role="status">{notice}</div>}
      {pending.length > 0 && (
        <DeleteHistoryDialog
          entries={pending}
          busy={deleting}
          errors={deletionErrors}
          onCancel={() => setPending([])}
          onConfirm={() => void confirmDeletion()}
        />
      )}

      {!isReal ? (
        <div className="stage-card">
          <h3>演示模式不显示历史</h3>
          <p>演示数据只包含当前任务的运行结果。切换到「真实接口」后可查看并管理全部历史项目。</p>
        </div>
      ) : (
        <>
          {discussionEntries.length + taskEntries.length > 0 && (
            <div className="history-toolbar" role="group" aria-label="批量操作">
              <span aria-live="polite">已选 {selectedEntries.length} 条</span>
              <button type="button" className="btn" disabled={!selectedEntries.length} onClick={() => setSelected(new Set())}>清空选择</button>
              <button type="button" className="btn danger" disabled={!selectedEntries.length} onClick={() => openDeletion(selectedEntries)}>删除选中</button>
            </div>
          )}
          <section className="requirement-section">
            <h3>历史需求讨论（{discussionCount}）</h3>
            {discussionCount === 0 ? (
              <p className="empty-state">暂无历史讨论</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th className="history-select">
                        <SelectAllHistory
                          label="全选本机历史需求讨论"
                          selected={selectedDiscussions.length}
                          total={discussionEntries.length}
                          onChange={(checked) => updateSelection(discussionEntries, checked)}
                        />
                      </th>
                      <th>运行编号</th><th>项目想法</th><th>阶段 / 状态</th><th>轮次</th><th>更新时间</th><th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {archivedDiscussions.map((archive) => (
                      <tr key={archive.process_url}>
                        <td className="history-select" />
                        <td><span className="id-text">{archive.source_discussion_run_id}</span></td>
                        <td>{archive.title}</td>
                        <td><span className="badge neutral">归档</span></td>
                        <td>—</td>
                        <td>—</td>
                        <td>
                          <div className="history-actions">
                            <button type="button" className="text-link" onClick={() => onOpenArchive(archive, 'roundtable')}>查看讨论过程</button>
                            <button type="button" className="text-link" onClick={() => onOpenArchive(archive, 'requirements')}>查看需求与方案</button>
                          </div>
                        </td>
                      </tr>
                    ))}
                    {discussions.map((run, index) => (
                      <tr key={run.run_id}>
                        <td className="history-select">
                          <input
                            type="checkbox"
                            aria-label={`选择需求讨论 ${run.run_id}`}
                            checked={selected.has(recordKey(discussionEntries[index]))}
                            onChange={(event) => updateSelection([discussionEntries[index]], event.target.checked)}
                          />
                        </td>
                        <td><span className="id-text">{run.run_id}</span></td>
                        <td>{discussionEntries[index].title}</td>
                        <td>{narrativeForDiscussionStage(run.stage)} · {narrativeForDiscussionStatus(run.status)}</td>
                        <td>{run.round ?? 0} / {run.max_rounds ?? '—'}</td>
                        <td>{formatDateTime(run.updated_at)}</td>
                        <td>
                          <div className="history-actions">
                            <button type="button" className="text-link" onClick={() => openDiscussion(run.run_id, onOpenDiscussion)}>查看过程与对话</button>
                            <button type="button" className="text-link" onClick={() => openDiscussion(run.run_id, onOpenRequirements)}>查看需求与方案</button>
                            <button
                              type="button"
                              className="text-link history-delete"
                              aria-label={`删除需求讨论 ${run.run_id}`}
                              onClick={() => openDeletion([discussionEntries[index]])}
                            >删除</button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="requirement-section">
            <h3>历史开发任务（{taskCount}）</h3>
            {taskCount === 0 ? (
              <p className="empty-state">暂无任务运行</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th className="history-select">
                        <SelectAllHistory
                          label="全选本机历史任务运行"
                          selected={selectedTasks.length}
                          total={taskEntries.length}
                          onChange={(checked) => updateSelection(taskEntries, checked)}
                        />
                      </th>
                      <th>运行编号</th><th>项目 / 计划</th><th>状态</th><th>计划版本</th><th>创建时间</th><th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {archivedTasks.map((archive) => (
                      <tr key={archive.process_url}>
                        <td className="history-select" />
                        <td><span className="id-text">{archive.run_id}</span></td>
                        <td>{archive.title}</td>
                        <td><span className="badge neutral">归档</span></td>
                        <td>—</td>
                        <td>—</td>
                        <td>
                          <div className="history-actions">
                            <button type="button" className="text-link" onClick={() => onOpenArchive(archive, 'orchestrate')}>查看执行结果</button>
                            <button type="button" className="text-link" onClick={() => onOpenArchive(archive, 'delivery')}>查看交付成果</button>
                          </div>
                        </td>
                      </tr>
                    ))}
                    {runs.map((run, index) => (
                      <tr key={run.run_id}>
                        <td className="history-select">
                          <input
                            type="checkbox"
                            aria-label={`选择任务运行 ${run.run_id}`}
                            checked={selected.has(recordKey(taskEntries[index]))}
                            onChange={(event) => updateSelection([taskEntries[index]], event.target.checked)}
                          />
                        </td>
                        <td><span className="id-text">{run.run_id}</span></td>
                        <td>
                          <div>{taskEntries[index].title}</div>

                        </td>
                        <td>{narrativeForStatus(run.status ?? 'PENDING')}</td>
                        <td>{run.plan_version ?? '—'}</td>
                        <td>{formatDateTime(run.created_at)}</td>
                        <td>
                          <div className="history-actions">
                            <button type="button" className="text-link" onClick={() => onOpenRun(run.run_id)}>查看执行结果</button>
                            {run.status === 'SUCCEEDED' && run.execution_mode === 'runner' &&
                              <button type="button" className="text-link" onClick={() => onOpenRun(run.run_id, 'delivery')}>查看交付成果</button>}
                            <button
                              type="button"
                              className="text-link history-delete"
                              aria-label={`删除任务运行 ${run.run_id}`}
                              onClick={() => openDeletion([taskEntries[index]])}
                            >删除</button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}

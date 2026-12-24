/**
 * 观测与回溯页（阶段三 · E-3 真实化）
 *
 * 数据来自 E-2 的三条 GET 接口，经 useObservation 轮询：
 * - 指标卡：观测事件数、模型调用数（含 token 合计）、任务耗时；
 * - 跨阶段时间轴：以最早 occurred_at 为 t0，按 subject_type 投影到轨道；
 * - 模型调用工件表：角色 / 节点 / input_hash / usage / latency / status；
 * - 三级回溯：技术级回放、因果级 output_hash 反查、业务级耗时与重试热点。
 *
 * 红线：没有模型调用记录时显示"尚无记录（mock 运行不产生模型调用）"，不伪造行。
 */

import { useEffect, useMemo, useRef, useState } from 'react';
import { getDiscussionRun, type DiscussionRun } from '../api/workbenchApi';
import { agentLabel } from '../constants/agentLabels';
import { statusColors } from '../constants/status';
import type { ModelCall, ModelCallQuery, Observation } from '../api/workbenchApi';
import type { TaskExecutionMode } from '../api/taskRunApi';
import type { DataSource, Task } from '../types/task';

interface Props {
  apiBase?: string;
  source: DataSource;
  tasks: Task[];
  eventCount: number;
  observations?: Observation[];
  modelCalls?: ModelCall[];
  loading?: boolean;
  error?: string | null;
  onReplay?: () => void;
  onExport?: () => void;
  executionMode?: TaskExecutionMode;
  onQueryCalls?: (filters: ModelCallQuery, signal: AbortSignal) => Promise<ModelCall[]>;
}

const EXECUTION_LABELS: Record<TaskExecutionMode, string> = {
  mock: '模拟执行',
  runner: '真实执行',
  mixed: '模拟与真实混合执行',
  unknown: '执行模式未记录',
};

const SUBJECT_LABELS: Record<string, string> = {
  run: '运行',
  stage: '阶段',
  task: '任务',
  agent: '智能体',
  model_call: '模型调用',
};

const SUBJECT_STYLES: Record<string, { background: string; label: string }> = {
  run: { background: 'var(--obs-run)', label: '运行' },
  stage: { background: 'var(--obs-stage)', label: '阶段' },
  task: { background: 'var(--obs-task)', label: '任务' },
  agent: { background: 'var(--obs-agent)', label: '智能体' },
  model_call: { background: 'var(--obs-model)', label: '模型调用' },
};

function shortHash(value?: string | null): string {
  return value ? value.slice(0, 12) : '—';
}

function formatTokens(call: ModelCall): string {
  if (!call.usage) return '—';
  return `入 ${call.usage.input_tokens} · 出 ${call.usage.output_tokens}`;
}

function formatLatency(ms: number): string {
  if (!Number.isFinite(ms)) return '—';
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`;
}

const CALL_STATUS_LABELS: Record<string, string> = {
  success: '成功',
  failed: '失败',
  budget_exhausted: '额度用尽',
  needs_input: '待补充',
};

function TraceDialog({ call, tasks, apiBase, close }: {
  call: ModelCall; tasks: Task[]; apiBase?: string; close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [discussion, setDiscussion] = useState<DiscussionRun>();
  const [error, setError] = useState(false);
  const isDiscussion = call.run_id.startsWith('RUN-');
  const task = !isDiscussion && tasks.find(t => t.task_id === call.node_id);
  const snapshot = call.input_snapshot?.trim();
  const reference = snapshot && /^(sha256:)?[0-9a-f]{64}$/i.test(snapshot);
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  useEffect(() => {
    if (!isDiscussion || apiBase === undefined) return;
    const controller = new AbortController();
    getDiscussionRun(apiBase, call.run_id, controller.signal).then(({run}) => {
      if (!controller.signal.aborted && run.run_id === call.run_id) setDiscussion(run);
    }).catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [apiBase, call.run_id, isDiscussion]);

  return <dialog ref={dialog} className="obs-trace" aria-labelledby="trace-heading"
    onCancel={close} onClick={e => { if (e.target === dialog.current) close(); }}>
    <div className="obs-trace-body">
      <div className="obs-trace-head">
        <h4 id="trace-heading">调用详情 · {agentLabel(call.role)} · {call.node_id}</h4>
        <button type="button" className="btn sm" onClick={close}>关闭</button>
      </div>
      <p>{call.model} · {new Date(call.occurred_at).toLocaleString()} · {formatLatency(call.latency_ms)} · {formatTokens(call)}</p>
      {isDiscussion && apiBase !== undefined && <div className="obs-context">
        <b>讨论原始需求</b>
        <div role="status">{discussion ? discussion.idea || '未记录需求原文' :
          error ? '无法读取关联讨论，仍可核对下方摘要。' : '正在读取关联讨论…'}</div>
        {discussion?.constraints && <div>约束　{discussion.constraints}</div>}
      </div>}
      {task && <div className="obs-context"><b>关联任务目标</b><div>{task.goal}</div>
        <p>依赖　{task.depends_on.join('、') || '无'}　规格　{task.spec_version}</p></div>}
      {snapshot && !reference
        ? <div className="obs-context"><b>输入快照</b><div>{snapshot}</div></div>
        : <p>此调用未保存完整提示词。关联上下文供追溯，摘要无法还原原文。</p>}
      <dl className="obs-trace-item">
        <dt>运行</dt><dd>{call.run_id}</dd>
        <dt>调用</dt><dd>{call.call_id}</dd>
        <dt>输入摘要</dt><dd><code>{call.input_hash}</code></dd>
        {reference && snapshot !== call.input_hash && <><dt>规格快照</dt><dd><code>{snapshot}</code></dd></>}
        <dt>输出摘要</dt><dd><code>{call.output_hash || '未登记'}</code></dd>
      </dl>
    </div>
  </dialog>;
}

export function ObservationView({
  apiBase,
  source,
  tasks,
  eventCount,
  observations = [],
  modelCalls = [],
  loading = false,
  error = null,
  onReplay,
  onExport,
  executionMode = 'unknown',
  onQueryCalls,
}: Props) {
  const [query, setQuery] = useState('');
  const [matches, setMatches] = useState<ModelCall[] | null>(null);
  const [trace, setTrace] = useState<ModelCall | null>(null);
  const [queryError, setQueryError] = useState<string | null>(null);
  const [queryBusy, setQueryBusy] = useState(false);
  const request = useRef<AbortController | null>(null);

  useEffect(() => () => request.current?.abort(), []);

  async function queryCalls(filters: ModelCallQuery, apply: (calls: ModelCall[]) => void) {
    if (!onQueryCalls) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setQueryBusy(true);
    setQueryError(null);
    try {
      const calls = await onQueryCalls(filters, controller.signal);
      if (!controller.signal.aborted) apply(calls);
    } catch (reason) {
      if (!controller.signal.aborted) setQueryError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      if (!controller.signal.aborted) setQueryBusy(false);
    }
  }

  const visibleCalls = matches ?? modelCalls;

  const totalMs = useMemo(() => {
    const durations = tasks.map((task) => (task.duration_seconds ?? 0) * 1000).filter((value) => value > 0);
    const sum = durations.reduce((acc, value) => acc + value, 0);
    return { sum, max: Math.max(1, ...durations, 1) };
  }, [tasks]);

  const totalTokens = useMemo(
    () => modelCalls.reduce((acc, call) => acc + (call.usage?.input_tokens ?? 0) + (call.usage?.output_tokens ?? 0), 0),
    [modelCalls],
  );

  const timeline = useMemo(() => {
    const stamps = observations.map((item) => Date.parse(item.occurred_at)).filter((n) => !Number.isNaN(n));
    const t0 = stamps.length ? Math.min(...stamps) : 0;
    const t1 = stamps.length ? Math.max(...stamps) : 0;
    const span = Math.max(1, t1 - t0);
    const bySubject = new Map<string, Observation[]>();
    for (const item of observations) {
      const list = bySubject.get(item.subject_type) ?? [];
      list.push(item);
      bySubject.set(item.subject_type, list);
    }
    return Array.from(bySubject.entries()).map(([subject, items]) => {
      const times = items.map((item) => Date.parse(item.occurred_at)).filter((n) => !Number.isNaN(n));
      const first = times.length ? Math.min(...times) : t0;
      const last = times.length ? Math.max(...times) : t0;
      return {
        subject,
        count: items.length,
        left: ((first - t0) / span) * 82,
        width: Math.max(3, ((last - first) / span) * 82),
      };
    });
  }, [observations]);

  const slowest = useMemo(
    () => [...tasks]
      .filter((task) => (task.duration_seconds ?? 0) > 0)
      .sort((a, b) => (b.duration_seconds ?? 0) - (a.duration_seconds ?? 0))
      .slice(0, 5),
    [tasks],
  );
  const retryHotspots = useMemo(
    () => tasks.filter((task) => (task.retry_count ?? 0) > 0).slice(0, 5),
    [tasks],
  );

  return (
    <>
      <div className="page-head">
        <div className="page-head-text">
          <h2>观测与回溯</h2>
          <p>把讨论、编排、执行放到同一条时间轴上，查看每次模型调用的耗时、用量，并追溯结论来自哪次调用。</p>
        </div>
        <div className="page-head-actions">
          <span className={`badge ${executionMode === 'runner' ? 'real' : 'sim'}`}><i />{source === 'real' ? EXECUTION_LABELS[executionMode] : '模拟推演 · 本地数据'}</span>
          <button type="button" className="btn" onClick={onExport} disabled={!onExport}>导出观测记录</button>
        </div>
      </div>

      {error && (
        <div className="card card-pad obs-degraded">
          <span className="badge obs-badge-warn"><i />降级</span>
          <span>观测接口暂不可用，保留最近一次成功数据：{error}</span>
        </div>
      )}

      <div className="metrics">
        <div className="metric"><span>观测事件</span><em>{observations.length || eventCount}</em></div>
        <div className="metric"><span>任务总耗时</span><em>{(totalMs.sum / 1000).toFixed(1)} s</em></div>
        <div className="metric"><span>最长任务</span><em>{(totalMs.max / 1000).toFixed(1)} s</em></div>
        <div className="metric"><span>模型调用</span><em>{modelCalls.length}</em></div>
        <div className="metric"><span>模型用量</span><em>{totalTokens || '—'}</em></div>
      </div>

      <section className="card">
        <div className="card-head">
          <div>
            <h3>跨阶段时间轴</h3>
            <p>把讨论、编排、执行放在同一条时间轴上查看。</p>
          </div>
          <span className="badge neutral">{loading ? '加载中…' : `${observations.length} 条观测`}</span>
        </div>
        <div className="observation-timeline">
          {timeline.length === 0 ? (
            <div className="placeholder">
              <span className="todo">空态</span>
              <b>尚无观测记录</b>
              {source === 'real' ? '运行开始后这里会按主体显示时间轴。' : '模拟推演不写观测库；切换到真实运行并推进后可见。'}
            </div>
          ) : timeline.map((row) => {
            const style = SUBJECT_STYLES[row.subject] ?? SUBJECT_STYLES.run;
            return (
              <div className="obs-row" key={row.subject}>
                <b>{SUBJECT_LABELS[row.subject] ?? row.subject} · {row.count}</b>
                <div className="obs-track">
                  <div className="obs-span" style={{ left: `${row.left}%`, width: `${row.width}%`, background: style.background }}>
                    {style.label} {row.count}
                  </div>
                </div>
              </div>
            );
          })}
          <div className="obs-axis"><span>t₀</span><span>讨论</span><span>编排</span><span>执行</span><span>现在</span></div>
        </div>
      </section>

      <section className="card">
        <div className="card-head">
          <h3>模型调用工件</h3>
          <span className="badge purple"><i />{modelCalls.length ? `${modelCalls.length} 次调用` : '暂无调用'}</span>
        </div>
        {onQueryCalls && (
          <form className="obs-search" onSubmit={(event) => {
            event.preventDefault();
            if (query.trim()) void queryCalls({ q: query.trim() }, setMatches);
          }}>
            <input aria-label="搜索模型调用" placeholder="按角色、模型或关键词搜索" value={query}
              maxLength={160} onChange={(event) => setQuery(event.target.value)} />
            <button type="submit" className="btn sm" disabled={!query.trim() || queryBusy}>搜索</button>
            {matches !== null && <button type="button" className="btn sm" onClick={() => {
              request.current?.abort();
              setQueryBusy(false);
              setQueryError(null);
              setMatches(null);
              setQuery('');
            }}>清除搜索</button>}
          </form>
        )}
        {queryError && <p className="obs-search-error" role="alert">{queryError}</p>}
        <div className="table-wrap">
          <table className="obs-calls">
            <thead>
              <tr><th>角色</th><th>节点</th><th>输入摘要</th><th>用量</th><th>耗时</th><th>状态</th><th>回溯</th></tr>
            </thead>
            <tbody>
              {visibleCalls.length === 0 ? (
                <tr><td colSpan={7} className="obs-empty">{matches ? '没有匹配的模型调用' : '尚无记录（mock 运行不产生模型调用）'}</td></tr>
              ) : visibleCalls.map((call) => (
                <tr key={call.call_id}>
                  <td>{agentLabel(call.role)}</td>
                  <td className="mono">{call.node_id || '—'}</td>
                  <td className="mono" title={call.input_hash}>{shortHash(call.input_hash)}</td>
                  <td className="mono">{formatTokens(call)}</td>
                  <td className="mono">{formatLatency(call.latency_ms)}</td>
                  <td><span className={`badge ${call.status === 'success' ? 'obs-badge-ok' : 'obs-badge-bad'}`}>{CALL_STATUS_LABELS[call.status] ?? call.status}</span></td>
                  <td><button type="button" className="btn sm" aria-haspopup="dialog" onClick={() => setTrace(call)}>查看输入</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {trace && <TraceDialog key={trace.call_id} call={trace} tasks={tasks} apiBase={apiBase} close={() => setTrace(null)} />}
      </section>

      <section className="card">
        <div className="card-head">
          <div>
            <h3>事后回溯</h3>
            <p>检查记录是否一致、追溯某次调用的输入，并找出最耗时或重试最多的任务。</p>
          </div>
        </div>
        <div className="grid-auto">
          <div className="placeholder">
            <span className="todo">回放校验</span>
            <b>检查操作记录是否一致</b>
            点击即可检查已记录的操作与当前结果是否一致。
            <div className="btn-row" style={{ marginTop: 8 }}>
              <button type="button" className="btn sm" onClick={() => void onReplay?.()} disabled={!onReplay}>回放校验</button>
            </div>
          </div>
          <div className="placeholder">
            <span className="todo">调用追溯</span>
            <b>查看结论来自哪次调用</b>
            在上方表格点击「查看输入」，即可核对关联上下文及输入、输出摘要。
          </div>
          <div className="placeholder">
            <span className="todo">耗时与重试</span>
            <b>耗时排名 / 重试最多的任务</b>
            {slowest.length === 0 && retryHotspots.length === 0
              ? '当前暂无耗时或重试数据。'
              : (
                <ul className="obs-hotspots">
                  {slowest.map((task) => <li key={`slow-${task.task_id}`}>耗时 Top：{task.task_id} · {((task.duration_seconds ?? 0)).toFixed(1)}s</li>)}
                  {retryHotspots.map((task) => <li key={`retry-${task.task_id}`}>重试：{task.task_id} · {task.retry_count} 次</li>)}
                </ul>
              )}
          </div>
        </div>
      </section>

      <section className="card card-pad">
        <div className="card-head" style={{ marginBottom: 10 }}>
          <h3>任务状态分布</h3>
          <span className="badge neutral">当前数据</span>
        </div>
        <div className="legend" style={{ border: 'none', padding: 0 }}>
          {Array.from(new Set(tasks.map((task) => task.status))).map((status) => (
            <span className="legend-item" key={status}>
              <i style={{ background: statusColors[status as keyof typeof statusColors] }} />
              {status} · {tasks.filter((task) => task.status === status).length}
            </span>
          ))}
        </div>
      </section>
    </>
  );
}

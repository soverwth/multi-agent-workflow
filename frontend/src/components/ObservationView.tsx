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

import { useMemo, useState } from 'react';
import { statusColors } from '../constants/status';
import type { ModelCall, Observation } from '../api/workbenchApi';
import type { DataSource, Task } from '../types/task';

interface Props {
  source: DataSource;
  tasks: Task[];
  eventCount: number;
  observations?: Observation[];
  modelCalls?: ModelCall[];
  loading?: boolean;
  error?: string | null;
  onReplay?: () => void;
}

const SUBJECT_LABELS: Record<string, string> = {
  run: '运行',
  stage: '阶段',
  task: '任务',
  agent: '智能体',
  model_call: '模型调用',
};

const SUBJECT_STYLES: Record<string, { background: string; label: string }> = {
  run: { background: 'var(--obs-run, #3b82f6)', label: '运行' },
  stage: { background: 'var(--obs-stage, #8b5cf6)', label: '阶段' },
  task: { background: 'var(--obs-task, #f59e0b)', label: '任务' },
  agent: { background: 'var(--obs-agent, #22c55e)', label: '智能体' },
  model_call: { background: 'var(--obs-model, #ec4899)', label: '模型调用' },
};

function shortHash(value?: string | null): string {
  return value ? value.slice(0, 12) : '—';
}

function formatTokens(call: ModelCall): string {
  if (!call.usage) return '—';
  return `${call.usage.input_tokens}/${call.usage.output_tokens}`;
}

export function ObservationView({
  source,
  tasks,
  eventCount,
  observations = [],
  modelCalls = [],
  loading = false,
  error = null,
  onReplay,
}: Props) {
  const [traceHash, setTraceHash] = useState<string | null>(null);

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

  const traced = useMemo(
    () => (traceHash ? modelCalls.filter((call) => call.output_hash === traceHash) : []),
    [modelCalls, traceHash],
  );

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
          <p>
            把讨论、编排、执行三段过程收进同一套观测体系：跨阶段时间轴、每次模型调用的输入 / 输出哈希与用量、
            以及"这个结论由哪次调用产生"的反向追溯。
          </p>
        </div>
        <div className="page-head-actions">
          <span className={`badge ${source === 'real' ? 'real' : 'sim'}`}><i />{source === 'real' ? '真实运行' : '模拟推演 · 真实编排器产物'}</span>
          <button type="button" className="btn" onClick={() => void onReplay?.()} disabled={!onReplay}>导出观测数据</button>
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
        <div className="metric"><span>token 合计</span><em>{totalTokens || '—'}</em></div>
      </div>

      <section className="card">
        <div className="card-head">
          <div>
            <h3>跨阶段时间轴</h3>
            <p>讨论 → 编排 → 执行进入同一条时间轴，而不是各做各的。</p>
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

      <div className="grid-2">
        <section className="card">
          <div className="card-head">
            <div>
              <h3>模型调用工件</h3>
              <p>每次调用都是一条带哈希的工件：run / attempt / node、input_hash、output_hash、usage、latency。</p>
            </div>
            <span className="badge purple"><i />{modelCalls.length ? `${modelCalls.length} 次调用` : 'schema v1'}</span>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr><th>角色</th><th>节点</th><th>input_hash</th><th>usage</th><th>latency</th><th>status</th></tr>
              </thead>
              <tbody>
                {modelCalls.length === 0 ? (
                  <tr><td colSpan={6}>尚无记录（mock 运行不产生模型调用）</td></tr>
                ) : modelCalls.map((call) => (
                  <tr key={call.call_id} onClick={() => setTraceHash(call.output_hash ?? null)} className="obs-call-row">
                    <td>{call.role}</td>
                    <td className="mono">{call.node_id}</td>
                    <td className="mono" title={call.input_hash}>{shortHash(call.input_hash)}</td>
                    <td className="mono">{formatTokens(call)}</td>
                    <td className="mono">{call.latency_ms} ms</td>
                    <td><span className={`badge ${call.status === 'success' ? 'obs-badge-ok' : 'obs-badge-bad'}`}>{call.status}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {traceHash && (
            <div className="obs-trace">
              <span className="badge info">因果级回溯</span>
              <span>output_hash <code>{shortHash(traceHash)}</code> → {traced.length ? `${traced.length} 次调用` : '无匹配调用'}</span>
              <button type="button" className="btn sm" onClick={() => setTraceHash(null)}>关闭</button>
            </div>
          )}
        </section>

        <section className="card">
          <div className="card-head">
            <div>
              <h3>事后回溯</h3>
              <p>技术级重放比对、因果级"产物 → 调用 → 输入版本"、业务级热点排名。</p>
            </div>
          </div>
          <div className="grid-auto" style={{ gridTemplateColumns: '1fr' }}>
            <div className="placeholder">
              <span className="todo">技术级</span>
              <b>事件回放与断点恢复</b>
              已有：编排页「回放校验 / 断点恢复」。点击此处触发回放一致性检查。
              <div className="btn-row" style={{ marginTop: 8 }}>
                <button type="button" className="btn sm" onClick={() => void onReplay?.()} disabled={!onReplay}>回放校验</button>
              </div>
            </div>
            <div className="placeholder">
              <span className="todo">因果级</span>
              <b>结论 → 模型调用 → 输入版本</b>
              点击左侧模型调用行，用 output_hash 反查产生它的调用与其 input_snapshot。
            </div>
            <div className="placeholder">
              <span className="todo">业务级</span>
              <b>耗时排名 / 重试热点</b>
              {slowest.length === 0 && retryHotspots.length === 0
                ? '当前快照暂无耗时/重试数据。'
                : (
                  <ul className="obs-hotspots">
                    {slowest.map((task) => <li key={`slow-${task.task_id}`}>耗时 Top：{task.task_id} · {((task.duration_seconds ?? 0)).toFixed(1)}s</li>)}
                    {retryHotspots.map((task) => <li key={`retry-${task.task_id}`}>重试：{task.task_id} · {task.retry_count} 次</li>)}
                  </ul>
                )}
            </div>
          </div>
        </section>
      </div>

      <section className="card card-pad">
        <div className="card-head" style={{ marginBottom: 10 }}>
          <h3>任务状态分布</h3>
          <span className="badge neutral">按当前快照</span>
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

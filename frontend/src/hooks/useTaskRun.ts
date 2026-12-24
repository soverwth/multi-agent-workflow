/**
 * B05-D24/D26：从 B02 真实接口加载任务快照和事件。
 *
 * 设计约束：
 * - 真实接口失败时**不得**把模拟数据当作真实数据展示；
 * - 同一运行轮询失败时保留最近一次成功快照，切换运行时隔离旧快照和指令结果；
 * - 事件流用后端 `/events?after=<sequence>` 做增量游标，按 sequence 去重；
 * - 轮询间隔可配置，卸载时清理定时器与在途请求。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  changeTaskRunControl,
  controlTaskRun,
  fetchTaskRun,
  recoverTask,
  replayTaskRun,
  restoreTaskRun,
  type RunEvent,
  type TaskApiConfig,
  type TaskApiResult,
  type TaskRunControlAction,
} from '../api/taskRunApi';
import type { Task } from '../types/task';

export interface UseTaskRunOptions {
  baseUrl: string;
  runId: string;
  /** 轮询间隔（毫秒）；0 表示只加载一次。 */
  pollIntervalMs?: number;
  maxParallel?: 1 | 2;
  enabled?: boolean;
}

/** 监控连接状态：在线 / 单次失败（降级） / 连续失败（离线） / 同步中 / 未开始。 */
export type RunConnection = 'idle' | 'syncing' | 'online' | 'degraded' | 'offline';

export interface ReplayResult {
  consistent: boolean;
  mismatches: { task_id: string; snapshot: string; replayed: string }[];
  eventCount: number;
  lastSequence: number;
}

export interface TaskRunState {
  tasks: Task[];
  meta: TaskApiResult['meta'] | null;
  events: RunEvent[];
  loading: boolean;
  error: string | null;
  commandError: string | null;
  lastUpdated: string | null;
  /** 连接状态，用于界面显示「断线重连中 / 最近一次快照」。 */
  connection: RunConnection;
  /** 已经同步到的事件序号（增量游标）。 */
  eventCursor: number;
  /** 最近一次回放一致性检查结果。 */
  replayResult: ReplayResult | null;
  reload: () => void;
  step: () => Promise<void>;
  runToCompletion: (maxSteps?: number) => Promise<void>;
  recover: (taskId: string, attempt?: number) => Promise<void>;
  commandPending: boolean;
  controlPending: boolean;
  changeControl: (action: TaskRunControlAction) => Promise<void>;
  replay: () => Promise<void>;
  restore: () => Promise<void>;
}

const MAX_EVENTS = 5000;

function mergeEvents(previous: RunEvent[], incoming: RunEvent[]): RunEvent[] {
  if (incoming.length === 0) return previous;
  const byKey = new Map<string, RunEvent>();
  for (const event of previous) byKey.set(event.event_id || `seq-${event.sequence}`, event);
  for (const event of incoming) byKey.set(event.event_id || `seq-${event.sequence}`, event);
  return [...byKey.values()].sort((a, b) => a.sequence - b.sequence).slice(-MAX_EVENTS);
}

interface RunRead {
  target: TaskApiConfig;
  loading: boolean;
  connection: RunConnection;
  error: string | null;
  snapshot?: TaskApiResult & { cursor: number; sampledAt: string };
}

interface RunCommand {
  target: TaskApiConfig;
  pending: boolean;
  error?: string;
  replay?: ReplayResult;
}

export function useTaskRun(options: UseTaskRunOptions): TaskRunState {
  const { baseUrl, runId, pollIntervalMs = 0, enabled = true } = options;
  const target = useMemo(() => enabled && baseUrl && runId ? { baseUrl, runId } : null, [baseUrl, enabled, runId]);
  const [read, setRead] = useState<RunRead>();
  const [command, setCommand] = useState<RunCommand>();
  const [control, setControl] = useState<RunCommand>();
  const [reloadToken, setReloadToken] = useState(0);
  const readRef = useRef<AbortController | null>(null);
  const commandRef = useRef<AbortController | null>(null);
  const controlRef = useRef<AbortController | null>(null);

  const reload = useCallback(() => {
    readRef.current?.abort();
    setReloadToken((value) => value + 1);
  }, []);

  useEffect(() => {
    if (!target) return undefined;
    const controller = new AbortController();
    readRef.current = controller;
    let inFlight = false;
    let cursor: number | undefined;
    let failures = 0;
    const load = async () => {
      if (inFlight || controller.signal.aborted) return;
      inFlight = true;
      setRead((current) => current?.target === target
        ? { ...current, loading: true, connection: current.connection === 'offline' ? 'syncing' : current.connection }
        : { target, loading: true, connection: 'syncing', error: null });
      try {
        const incremental = cursor !== undefined;
        const result = await fetchTaskRun(target, controller.signal, cursor);
        if (controller.signal.aborted) return;
        const nextCursor = result.events.reduce((max, event) => Math.max(max, event.sequence), cursor ?? 0);
        const sampledAt = new Date().toISOString();
        cursor = nextCursor;
        failures = 0;
        setRead((current) => {
          const previousEvents = incremental && current?.target === target ? current.snapshot?.events ?? [] : [];
          return {
            target, loading: false, connection: 'online', error: null,
            snapshot: { ...result, events: mergeEvents(previousEvents, result.events), cursor: nextCursor, sampledAt },
          };
        });
      } catch (caught) {
        if (controller.signal.aborted) return;
        failures += 1;
        const connection = failures >= 3 ? 'offline' : 'degraded';
        const error = caught instanceof Error ? caught.message : String(caught);
        setRead((current) => ({
          target, connection, error, loading: false, snapshot: current?.target === target ? current.snapshot : undefined,
        }));
      } finally {
        inFlight = false;
      }
    };
    void load();
    const timer = pollIntervalMs > 0 ? setInterval(() => void load(), pollIntervalMs) : null;
    return () => {
      if (timer !== null) clearInterval(timer);
      controller.abort();
    };
  }, [pollIntervalMs, reloadToken, target]);

  useEffect(() => () => {
    commandRef.current?.abort();
    controlRef.current?.abort();
  }, [target]);

  const sendCommand = useCallback(
    async (invoke: (config: TaskApiConfig, signal: AbortSignal) => Promise<ReplayResult | void>) => {
      if (!target || (commandRef.current && !commandRef.current.signal.aborted)) return;
      const controller = new AbortController();
      commandRef.current = controller;
      setCommand({ target, pending: true });
      setControl((current) => current?.target === target && !current.pending ? undefined : current);
      try {
        const replay = await invoke(target, controller.signal);
        if (controller.signal.aborted) return;
        setCommand({ target, pending: false, replay: replay ?? undefined });
        reload();
      } catch (caught) {
        if (controller.signal.aborted) return;
        setCommand({ target, pending: false, error: caught instanceof Error ? caught.message : String(caught) });
      } finally {
        if (commandRef.current === controller) commandRef.current = null;
      }
    },
    [reload, target],
  );

  const step = useCallback(
    () => sendCommand((config, signal) => controlTaskRun(config, 'step', undefined, signal)),
    [sendCommand],
  );
  const runToCompletion = useCallback(
    (maxSteps = 200) => sendCommand((config, signal) => controlTaskRun(config, 'run', maxSteps, signal, options.maxParallel)),
    [sendCommand, options.maxParallel],
  );
  const recover = useCallback(
    (taskId: string, attempt?: number) => sendCommand((config, signal) => recoverTask(config, taskId, signal, attempt)),
    [sendCommand],
  );

  const changeControl = useCallback(async (action: TaskRunControlAction) => {
    if (!target || (controlRef.current && !controlRef.current.signal.aborted)) return;
    const controller = new AbortController();
    controlRef.current = controller;
    setControl({ target, pending: true });
    setCommand((current) => current?.target === target && !current.pending ? undefined : current);
    try {
      const { run } = await changeTaskRunControl(target, action, controller.signal);
      if (controller.signal.aborted) return;
      reload();
      setRead((current) => {
        const snapshot = current?.target === target ? current.snapshot : undefined;
        if (!current || !snapshot || snapshot.meta.run_id !== run.run_id) return current;
        return { ...current, snapshot: { ...snapshot, meta: { ...snapshot.meta, status: run.status } } };
      });
      setControl({ target, pending: false });
    } catch (caught) {
      if (controller.signal.aborted) return;
      setControl({ target, pending: false, error: caught instanceof Error ? caught.message : String(caught) });
    } finally {
      if (controlRef.current === controller) controlRef.current = null;
    }
  }, [reload, target]);

  const restore = useCallback(
    () => sendCommand(async (config, signal) => { await restoreTaskRun(config, signal); }),
    [sendCommand],
  );
  const replay = useCallback(
    () => sendCommand(async (config, signal) => {
      const result = await replayTaskRun(config, signal);
      const mismatches = Array.isArray(result.mismatches)
        ? (result.mismatches as { task_id?: unknown; snapshot?: unknown; replayed?: unknown }[]).map((item) => ({
            task_id: String(item.task_id ?? ''),
            snapshot: String(item.snapshot ?? ''),
            replayed: String(item.replayed ?? ''),
          }))
        : [];
      return {
        consistent: result.consistent === true,
        mismatches,
        eventCount: typeof result.event_count === 'number' ? result.event_count : 0,
        lastSequence: typeof result.last_sequence === 'number' ? result.last_sequence : 0,
      };
    }),
    [sendCommand],
  );

  const currentRead = read?.target === target ? read : undefined;
  const snapshot = currentRead?.snapshot;
  const currentCommand = command?.target === target ? command : undefined;
  const currentControl = control?.target === target ? control : undefined;

  return {
    tasks: snapshot?.tasks ?? [],
    meta: snapshot?.meta ?? null,
    events: snapshot?.events ?? [],
    loading: Boolean(target && (!currentRead || currentRead.loading || currentCommand?.pending)),
    error: currentRead?.error ?? null,
    commandError: currentControl?.error ?? currentCommand?.error ?? null,
    lastUpdated: snapshot?.sampledAt ?? null,
    connection: currentRead?.connection ?? (target ? 'syncing' : 'idle'),
    eventCursor: snapshot?.cursor ?? 0,
    replayResult: currentCommand?.replay ?? null,
    reload,
    step,
    runToCompletion,
    recover,
    commandPending: currentCommand?.pending ?? false,
    controlPending: currentControl?.pending ?? false,
    changeControl,
    replay,
    restore,
  };
}

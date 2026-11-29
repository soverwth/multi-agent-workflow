/**
 * E-3：从 B02 真实接口轮询观测与模型调用。
 *
 * 约束与 useTaskRun 一致：
 * - 真实接口失败时不得用模拟数据冒充；保留最近一次成功快照并标记错误；
 * - mock 运行没有模型调用时返回空数组（空态由界面显示，不伪造行）；
 * - 卸载时清理定时器与在途请求。
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  listModelCalls,
  listObservations,
  type ModelCall,
  type Observation,
} from '../api/workbenchApi';

export interface UseObservationOptions {
  baseUrl: string;
  runId: string;
  enabled?: boolean;
  pollIntervalMs?: number;
}

export interface ObservationState {
  observations: Observation[];
  modelCalls: ModelCall[];
  loading: boolean;
  error: string | null;
  lastUpdated: string | null;
  reload: () => void;
}

export function useObservation(options: UseObservationOptions): ObservationState {
  const { baseUrl, runId, enabled = true, pollIntervalMs = 3000 } = options;
  const [observations, setObservations] = useState<Observation[]>([]);
  const [modelCalls, setModelCalls] = useState<ModelCall[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const inFlight = useRef(false);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  const reload = useCallback(() => setTick((value) => value + 1), []);

  useEffect(() => {
    if (!enabled || !runId) {
      return;
    }
    let cancelled = false;
    const controller = new AbortController();

    const load = async () => {
      if (inFlight.current) return;
      inFlight.current = true;
      if (mounted.current) setLoading(true);
      try {
        const [obsResult, callResult] = await Promise.all([
          listObservations(baseUrl, runId, { limit: 500 }, controller.signal),
          listModelCalls(baseUrl, runId, { limit: 500 }, controller.signal),
        ]);
        if (cancelled || !mounted.current) return;
        setObservations(obsResult.observations ?? []);
        setModelCalls(callResult.model_calls ?? []);
        setError(null);
        setLastUpdated(new Date().toISOString());
      } catch (reason) {
        if (cancelled || !mounted.current) return;
        // 保留最近一次成功数据；标记降级，绝不填充模拟数据。
        setError(reason instanceof Error ? reason.message : String(reason));
      } finally {
        inFlight.current = false;
        if (mounted.current) setLoading(false);
      }
    };

    void load();
    const timer = pollIntervalMs > 0 ? window.setInterval(() => void load(), pollIntervalMs) : undefined;
    return () => {
      cancelled = true;
      controller.abort();
      if (timer !== undefined) window.clearInterval(timer);
    };
  }, [baseUrl, runId, enabled, pollIntervalMs, tick]);

  // 未启用/无 runId 时派生空态，不在 effect 里 setState（避免级联渲染）。
  const active = enabled && Boolean(runId);
  return {
    observations: active ? observations : [],
    modelCalls: active ? modelCalls : [],
    loading: active ? loading : false,
    error: active ? error : null,
    lastUpdated,
    reload,
  };
}

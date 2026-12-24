import { describe, expect, it } from 'vitest';
import { mapSnapshotTask } from '../api/taskRunApi';
import { executing, formatElapsed, issueAdvice, phaseDetail, problemRoot, progressLabel } from './executionProgress';

const started_at = '2026-12-16T12:00:00Z';

describe('二阶段执行过程', () => {
  it('展示真实阶段、请求上限和历史尝试，忽略没有合法时间的阶段', () => {
    const model = { phase: 'model', started_at, timeout_seconds: 90, token_limit: 16384, model: 'local-fixture' };
    const task = mapSnapshotTask({
      state: 'RUNNING', progress: [model, { phase: 'receive', started_at }, null, { phase: 'checks' }],
      attempts: [{ state: 'RETRYING', progress: [model] }],
    });
    expect(progressLabel(task)).toBe('接收模型输出');
    expect(phaseDetail(task.progress![0])).toContain('超时 90 秒');
    expect(task.attempts[0].progress).toEqual([model]);
    expect(formatElapsed(62005)).toBe('1 分 2 秒');
    expect(formatElapsed(-3)).toBe('—');
  });

  it('旧运行不伪造进度，失败与重试优先于上一次的阶段', () => {
    expect(progressLabel(mapSnapshotTask({ state: 'RUNNING' }))).toBe('执行中');
    const raw = { error: 'MODEL_API_TIMEOUT', progress: [{ phase: 'model', started_at }] };
    expect(progressLabel(mapSnapshotTask({ ...raw, state: 'FAILED' }))).toBe('失败');
    expect(progressLabel(mapSnapshotTask({ ...raw, state: 'READY' }))).toBe('等待重试');
    expect(executing(mapSnapshotTask({ state: 'WAITING_DEPENDENCY' }))).toBe(false);
  });

  it('沿多级依赖定位失败源，保留测试断言，跳过未选分支', () => {
    const tasks = [
      mapSnapshotTask({ task_id: 'A', state: 'FAILED', error: 'CHECKS_FAILED: wrong', can_retry_program: true,
        test_results: [{ test_id: 'TC1', status: 'FAIL', detail: '缺少标题' }] }),
      mapSnapshotTask({ task_id: 'B', state: 'BLOCKED', blocked_reason: 'upstream_failed:A' }),
      mapSnapshotTask({ task_id: 'C', state: 'BLOCKED', blocked_reason: 'upstream_failed:B' }),
      mapSnapshotTask({ task_id: 'D', state: 'BLOCKED', blocked_reason: 'decision_route_not_taken' }),
    ];
    expect(problemRoot(tasks[2], tasks)).toBe(tasks[0]);
    expect(problemRoot(tasks[3], tasks)).toBeUndefined();
    expect(tasks[0].evidence[0].detail).toBe('缺少标题');
    expect(tasks[0].can_retry_program).toBe(true);
    expect(tasks[0].can_recover).toBe(false);
  });

  it('结果未知时优先核对调用，不引导重复执行', () => {
    const task = mapSnapshotTask({state:'BLOCKED', blocked_reason:'MODEL_API_TIMEOUT',
      attempts:[{attempt_id:1, state:'BLOCKED', fault:{code:'RESULT_UNKNOWN',action:'reconcile'}}]});
    expect(issueAdvice(task).stage).toBe('observation');
    expect(task.can_recover).toBe(false);
  });

  it('超时恢复指向最近一次请求，并标记复用的源码', () => {
    const task = mapSnapshotTask({ state: 'BLOCKED', can_reconcile_timeout: true,
      progress: [{ phase: 'model', started_at, delivery_stage: '1/3 后端接口' },
        { phase: 'model', started_at, delivery_stage: '2/3 前端联调' }, { phase: 'receive', started_at }],
      attempts: [{ attempt_id: 1, state: 'BLOCKED', fault: { code: 'RESULT_UNKNOWN', action: 'reconcile' } }] });
    expect(issueAdvice(task).title).toContain('2/3 前端联调');
    expect(issueAdvice(task).detail).toContain('计费');
    expect(phaseDetail({ phase: 'validate', started_at, reused: true })).toContain('复用');
  });

  it.each([
    ['MODEL_TRUNCATED: length', 'overview'], ['MODEL_API_TIMEOUT: slow', 'overview'],
    ['MODEL_OUTPUT_INVALID: 大模型 API 返回 HTTP 429: busy', 'overview'],
    ['CHECKS_FAILED: wrong', 'agents'], ['review_rejected', 'agents'],
    ['PATH_OUT_OF_SCOPE', 'spec'], ['PACKAGE_FAILED', 'delivery'],
    ['MODEL_INVALID_JSON', 'observation'], ['unknown', 'orchestrate'],
  ])('为 %s 提供可达的处理页面', (error, stage) => {
    expect(issueAdvice(mapSnapshotTask({ state: 'FAILED', error })).stage).toBe(stage);
  });
});

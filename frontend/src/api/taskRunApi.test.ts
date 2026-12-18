import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  mapSnapshotTask,
  patchPlan,
  replayTaskRun,
  restoreTaskRun,
  statusFromEvents,
  type RunEvent,
} from './taskRunApi';

function event(type: string, taskId: string | null, sequence: number): RunEvent {
  return {
    event_id: `e-${sequence}`,
    sequence,
    type,
    task_id: taskId,
    plan_version: 'P1',
    input_snapshot: 'snap-1',
    occurred_at: '2026-11-20T10:00:00+08:00',
  };
}

describe('mapSnapshotTask', () => {
  it('把后端快照字段映射为界面 Task，并保留版本与尝试信息', () => {
    const task = mapSnapshotTask(
      {
        task_id: 'T-01',
        goal: '实现接口',
        state: 'REVIEWING',
        role_id: 'BE-01',
        block_id: 'B04',
        depends_on: ['T-00'],
        input_snapshot: 'snap-9',
        artifacts: [{ path: 'backend/handler.py', sha256: 'abcdef123456', kind: 'source' }],
        attempts: [{ attempt_id: 2, retry_count: 1, state: 'SUCCEEDED', started_at: 't1', finished_at: 't2' }],
        evidence_refs: ['legacy'],
        test_results: [
          { test_id: 'TC-PASS', status: 'PASS', log_sha256: 'test-hash' },
          { test_id: 'TC-FAIL', status: 'FAIL' },
        ],
        review: { decision: 'changes_requested', findings: [{ code: 'F-1', severity: 'blocking', message: '缺少测试' }] },
        duration_seconds: 1.25,
      },
      'real',
    );

    expect(task.status).toBe('REVIEWING');
    expect(task.assignee).toBe('BE-01');
    expect(task.depends_on).toEqual(['T-00']);
    expect(task.input_snapshot).toBe('snap-9');
    expect(task.outputs[0].version).toBe('abcdef12');
    expect(task.attempts[0].result).toBe('success');
    expect(task.evidence).toEqual([
      { case_id: 'TC-PASS', passed: true, detail: '日志哈希 test-hash' },
      { case_id: 'TC-FAIL', passed: false, detail: '' },
    ]);
    expect(task.review?.decision).toBe('changes_requested');
    expect(task.objections).toHaveLength(1);
    expect(task.objections[0].reason).toContain('缺少测试');
    expect(task.duration_seconds).toBe(1.25);
    expect(task.source).toBe('real');
  });

  it('未知状态归一化为 PENDING，避免界面崩溃', () => {
    expect(mapSnapshotTask({ task_id: 'T', state: 'SOMETHING_NEW' }).status).toBe('PENDING');
  });
});

describe('statusFromEvents', () => {
  it('按事件顺序覆盖任务状态，未知事件不改变结果', () => {
    const states = statusFromEvents([
      event('TASK_READY', 'T-1', 1),
      event('TASK_STARTED', 'T-1', 2),
      event('TASK_ACCEPTED', 'T-1', 3),
      event('TASK_RETRY_SCHEDULED', 'T-2', 4),
      event('SOMETHING_ELSE', 'T-2', 5),
    ]);
    expect(states['T-1']).toBe('SUCCEEDED');
    expect(states['T-2']).toBe('RETRYING');
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown) {
  return { ok: true, json: async () => body, status: 200, statusText: 'OK' };
}

it('保存依赖编辑时保留原计划的产物路径、预算和图语义', async () => {
  const original = {
    task_id: 'T-02',
    goal: '原目标',
    depends_on: [],
    outputs: ['work/expected.md'],
    project_id: 'test-project',
    timeout: 300,
    retry_budget: 2,
    node_type: 'task',
  };
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse({ plan: { document: { revision: 3, tasks: [original] } } }))
    .mockResolvedValueOnce(jsonResponse({ revision: 4 }));
  vi.stubGlobal('fetch', fetchMock);
  const draft = mapSnapshotTask({
    task_id: original.task_id,
    goal: '原目标',
    depends_on: ['T-01'],
    artifacts: [{ path: 'work/actual.md' }],
  });

  await patchPlan('http://127.0.0.1:7100', 'PLAN-TEST-v1.2', { tasks: [draft] });

  expect(fetchMock).toHaveBeenNthCalledWith(
    2,
    'http://127.0.0.1:7100/api/task-plans/PLAN-TEST-v1.2',
    expect.objectContaining({
      method: 'PATCH',
      body: JSON.stringify({ tasks: [{ ...original, depends_on: ['T-01'] }], expected_revision: 3 }),
    }),
  );
});

it('保存节点内容时区分预期输出与已生成文件', async () => {
  const original = {
    task_id: 'T01', goal: '原目标', depends_on: [], outputs: ['original.md'],
    inputs: ['S1'], acceptance: ['原验收条件'], required_test_ids: ['TC-01'],
    priority: 'P1', write_scope: ['work/'],
  };
  const draft = {
    ...mapSnapshotTask({ ...original, artifacts: [{ path: 'actual.md' }] }),
    goal: '新目标', planned_outputs: ['expected.md'], inputs: ['S1', '设计条目'],
    acceptance: ['新验收条件'], required_test_ids: ['TC-02'], priority: 'P0',
  };
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse({ plan: { document: { revision: 2, tasks: [original] } } }))
    .mockResolvedValueOnce(jsonResponse({ revision: 3 }));
  vi.stubGlobal('fetch', fetchMock);

  await patchPlan('http://127.0.0.1:7100', 'PLAN-TEST-v1.1', { tasks: [draft] });

  expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ expected_revision: 2, tasks: [{
    ...original, goal: '新目标', inputs: ['S1', '设计条目'], outputs: ['expected.md'],
    acceptance: ['新验收条件'], required_test_ids: ['TC-02'], priority: 'P0',
  }] });
});

/**
 * 回归：B02 的 replay/restore 响应带一层包装（`{replay: {...}}` / `{restore: {...}}`）。
 * 早期实现直接读顶层 `consistent`，导致回放校验永远显示“发现 0 处不一致”之外的失败态。
 */
describe('replay/restore 解包 B02 的响应包装', () => {
  it('replayTaskRun 读取 replay 包装体里的判定结果', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({
      replay: {
        run_id: 'TASK-RUN-1',
        consistent: true,
        mismatches: [],
        event_count: 42,
        last_sequence: 42,
      },
    }));
    vi.stubGlobal('fetch', fetchMock);

    const result = await replayTaskRun({ baseUrl: 'http://127.0.0.1:7100', runId: 'TASK-RUN-1' });

    expect(result.consistent).toBe(true);
    expect(result.event_count).toBe(42);
    expect(fetchMock).toHaveBeenCalledWith(
      'http://127.0.0.1:7100/api/task-runs/TASK-RUN-1/replay',
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('restoreTaskRun 读取 restore 包装体', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({
      restore: { run_id: 'TASK-RUN-1', completed: 8, pending: [] },
    }));
    vi.stubGlobal('fetch', fetchMock);

    const result = await restoreTaskRun({ baseUrl: 'http://127.0.0.1:7100/', runId: 'TASK-RUN-1' });

    expect(result.completed).toBe(8);
    expect(fetchMock).toHaveBeenCalledWith(
      'http://127.0.0.1:7100/api/task-runs/TASK-RUN-1/restore',
      expect.anything(),
    );
  });
});

import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  createDiscussionRun,
  exportPrdDocument,
  getDesignSpec,
  getDiscussionRun,
  getPrdDocument,
  getVisualization,
  listDiscussionRuns,
  listTaskRuns,
  refineDesignContract,
  reviewDesignSemantics,
  updatePrdDocument,
} from './workbenchApi';

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, ok = true) {
  return {
    ok,
    json: async () => body,
    status: ok ? 200 : 400,
    statusText: ok ? 'OK' : 'Bad Request',
  };
}

describe('workbenchApi 真实接口适配', () => {
  it('读取讨论运行列表并去掉地址尾部斜杠', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ runs: [{ run_id: 'RUN-1', idea: '报名工具', stage: 'INTAKE', status: 'READY' }] }),
    );
    vi.stubGlobal('fetch', fetchMock);

    const data = await listDiscussionRuns('http://127.0.0.1:7100/');

    expect(fetchMock).toHaveBeenCalledWith('http://127.0.0.1:7100/api/runs', expect.anything());
    expect(data.runs[0].run_id).toBe('RUN-1');
  });

  it('提交项目想法走 POST /api/runs 并携带完整字段', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ run: { run_id: 'RUN-2', idea: '活动签到', stage: 'INTAKE', status: 'READY' } }),
    );
    vi.stubGlobal('fetch', fetchMock);

    const data = await createDiscussionRun('http://127.0.0.1:7100', {
      idea: '活动签到',
      constraints: '不接入支付',
      scenario: 'normal',
      max_rounds: 2,
    });

    expect(fetchMock).toHaveBeenCalledWith(
      'http://127.0.0.1:7100/api/runs',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          idea: '活动签到',
          constraints: '不接入支付',
          scenario: 'normal',
          max_rounds: 2,
        }),
      }),
    );
    expect(data.run.run_id).toBe('RUN-2');
  });

  it('读取讨论详情与设计规格时转义运行编号', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ run: { run_id: 'RUN/3', idea: 'x', stage: 'INTAKE', status: 'READY' } }))
      .mockResolvedValueOnce(jsonResponse({ design_spec: { project_id: 'demo' }, source_run_id: 'RUN/3' }));
    vi.stubGlobal('fetch', fetchMock);

    await getDiscussionRun('http://127.0.0.1:7100', 'RUN/3');
    const spec = await getDesignSpec('http://127.0.0.1:7100', 'RUN/3');

    expect(fetchMock).toHaveBeenNthCalledWith(1, 'http://127.0.0.1:7100/api/runs/RUN%2F3', expect.anything());
    expect(fetchMock).toHaveBeenNthCalledWith(2, 'http://127.0.0.1:7100/api/runs/RUN%2F3/design-spec', expect.anything());
    expect(spec.design_spec).toEqual({ project_id: 'demo' });
  });

  it('读取真实可视化证据，并支持契约细化与语义评审', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ visual_history: [], scorecard: [], clarification_history: [] }))
      .mockResolvedValueOnce(jsonResponse({ design_spec: { design_review: { semantic_status: 'PENDING_AGENT_REVIEW' } } }))
      .mockResolvedValueOnce(jsonResponse({ design_spec: { design_review: { semantic_status: 'PASSED' } } }));
    vi.stubGlobal('fetch', fetchMock);

    await getVisualization('http://127.0.0.1:7100', 'RUN/4');
    await refineDesignContract('http://127.0.0.1:7100', 'RUN/4');
    const reviewed = await reviewDesignSemantics('http://127.0.0.1:7100', 'RUN/4');

    expect(fetchMock).toHaveBeenNthCalledWith(1, 'http://127.0.0.1:7100/api/runs/RUN%2F4/visualization', expect.anything());
    expect(fetchMock).toHaveBeenNthCalledWith(2, 'http://127.0.0.1:7100/api/runs/RUN%2F4/refine-design', expect.objectContaining({
      method: 'POST',
      body: '{}',
    }));
    expect(fetchMock).toHaveBeenNthCalledWith(3, 'http://127.0.0.1:7100/api/runs/RUN%2F4/semantic-review', expect.objectContaining({
      method: 'POST',
      body: '{}',
    }));
    expect(reviewed.design_spec.design_review).toEqual({ semantic_status: 'PASSED' });
  });

  it('读取、编辑并导出独立 PRD，保存时携带版本号', async () => {
    const prd = {
      schema_version: 'prd.v1', run_id: 'RUN/5', title: '活动报名', revision: 1,
      status: 'CONFIRMED', generation_source: 'llm', confirmed_by: ['产品经理'],
      edited_at: '', note: '', overview: { idea: '活动报名', constraints: '', problem: '', assumptions: [] },
      proposal: {}, requirements: [], open_questions: [], versions: [],
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ prd }))
      .mockResolvedValueOnce(jsonResponse({ run: { run_id: 'RUN/5' }, prd: { ...prd, revision: 2 } }))
      .mockResolvedValueOnce(jsonResponse({ filename: 'RUN-5_PRD_r2.md', mime: 'text/markdown', content: '# PRD' }));
    vi.stubGlobal('fetch', fetchMock);

    await getPrdDocument('http://127.0.0.1:7100', 'RUN/5');
    await updatePrdDocument('http://127.0.0.1:7100', 'RUN/5', {
      expected_revision: 1,
      title: '活动报名与签到',
      overview: { constraints: '移动端', problem: '统计费时', assumptions: [] },
      proposal: '先完成报名与签到。',
      requirements: [{ req_id: 'R1', description: '发布活动', acceptance: ['名称为空时提示'] }],
      open_questions: [],
    });
    await exportPrdDocument('http://127.0.0.1:7100', 'RUN/5');

    expect(fetchMock).toHaveBeenNthCalledWith(1, 'http://127.0.0.1:7100/api/runs/RUN%2F5/prd', expect.anything());
    expect(fetchMock).toHaveBeenNthCalledWith(2, 'http://127.0.0.1:7100/api/runs/RUN%2F5/prd', expect.objectContaining({
      method: 'PATCH',
      body: expect.stringContaining('"expected_revision":1'),
    }));
    expect(fetchMock).toHaveBeenNthCalledWith(3, 'http://127.0.0.1:7100/api/runs/RUN%2F5/export-prd', expect.objectContaining({
      method: 'POST', body: '{"format":"markdown"}',
    }));
  });

  it('读取任务运行列表，并在接口报错时抛出后端错误信息', async () => {
    const okFetch = vi.fn().mockResolvedValue(jsonResponse({ runs: [{ run_id: 'TASK-RUN-1' }] }));
    vi.stubGlobal('fetch', okFetch);
    const data = await listTaskRuns('http://127.0.0.1:7100');
    expect(data.runs[0].run_id).toBe('TASK-RUN-1');

    const failFetch = vi.fn().mockResolvedValue(jsonResponse({ error: '运行不存在' }, false));
    vi.stubGlobal('fetch', failFetch);
    await expect(listTaskRuns('http://127.0.0.1:7100')).rejects.toThrow('运行不存在');
  });
});

import {
  deliveryPackageUrl,
  generateDeliveryScaffold,
  getDeliveryTypes,
  getFrontendVersion,
  packageDelivery,
  restartRuntime,
  startRuntime,
  stopRuntime,
} from './workbenchApi';

describe('成果交付接口', () => {
  it('读取前端构建版本与交付类型', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ version: 'abc123', built_at: '2026-12-17T00:00:00Z', entry: '/assets/index-abc.js', file_count: 3 }))
      .mockResolvedValueOnce(jsonResponse({ types: ['single-page', 'full-web-project'], default: 'single-page', entries: {} }));
    vi.stubGlobal('fetch', fetchMock);

    const version = await getFrontendVersion('http://127.0.0.1:7100/');
    const types = await getDeliveryTypes('http://127.0.0.1:7100/');

    expect(fetchMock).toHaveBeenNthCalledWith(1, 'http://127.0.0.1:7100/api/frontend/version', expect.anything());
    expect(fetchMock).toHaveBeenNthCalledWith(2, 'http://127.0.0.1:7100/api/delivery/types', expect.anything());
    expect(version.version).toBe('abc123');
    expect(types.types).toContain('full-web-project');
  });

  it('脚手架、打包与受控进程请求携带正确参数', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ written: [] }));
    vi.stubGlobal('fetch', fetchMock);

    await generateDeliveryScaffold('http://127.0.0.1:7100', 'TASK-RUN-1', 5101);
    await packageDelivery('http://127.0.0.1:7100', 'TASK-RUN-1');
    await startRuntime('http://127.0.0.1:7100', 'TASK-RUN-1');
    await stopRuntime('http://127.0.0.1:7100', 'TASK-RUN-1', 'token-123');
    await restartRuntime('http://127.0.0.1:7100', 'TASK-RUN-1', 'token-123');

    expect(fetchMock.mock.calls[0][0]).toBe('http://127.0.0.1:7100/api/delivery/TASK-RUN-1/scaffold');
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ port: 5101 });
    expect(JSON.parse(fetchMock.mock.calls[3][1].body)).toEqual({ run_id: 'TASK-RUN-1', owner_token: 'token-123' });
    expect(deliveryPackageUrl('http://127.0.0.1:7100/', 'TASK-RUN-1'))
      .toBe('http://127.0.0.1:7100/api/delivery/TASK-RUN-1/package');
  });
});

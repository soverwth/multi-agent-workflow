import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';
import { withBrowser, waitUntil } from './browserHarness.mjs';

const base = process.argv[2] ?? 'http://127.0.0.1:7100/';
const DISCUSSION_A = 'RUN-000000000A';
const DISCUSSION_B = 'RUN-000000000B';
const TASK_A = 'TASK-RUN-AUDIT-A';
const TASK_B = 'TASK-RUN-AUDIT-B';

function useProjectFixtures(discussionA, discussionB, taskA, taskB) {
  const discussions = [discussionA, discussionB].map((run_id) => ({
    run_id, idea: '工作台回归项目 ' + run_id, status: 'COMPLETED', stage: 'DONE', round: 1,
    blackboard: { claims: [], objections: [], stances: [] }, events: [],
  }));
  const runs = [taskA, taskB].map((run_id, index) => ({
    run_id, status: 'READY', input_snapshot: 'fixture', project_id: run_id,
    plan_id: 'PLAN-' + run_id, plan_version: 'v1', completed: 0, total: 1,
    source_discussion_run_id: discussions[index].run_id,
    tasks: [{ task_id: 'T01', goal: run_id, state: 'READY', depends_on: [] }],
  }));
  const originalFetch = window.fetch.bind(window);
  window.runRequests = [];
  window.fetch = (input, options) => {
    const { pathname, search } = new URL(input, location.href);
    const [, api, resource, runId, action] = pathname.split('/');
    if (api !== 'api') return originalFetch(input, options);
    if (resource === 'history' && runId === 'archives') return Promise.resolve(Response.json({ archives: [] }));
    if (resource === 'runs') {
      if (!runId) return Promise.resolve(Response.json({ runs: discussions }));
      const run = discussions.find((item) => item.run_id === runId);
      if (run && action === 'messages') return Promise.resolve(Response.json({ messages: [] }));
      if (run && !action) return Promise.resolve(Response.json({ run }));
    }
    if (resource === 'task-runs') {
      if (!runId) return Promise.resolve(Response.json({ runs }));
      const run = runs.find((item) => item.run_id === runId);
      if (run) {
        window.runRequests.push({ runId, action, search });
        if (!action) return Promise.resolve(Response.json({ run }));
        if (action === 'events') return Promise.resolve(Response.json({ events: [] }));
        if (action === 'dag') return Promise.resolve(Response.json({ dag: { nodes: [], edges: [] } }));
        if (action === 'run') return new Promise((resolve) => {
          window.finishRun = () => resolve(Response.json({ error: '延迟返回的工单错误' }, { status: 409 }));
        });
      }
    }
    return originalFetch(input, options);
  };
}

await withBrowser(async (cdp) => {
  const page = await cdp.openPage(base);
  const evaluate = (fn, ...args) => page.evaluate('(' + fn + ')(' + args.map((value) => JSON.stringify(value)).join(',') + ')');
  const click = (selector, label = '', rowId = '') => waitUntil(() => evaluate((selector, label, rowId) => {
    const button = [...document.querySelectorAll(selector)].find((element) =>
      !element.disabled && element.textContent.includes(label) && (!rowId || element.closest('tr')?.textContent.includes(rowId)));
    if (!button) return false;
    button.click();
    return true;
  }, selector, label, rowId), label || selector);
  const shows = (selector, label) => evaluate((selector, label) =>
    Boolean(document.querySelector(selector)?.textContent.includes(label)), selector, label);
  const navigate = (label) => click('.stage-item', label);
  const openTask = async (runId) => {
    await navigate('历史项目');
    await click('.history-actions button', '查看执行结果', runId);
    await waitUntil(() => shows('.meta-line', runId), runId);
  };

  await evaluate(useProjectFixtures, DISCUSSION_A, DISCUSSION_B, TASK_A, TASK_B);
  await click('.project-section .project-card');
  assert.equal(await shows('.source-switch .active', '模拟推演'), true);
  await waitUntil(() => evaluate(() => Boolean(document.querySelector('.react-flow__node'))), '模拟任务图');

  await click('.source-switch button', '真实接口');
  await navigate('历史项目');
  await click('.history-actions button', '查看过程与对话', DISCUSSION_A);
  assert.equal(await evaluate(() => document.querySelector('input[aria-label="任务运行编号"]').value), TASK_A);
  await openTask(TASK_B);
  await navigate('需求讨论');
  await waitUntil(() => shows('.app-content', DISCUSSION_B), '与任务运行对应的需求讨论');
  assert.equal(await shows('.app-content', DISCUSSION_A), false);
  await evaluate(() => { window.runRequests.length = 0; });
  await delay(3400);
  assert.equal(await evaluate(() => window.runRequests.some((item) =>
    item.action === 'events' && item.search.includes('after='))), false, '讨论页暂停任务轮询');

  await navigate('编排与执行');
  await click('.run-controls button', '运行至完成');
  await waitUntil(() => evaluate(() => Boolean(window.finishRun)), '等待执行指令');
  await evaluate(() => { window.runRequests.length = 0; });
  await waitUntil(() => evaluate((runId) => window.runRequests.some((item) =>
    item.runId === runId && item.action === 'events' && item.search.includes('after=')), TASK_B), '监控继续轮询');
  assert.ok(await evaluate(() => [...document.querySelectorAll('.run-controls button')].find((node) =>
    node.textContent === '运行至完成')?.disabled));
  assert.equal(await shows('.run-controls [role="status"]', '正在处理运行指令'), true);
  assert.equal(await evaluate(() => window.runRequests.some((item) => item.action === 'dag')), false);

  await openTask(TASK_A);
  await evaluate(() => { window.finishRun(); });
  await waitUntil(() => evaluate((runId) => window.runRequests.some((item) =>
    item.runId === runId && item.action === 'events' && item.search.includes('after=')), TASK_A), '新运行继续同步');
  assert.equal(await shows('.app-content', '延迟返回的工单错误'), false);
  await openTask(TASK_B);
  await waitUntil(() => evaluate(() => [...document.querySelectorAll('.run-controls button')].some((node) =>
    node.textContent === '运行至完成' && !node.disabled)), '重新打开时可继续运行');
  assert.equal(await shows('.app-content', '延迟返回的工单错误'), false);
  console.log('通过模拟与真实模式隔离、跨阶段项目关联、长指令并发保护及增量轮询检查。');
});

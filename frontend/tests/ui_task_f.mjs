import { randomUUID } from 'node:crypto';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';

const evaluate = (page, fn, ...args) => page.evaluate(`(${fn})(${args.map((arg) => JSON.stringify(arg)).join(',')})`);

async function waitFor(page, expression) {
  for (let attempt = 0; attempt < 70; attempt += 1) {
    const value = await page.evaluate(expression);
    if (value) return value;
    await sleep(100);
  }
  throw new Error(`浏览器等待超时：${expression}`);
}

const contains = (selector, text) => `document.querySelector(${JSON.stringify(selector)})?.textContent.includes(${JSON.stringify(text)})`;

async function click(page, selector, text) {
  const expression = `[...document.querySelectorAll(${JSON.stringify(selector)})].find(el => !el.disabled && el.textContent.trim() === ${JSON.stringify(text)})`;
  await waitFor(page, `Boolean(${expression})`);
  await page.evaluate(`${expression}.click()`);
}

async function fill(page, selector, value) {
  await evaluate(page, (sel, text) => {
    const element = document.querySelector(sel);
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), 'value').set.call(element, text);
    element.dispatchEvent(new Event(element instanceof HTMLSelectElement ? 'change' : 'input', { bubbles: true }));
  }, selector, value);
}

function mockDiscussion() {
  const fetchReal = window.fetch;
  const discussions = new Map();
  window.fetch = async (input, options) => {
    const { pathname } = new URL(input, location.href);
    const method = options?.method ?? 'GET';
    if (pathname === '/api/runs' && method === 'POST') {
      const run = {
        run_id: `RUN-F-MOCK-${discussions.size + 1}`, stage: 'INTAKE', status: 'READY', round: 1,
        blackboard: { claims: [], objections: [], stances: [], open_questions: [] }, events: [],
      };
      discussions.set(run.run_id, { run, messages: [] });
      return Response.json({ run }, { status: 201 });
    }
    const item = discussions.get(pathname.split('/')[3]);
    if (!item) return fetchReal(input, options);
    const { run, messages } = item;
    if (pathname.endsWith('/messages') && method === 'GET') return Response.json({ messages: [...messages].reverse() });
    if (pathname.endsWith('/messages') || pathname.endsWith('/roundtable')) {
      if (run.status === 'RUNNING') {
        await new Promise((resolve) => { window.acceptFeedback = resolve; });
      }
      const { text, content, action, target_role, opponent_role, ref_id } = JSON.parse(options.body);
      const id = `MSG-${run.run_id}-${messages.length + 1}`;
      const message = {
        run_id: run.run_id, message_id: id, role: 'user', kind: action ? 'roundtable' : 'user',
        content: content ?? text, action, target_role, opponent_role, ref_id,
      };
      messages.push(message);
      return Response.json({ queued: true, message_id: id, pending_count: messages.filter((item) => !item.consumed_at).length, message }, { status: 202 });
    }
    if (pathname.endsWith('/step') && window.delayEvaluation && !window.finishEvaluation) {
      run.stage = 'EVALUATE';
      run.status = 'RUNNING';
      run.blackboard.open_questions = ['首版支持哪些平台？', '是否需要联网？'];
      run.blackboard.objections = [{
        objection_id: 'O001', status: 'open', content: '发布范围需要确认',
        guidance: { proposal: '首版仅在本地运行', check: '验证离线启动' },
      }];
      await new Promise((resolve) => { window.finishEvaluation = resolve; });
      run.status = 'READY';
      run.stage = 'CRITIQUE';
      return Response.json({ run });
    }
    if (pathname.endsWith('/step')) {
      item.messages = messages.map((message) => {
        if (message.consumed_at) return message;
        if (message.kind === 'roundtable') {
          run.events.push({ payload: { message_id: message.message_id, responses: [message.target_role ?? '质疑者', message.opponent_role]
            .filter(Boolean).map((role) => ({ role, reply: '圆桌测试回应' })) } });
        }
        return { ...message, consumed_at: '2026-12-01T00:00:00Z', applied_to: 'BL-F' };
      });
      run.blackboard.claims = [{ claim_id: 'C001', role: '产品经理', content: '圆桌测试观点' }];
      run.stage = 'DIVERGE';
    }
    return Response.json({ run });
  };
}

function rejectFirstMessage() {
  const fetchReal = window.fetch;
  let reject = true;
  window.fetch = (input, options) => {
    if (reject && options?.method === 'POST' && new URL(input, location.href).pathname.endsWith('/messages')) {
      reject = false;
      return Promise.resolve(Response.json({ error: '圆桌测试：暂时无法发送' }, { status: 422 }));
    }
    return fetchReal(input, options);
  };
}

function delayMessageReceipt() {
  const fetchReal = window.fetch;
  window.fetch = async (input, options) => {
    const response = await fetchReal(input, options);
    if (options?.method === 'POST' && new URL(input, location.href).pathname.endsWith('/messages')
      && JSON.parse(options.body).content === '上一场讨论的迟到回执') {
      await new Promise((resolve) => { window.releaseRoundtableReceipt = resolve; });
    }
    return response;
  };
}

async function verifyRoundtable({ cdp, base, openPage, openStage, check, integration }) {
  console.log('\n[F-1 圆桌]');
  const scripts = integration ? [] : [mockDiscussion];
  scripts.push(rejectFirstMessage, delayMessageReceipt);
  const page = await openPage(cdp, base, scripts.map((fn) => `(${fn})();`).join('\n'));
  await click(page, '.source-switch button', '真实接口');
  await openStage(page, '项目总览');
  await fill(page, '#project-idea', '为学校设计失物招领工具，支持认领审核');
  await fill(page, 'select[aria-label="讨论推进方式"]', 'manual');
  await click(page, '.project-create-card button', '提交想法，创建项目');
  const input = 'textarea[aria-label="圆桌插话"]';
  await waitFor(page, `Boolean(document.querySelector('${input}'))`);
  if (integration) {
    await click(page, '.page-head-actions button', '推进一阶段');
    await waitFor(page, contains('.discussion-checkpoint', '提出想法'));
  }
  await fill(page, input, '插话测试：请纳入隐私限制');
  await click(page, '.roundtable-composer button', '发送');
  await waitFor(page, contains('.roundtable-composer [role="alert"]', '暂时无法发送'));
  check(await page.evaluate(`document.querySelector('${input}').value.includes('隐私限制')`), '发送失败保留输入');
  await click(page, '.roundtable-composer button', '发送');
  await waitFor(page, contains('.roundtable-receipt', '下一阶段边界应用'));
  await waitFor(page, contains('.chat-log', '待应用'));
  check(await page.evaluate(contains('.chat-log', '插话测试：请纳入隐私限制')), '插话进入讨论记录并显示待应用');

  await click(page, '.page-head-actions button', '推进一阶段');
  await waitFor(page, contains('.chat-log', '已应用'));
  const plainPostEntries = await evaluate(page, () => [...document.querySelectorAll('.chat-log > div')]
    .find((item) => item.textContent.includes('插话测试：请纳入隐私限制'))?.querySelectorAll(':scope > .chat-msg').length ?? 0);
  check(plainPostEntries === 1, '普通插话作为用户约束消费，不自动向质疑者提问');
  const actions = [
    ['点名发言', '技术架构师'], ['追问观点', '产品经理'],
    ['要求举证', '产品经理'], ['让两位评审辩论', '技术架构师'],
  ];
  for (const [label, role] of actions) {
    await click(page, '.chat-tools button', label);
    await waitFor(page, `Boolean(document.querySelector('.roundtable-targets select'))`);
    await fill(page, '.roundtable-targets select', role);
    if (label === '让两位评审辩论') await fill(page, '.roundtable-targets label:nth-child(2) select', '质疑者');
    if (label === '要求举证') {
      const refSelector = '.roundtable-targets label:nth-child(2) select';
      const ref = await waitFor(page, `document.querySelector('${refSelector}')?.options[1]?.value`);
      await fill(page, refSelector, ref);
    }
    await fill(page, input, `圆桌测试 ${label}`);
    await click(page, '.roundtable-composer button', '发送');
    await waitFor(page, contains('.chat-log', `圆桌测试 ${label}`));
  }
  await click(page, '.page-head-actions button', '推进一阶段');
  await waitFor(page, `!document.querySelector('.chat-log')?.textContent.includes('待应用')`);
  const debate = await evaluate(page, () => {
    const context = [...document.querySelectorAll('.chat-log > div')].find((item) => item.textContent.includes('圆桌测试 让两位评审辩论'));
    return [...context.querySelectorAll(':scope > .chat-msg b')].map((name) => name.textContent);
  });
  check(debate.length === 3 && debate[1].includes('技术架构师') && debate[2].includes('质疑者'), '四项指令在阶段边界应用，辩论双方回复');

  await click(page, '.chat-tools button', '插话');
  await fill(page, input, '上一场讨论的迟到回执');
  await click(page, '.roundtable-composer button', '发送');
  await waitFor(page, 'Boolean(window.releaseRoundtableReceipt)');
  await openStage(page, '项目总览');
  await fill(page, '#project-idea', '创建第二场讨论以验证草稿隔离');
  await fill(page, 'select[aria-label="讨论推进方式"]', 'manual');
  await click(page, '.project-create-card button', '提交想法，创建项目');
  await waitFor(page, `document.querySelector('${input}')?.disabled === false`);
  await fill(page, input, '第二场讨论的新草稿');
  await page.evaluate('window.releaseRoundtableReceipt()');
  await sleep(200);
  check(await page.evaluate(`document.querySelector('${input}').value === '第二场讨论的新草稿'`), '上一场讨论的迟到回执保留当前草稿');
}

async function verifyInFlightFeedback({ cdp, base, openPage, openStage, check }) {
  console.log('\n[讨论推进中补充说明]');
  const page = await openPage(cdp, base, `(${mockDiscussion})(); (${rejectFirstMessage})();`);
  await click(page, '.source-switch button', '真实接口');
  await openStage(page, '项目总览');
  await fill(page, '#project-idea', '离线笔记工具');
  await page.evaluate('window.delayEvaluation = true');
  await click(page, '.project-create-card button', '提交想法，创建项目');
  const form = '.discussion-feedback';
  await waitFor(page, `document.querySelector('.discussion-checkpoint[data-status="RUNNING"] ${form}') !== null`);
  await page.evaluate(`document.querySelectorAll('.discussion-prompt').forEach(item => { item.open = true; })`);
  const position = await page.evaluate(`(() => {
    const field = document.querySelector('${form} textarea');
    field.scrollIntoView({ block: 'center' });
    const rect = field.getBoundingClientRect();
    return { x: rect.x + 12, y: rect.y + 12 };
  })()`);
  for (const type of ['mousePressed', 'mouseReleased']) {
    await page.send('Input.dispatchMouseEvent', { type, ...position, button: 'left', clickCount: 1 });
  }
  await page.send('Input.insertText', { text: '只支持桌面浏览器' });
  const hasDraft = `document.querySelector('${form} textarea').value === '只支持桌面浏览器'`;
  check(await page.evaluate(hasDraft), '收敛分歧期间可以点击输入补充说明');
  check(await page.evaluate(`!document.querySelector('.discussion-option input').matches(':disabled')`), '同时可以选择异议处理方案');
  await click(page, form + ' button', '提交给评审');
  await waitFor(page, contains(form + ' [role="alert"]', '暂时无法发送'));
  check(await page.evaluate(hasDraft), '提交出错后可直接重试原回答');
  await click(page, form + ' button', '提交给评审');
  await waitFor(page, 'Boolean(window.acceptFeedback)');
  check(await page.evaluate(`document.querySelector('${form} button').disabled
    && !document.querySelectorAll('${form} textarea')[1].disabled`), '提交时只锁定当前问题，其他问题仍可填写');
  await page.evaluate('window.acceptFeedback()');
  await waitFor(page, contains('.discussion-pending', '1 条'));
  check(await page.evaluate(contains('.chat-log', '澄清问题：首版支持哪些平台？\n我的补充：只支持桌面浏览器')), '回答带上对应问题，在运行中入队');
  await click(page, '.page-head-actions button', '暂停自动推进');
  await page.evaluate('window.finishEvaluation()');
  await click(page, '.page-head-actions button', '推进一阶段');
  await waitFor(page, contains('.chat-log', '已应用'));
  check(await page.evaluate(contains(form, '已读取')), '应用后更新原问题的回执');
}

async function verifyAutomaticDiscussion({ cdp, base, openPage, openStage, check }) {
  const page = await openPage(cdp, base);
  await click(page, '.source-switch button', '真实接口');
  await openStage(page, '项目总览');
  await fill(page, '#project-idea', '离线笔记工具');
  await click(page, '.project-create-card button', '提交想法，创建项目');
  await waitFor(page, contains('.discussion-decision', '是否进入方案评审'));
  const id = await page.evaluate("document.querySelector('.page-head-actions .badge').title");
  const read = async () => (await (await fetch(base + '/api/runs/' + id)).json()).run;
  await sleep(500);
  const before = await read();
  check(before.stage === 'PROPOSAL_REVIEW' && !before.blackboard.r1, '创建后自动完成普通步骤，未经同意不会定稿');
  await click(page, '.discussion-decision button', '暂不推进');
  await waitFor(page, contains('.discussion-checkpoint', '讨论已暂停'));
  await click(page, '.page-head-actions button', '恢复讨论');
  await waitFor(page, contains('.discussion-decision', '是否进入方案评审'));
  await click(page, '.discussion-decision button', '同意，评审并定稿');
  await waitFor(page, contains('.discussion-checkpoint', '需求讨论已完成'));
  const after = await read();
  check(after.events.filter(e => e.type === 'USER_CONTINUED').length === 1
    && after.events.filter(e => e.type === 'R1_PUBLISHED').length === 1, '恢复后仍需确认，只发布一次定稿');
}

async function verifyObjectionGuidance({ cdp, base, openPage, openStage, check }) {
  console.log('\n[异议处理与复议]');
  async function post(path, body) {
    const response = await fetch(base + path, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
    if (!response.ok) throw new Error(`${path} 返回 ${response.status}`);
    return response.json();
  }

  const { run: { run_id: runId } } = await post('/api/runs', { idea: '交友平台年龄核验回归测试', max_rounds: 1 });
  const runPath = `/api/runs/${runId}`;
  await post(`${runPath}/roundtable`, { action: 'demand_evidence', text: '年龄校验是否会长期保存身份证原件？', target_role: '质疑者' });
  await post(`${runPath}/until-control-point`, {});

  const page = await openPage(cdp, base);
  await click(page, '.source-switch button', '真实接口');
  await openStage(page, '历史项目');
  const row = `[...document.querySelectorAll('tbody tr')].find(el => el.textContent.includes(${JSON.stringify(runId)}))`;
  await waitFor(page, `Boolean(${row})`);
  await page.evaluate(`${row}.querySelector('button').click()`);
  await waitFor(page, contains('.discussion-history', '完整讨论记录'));
  await waitFor(page, contains('.discussion-history', '年龄校验是否会长期保存身份证原件'));
  check(await page.evaluate(contains('.discussion-history', '完成本轮互相质疑')), '历史记录包含各轮事件与用户对话');
  await click(page, '.discussion-view-switch button', '当前进度与待办');
  await waitFor(page, contains('.discussion-checkpoint', '待复核异议'));
  await waitFor(page, contains('.objection-guidance-list', '演示时无需上传身份证'));
  check(await page.evaluate(contains('.objection-guidance-list', '上线前要核实')), '显示通俗解释、可试方案和待核实条件');
  await click(page, '.page-head-actions button', '让智能体拟方案并复议');
  await waitFor(page, `${contains('.metrics', '2 / 2')} && ${contains('.page-head-actions .badge', '已停止')}`);
  const { run } = await (await fetch(base + runPath)).json();
  check(run.status === 'STOPPED' && !run.blackboard.r1 && run.blackboard.objections[0]?.status === 'open',
    '无需填写技术答案即可复议，缺证据仍保持开放');
  const response = '.discussion-checkpoint .discussion-prompt';
  const choice = `[...document.querySelectorAll('${response} .discussion-option')].find(el => el.textContent.includes('演示时无需上传身份证'))`;
  await waitFor(page, `Boolean(${choice})`);
  await page.evaluate(`(() => {
    const option = ${choice};
    option.closest('details').open = true;
    option.querySelector('input').click();
  })()`);
  await waitFor(page, `!${choice}.closest('form').querySelector('button[type="submit"]').disabled`);
  await page.evaluate(`${choice}.closest('form').querySelector('button[type="submit"]').click()`);
  await waitFor(page, contains('.discussion-checkpoint', '评审会在下一次推进时读取'));
  const { messages } = await (await fetch(base + runPath + '/messages')).json();
  check(messages.some((item) => item.content.includes('希望评审复核的做法') && !item.consumed_at), '选择现有做法会写入对应异议的待处理消息');
}

async function verifyQueryPreview({ cdp, base, openPage, openStage, check }) {
  const page = await openPage(cdp, base);
  await click(page, '.source-switch button', '真实接口');
  await openStage(page, '项目总览');
  await fill(page, '#project-idea', '按任务需求调用不同 agent 的平台，先实现桌面端查询');
  await click(page, '.project-create-card button', '提交想法，创建项目');
  await waitFor(page, contains('.review-preview', '3 项功能 · 8 条验收条件'));
  check(await page.evaluate(contains('.discussion-decision', '未调用大模型')), '评审前展示真实来源、功能与验收数量');
  await click(page, '.discussion-decision button', '查看并编辑草案');
  await waitFor(page, contains('.prd-document', '按任务需求匹配 Agent'));
  check(await page.evaluate(contains('.prd-document', '能力目录')), '待评审草案包含路由技术方案');
  await click(page, '.prd-notice button', '返回需求讨论');
  await waitFor(page, contains('.discussion-decision', '同意，评审并定稿'));
  await click(page, '.discussion-decision button', '同意，评审并定稿');
  await waitFor(page, contains('.discussion-checkpoint', '需求讨论已完成'));
  await click(page, '.page-head-actions button', '查看需求与方案 →');
  await waitFor(page, contains('.prd-document', '8 条验收条件'));
  check(await page.evaluate(contains('.prd-document', '按任务需求匹配 Agent')), '同意后定稿保留同一份查询草案和验收条件');
}

async function verifySpecificationDocuments({ cdp, base, openPage, openStage, check }) {
  console.log('\n[需求与设计规格审查]');
  const post = async (path, payload) => {
    const response = await fetch(base + path, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
    });
    if (!response.ok) throw new Error(`${path} 返回 ${response.status}`);
    return response.json();
  };
  const { run: { run_id: runId } } = await post('/api/runs', { idea: '制作短视频小程序规格审查测试' });
  await post(`/api/runs/${runId}/until-control-point`, {});
  const snapshot = await (await fetch(`${base}/api/runs/${runId}/specification-review`)).json();
  const script = `
    window.specificationDownloads = [];
    const files = new Map();
    const createObjectURL = URL.createObjectURL.bind(URL);
    URL.createObjectURL = (blob) => {
      const url = createObjectURL(blob);
      files.set(url, blob);
      return url;
    };
    document.addEventListener('click', (event) => {
      const anchor = event.target;
      if (!(anchor instanceof HTMLAnchorElement) || !anchor.download || !files.has(anchor.href)) return;
      event.preventDefault();
      const blob = files.get(anchor.href);
      blob.text().then((text) => window.specificationDownloads.push({ filename: anchor.download, type: blob.type, text }));
    });
  `;
  const page = await openPage(cdp, base, script);
  await click(page, '.source-switch button', '真实接口');
  await openStage(page, '需求与方案');
  await waitFor(page, `Boolean(document.querySelector('#discussion-select option[value="${runId}"]'))`);
  await fill(page, '#discussion-select', runId);
  await waitFor(page, contains('[aria-label="需求规格"]', '发布短视频'));
  check(await page.evaluate(`document.querySelector('[aria-label="需求规格"]').innerText.includes('异常与边界场景')`),
    '需求页默认展示主流程与异常场景');
  await click(page, '[aria-label="需求规格"] button', '下载标准版');

  await openStage(page, '规格与计划');
  await fill(page, '.spec-source-row input', runId);
  await click(page, '.spec-source-row button', '查看规格');
  await waitFor(page, contains('[aria-label="设计规格"]', '接口定义'));
  check(await page.evaluate('document.querySelector("[aria-label=设计规格] table") && !document.querySelector("[aria-label=设计规格] pre")'),
    '设计页以表格审查规格，无原始 JSON 预览');
  await click(page, '[aria-label="设计规格"] button', '下载设计规格');
  const files = await waitFor(page, 'window.specificationDownloads.length === 2 && window.specificationDownloads');
  check([snapshot.standard, snapshot.design].every((doc) => files.some((file) => (
    file.filename === doc.filename && file.type.startsWith('text/markdown') && file.text === doc.markdown
  ))), '两份下载均为 Markdown，内容匹配所审查的版本');
}

function mockPlan() {
  const fetchReal = window.fetch;
  const runId = 'TASK-F-MOCK';
  const tasks = ['T01', 'T02'].map((task_id) => ({ task_id, goal: task_id, depends_on: [], state: 'PENDING' }));
  const current = {
    run_id: runId, plan_id: 'PLAN-F-MOCK', plan_version: 'PLAN-F-v1', tasks, total: 2, completed: 0, status: 'READY',
    project_id: 'F', input_snapshot: 'sha256:mock', spec_version: 'v1', contract_version: 'v1',
  };
  window.fetch = (input, options) => {
    const { pathname } = new URL(input, location.href);
    if (pathname === `/api/task-runs/${runId}`) return Promise.resolve(Response.json({
      run: { ...current, deliverable_url: window.__showMockPreview ? `/preview/${runId}/` : undefined },
    }));
    if (pathname.endsWith(`/${runId}/dag`)) return Promise.resolve(Response.json({ dag: { nodes: [], edges: [] } }));
    if (pathname.endsWith(`/${runId}/events`)) return Promise.resolve(Response.json({ events: [] }));
    if (pathname === '/api/task-plans/PLAN-F-MOCK') {
      if (options?.method === 'PATCH') return Promise.resolve(Response.json({
        error: { code: 'REVISION_CONFLICT', message: '计划已更新到 v4', current_revision: 4 },
      }, { status: 409 }));
      return Promise.resolve(Response.json({ plan: { plan_id: current.plan_id, document: { revision: 1, tasks } } }));
    }
    return fetchReal(input, options);
  };
}

export async function verifyPlan({ cdp, base, openPage, openStage, dragPointer, check, integration }) {
  console.log('\n[F-2 版本冲突与 F-5 交付预览]');
  const request = async (path, body) => {
    const response = await fetch(base + path, body && {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(JSON.stringify(result));
    return result;
  };
  let seed = null;
  if (integration) {
    const fixture = new URL('../../b01-spec-planner/docs/fixtures/lab-equipment-loan.spec.md', import.meta.url);
    const spec = (await readFile(fixture, 'utf8')).replace(
      'project_id: lab-equipment-loan', `project_id: task-f-${randomUUID().slice(0, 8)}`,
    );
    seed = await request('/api/task-runs/from-spec', { spec_text: spec });
  }
  const runId = seed?.run.run_id ?? 'TASK-F-MOCK';
  const planRoute = seed && '/api/task-plans/' + encodeURIComponent(seed.plan.plan_id);
  const roots = seed ? (await request(planRoute)).plan.document.tasks.filter((task) => task.depends_on.length === 0) : [];
  const [source = 'T01', target = 'T02', alternate = target] = roots.map((task) => task.task_id);
  const save = (page) => click(page, '.plan-view-switch button', '保存为新版本');
  const draft = async (destination, upstream = source) => {
    const page = await openPage(cdp, base, integration ? undefined : `(${mockPlan})();`);
    await page.send('Emulation.setDeviceMetricsOverride', { width: 3000, height: 3600, deviceScaleFactor: 1, mobile: false });
    await click(page, '.source-switch button', '真实接口');
    await fill(page, 'input[aria-label="任务运行编号"]', runId);
    await click(page, '.header-inputs button', '加载运行');
    await waitFor(page, `Boolean(document.querySelector('.react-flow__node[data-id="${destination}"]'))`);
    if (!integration) {
      await click(page, '.plan-edit-toolbar button', '新增任务');
      await fill(page, 'input[aria-label="新任务目标"]', '模拟未保存任务');
      await click(page, '.plan-edit-toolbar button', '确认新增');
      await waitFor(page, contains('.draft-badge', '未保存'));
      return page;
    }
    await sleep(600);
    const [from, to] = await evaluate(page, (parent, child) => [parent, child].map((id, index) => {
      const handle = document.querySelector(`.react-flow__node[data-id="${id}"] .react-flow__handle-${index ? 'left' : 'right'}`);
      const box = handle.getBoundingClientRect();
      return { x: box.left + box.width / 2, y: box.top + box.height / 2 };
    }), upstream, destination);
    await dragPointer(page, from, to);
    await waitFor(page, contains('.draft-badge', '未保存'));
    return page;
  };

  if (!integration) {
    const page = await draft(target);
    await save(page);
    await waitFor(page, contains('dialog[open]', '计划已更新到 v4，你的编辑基于 v1'));
    check(await page.evaluate('document.querySelector("dialog")?.contains(document.activeElement)'), 'v4 冲突弹窗接管键盘焦点');
    await click(page, 'dialog button', '放弃我的修改');
    await waitFor(page, '!document.querySelector(".draft-badge, dialog[open]")');
    await openStage(page, '成果交付');
    check(!await page.evaluate('Boolean(document.querySelector(".delivery-primary-actions a[target=\\"_blank\\"]"))'), '没有交付 URL 时隐藏入口');
    await page.evaluate('window.__showMockPreview = true');
    const url = await waitFor(page, 'document.querySelector(\'.delivery-primary-actions a[target="_blank"]\')?.href');
    check(url === `${base}/preview/${runId}/`, '有交付 URL 时显示打开预览');
    return;
  }

  const first = await draft(target);
  const second = await draft(alternate, alternate === target ? target : source);
  await click(first, '.plan-view-switch button', '任务分解');
  await waitFor(first, contains('.decomposition-view', '计划版本 v1'));
  check(await first.evaluate('document.querySelectorAll(".decomposition-column").length === 3 && Boolean(document.querySelector(".decomposition-header select"))'),
    '任务分解视图从计划读取需求、设计条目与任务节点');
  const updatedGoal = '可视化任务节点的验收更新';
  await first.evaluate(`Array.from(document.querySelectorAll('.decomposition-task')).find(item => item.dataset.taskId === ${JSON.stringify(target)}).click()`);
  await click(first, '.detail-panel button', '编辑节点');
  await fill(first, '.task-node-editor textarea[name="goal"]', updatedGoal);
  await click(first, '.task-node-editor button', '应用到草稿');
  await waitFor(first, contains('.detail-goal', updatedGoal));
  await save(first);
  await waitFor(first, contains('.plan-view-switch', '已保存为 v2'));
  await waitFor(first, contains('.decomposition-view', '计划版本 v2'));
  const revisedRunId = await first.evaluate('document.querySelector(\'input[aria-label="任务运行编号"]\').value');
  check(await first.evaluate(contains('.detail-goal', updatedGoal)), '保存后自动打开新计划并保留节点编辑');
  await save(second);
  await waitFor(second, contains('dialog[open]', '计划已更新到 v2，你的编辑基于 v1'));
  check(await second.evaluate(contains('.draft-badge', '未保存')), '真实双标签页冲突时保留草稿');
  if (alternate === target) throw new Error('真实测试规格需要三个独立任务');
  await click(second, 'dialog button', '基于最新版本重做');
  await waitFor(second, contains('.plan-view-switch', '计划已更新到 v2'));
  const edge = (destination) => `Boolean(document.querySelector('.react-flow__edge[data-id="${source}-${destination}"]'))`;
  await waitFor(second, `${edge(target)} && ${edge(alternate)}`);
  await save(second);
  await waitFor(second, contains('.plan-view-switch', '已保存为 v3'));
  const latest = (await request(`${planRoute}?latest=true`)).plan.document;
  check(latest.tasks.find((task) => task.task_id === target).goal === updatedGoal, '合并其他草稿时保留已保存的节点内容');
  check([target, alternate].every((id) => latest.tasks.find((task) => task.task_id === id).depends_on.includes(source)),
    '重新应用保留两次独立编辑并成功保存 v3');
  check((await request('/api/task-runs/' + runId)).run.plan_id === seed.plan.plan_id, '原运行仍关联旧计划');

  const previewRoot = process.env.B05_PREVIEW_TEST_ROOT;
  if (!previewRoot) throw new Error('请设置 B05_PREVIEW_TEST_ROOT 指向隔离的 B02 交付目录');
  if (!/^TASK-RUN-[A-Z0-9-]+$/.test(revisedRunId) || revisedRunId === runId) throw new Error('预览必须使用本次新建的运行');
  const previewPath = join(previewRoot, revisedRunId);
  await mkdir(previewPath, { recursive: true });
  await writeFile(join(previewPath, 'index.html'), '<html lang="zh"><body>F5 preview test</body></html>', {flag:'wx'});
  await waitFor(first, `fetch('/api/task-runs/${revisedRunId}').then(r => r.json()).then(({ run }) => Boolean(run.deliverable_url))`);
  await openStage(first, '成果交付');
  const href = await waitFor(first, 'document.querySelector(\'.delivery-primary-actions a[target="_blank"]\')?.href');
  check(href === `${base}/preview/${revisedRunId}/`, '预览链接指向新计划的运行并在新标签打开');
  await first.send('Page.bringToFront');
  const { x, y } = await evaluate(first, () => {
    const preview = document.querySelector('.delivery-primary-actions a[target="_blank"]');
    preview.scrollIntoView({block:'center'});
    const box = preview.getBoundingClientRect();
    return { x: box.x + box.width / 2, y: box.y + box.height / 2 };
  });
  await first.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
  await first.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
  for (let attempt = 0; attempt < 40; attempt += 1) {
    const { targetInfos: tabs } = await cdp.send('Target.getTargets');
    const target = tabs.find((tab) => tab.url === href);
    if (target) {
      const { sessionId } = await cdp.send('Target.attachToTarget', { targetId: target.targetId, flatten: true });
      await waitFor({ evaluate: (expression) => cdp.evaluate(expression, sessionId) }, contains('body', 'F5 preview test'));
      check(true, '实际点击新标签载入交付网页');
      return;
    }
    await sleep(100);
  }
  throw new Error('预览链接未打开新标签');
}

export async function verifyTaskF(options) {
  await verifyRoundtable(options);
  await verifyInFlightFeedback(options);
  if (options.integration) {
    await verifyAutomaticDiscussion(options);
    await verifyQueryPreview(options);
    await verifyObjectionGuidance(options);
    await verifySpecificationDocuments(options);
  }
  await verifyPlan(options);
}

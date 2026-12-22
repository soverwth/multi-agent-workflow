/**
 * B05 无头浏览器冒烟测试（Chrome DevTools Protocol，无第三方依赖）。
 *
 * 覆盖：
 *  1. 首页提供自定义模型设置，编排与执行页渲染任务 DAG 与九态图例。
 *  2. 任务计划视图四个页签：依赖 DAG / 甘特排期 / 时间线 / 事件流都能渲染。
 *  3. 切换到「失败」模拟运行后出现 BLOCKED 节点与阻塞原因。
 *  4. 点击节点后详情面板展示输入/输出/依赖/验收/测试/日志/提交/缺陷 + 人工介入。
 *  5. 八页面导航可切换，每页标题与关键区块渲染。
 *  6. 02 项目主理人页含想法输入、agent 共识确认、模型 API 状态；03 需求讨论 / 09 观测与回溯占位页渲染。
 *  7. 04 规格与计划页含模型 API 配置、设计规格查看、从设计规格启动。
 *  8. 切换到「真实接口」且后端不可达时显示错误，且不展示模拟数据。
 *  9. C-1a：拖动后重渲染位置保留、拖线新增依赖、草稿徽标出现。
 *
 * 运行：node tests/ui_smoke.mjs [http://localhost:4321] [--layout-only | --task-f | --task-f-integration]
 */

import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { verifyTaskF } from './ui_task_f.mjs';

const BASE = process.argv.slice(2).find((arg) => !arg.startsWith('--')) || 'http://127.0.0.1:4321';
const LAYOUT_ONLY = process.argv.includes('--layout-only');
const TASK_F_INTEGRATION = process.argv.includes('--task-f-integration');
const TASK_F_ONLY = TASK_F_INTEGRATION || process.argv.includes('--task-f');
const CHROME_CANDIDATES = [
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
  'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
  'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
  'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
];
const PORT = Number(process.env.B05_TEST_CDP_PORT || 9333);
const profile = mkdtempSync(join(tmpdir(), 'b05-smoke-'));
let failures = 0;

function check(condition, message, detail = '') {
  if (condition) {
    console.log(`  PASS ${message}`);
  } else {
    failures += 1;
    console.error(`  FAIL ${message}${detail ? ` — ${detail}` : ''}`);
  }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function waitForEndpoint(url, attempts = 60) {
  for (let index = 0; index < attempts; index += 1) {
    try {
      const response = await fetch(url);
      if (response.ok) return await response.json();
    } catch {
      /* not ready yet */
    }
    await sleep(250);
  }
  throw new Error(`等待 ${url} 超时`);
}

class Cdp {
  constructor(socket) {
    this.socket = socket;
    this.nextId = 1;
    this.pending = new Map();
    socket.addEventListener('message', (event) => {
      const message = JSON.parse(event.data);
      const entry = this.pending.get(message.id);
      if (entry) {
        this.pending.delete(message.id);
        if (message.error) entry.reject(new Error(message.error.message));
        else entry.resolve(message.result);
      }
    });
  }

  send(method, params = {}, sessionId = undefined) {
    const id = this.nextId++;
    const message = { id, method, params };
    if (sessionId) message.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.socket.send(JSON.stringify(message));
    });
  }

  async evaluate(expression, sessionId = undefined) {
    const result = await this.send(
      'Runtime.evaluate',
      { expression, returnByValue: true, awaitPromise: true },
      sessionId,
    );
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text || '页面脚本异常');
    }
    return result.result.value;
  }
}

async function connect() {
  const version = await waitForEndpoint(`http://127.0.0.1:${PORT}/json/version`);
  const socket = new WebSocket(version.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, { once: true });
    socket.addEventListener('error', () => reject(new Error('CDP 连接失败')), { once: true });
  });
  return new Cdp(socket);
}

async function openPage(cdp, url, beforeScript) {
  const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
  const page = {
    sessionId,
    send: (method, params = {}) => cdp.send(method, params, sessionId),
    evaluate: (expression) => cdp.evaluate(expression, sessionId),
  };
  await page.send('Page.enable');
  await page.send('Runtime.enable');
  if (beforeScript) await page.send('Page.addScriptToEvaluateOnNewDocument', { source: beforeScript });
  await page.send('Page.navigate', { url });
  await sleep(2500);
  return page;
}

/** 点击八页面导航里的某一页。 */
async function openStage(page, label) {
  const clicked = await page.evaluate(`
    (() => {
      const item = Array.from(document.querySelectorAll('.stage-item'))
        .find((button) => button.textContent.includes(${JSON.stringify(label)}));
      if (!item) return false;
      item.click();
      return true;
    })()
  `);
  await sleep(600);
  return clicked;
}

/** 点击「任务计划视图」里的某个页签。 */
async function openPlanView(page, label) {
  const clicked = await page.evaluate(`
    (() => {
      const button = Array.from(document.querySelectorAll('.plan-view-switch button'))
        .find((item) => item.textContent.trim() === ${JSON.stringify(label)});
      if (!button) return false;
      button.click();
      return true;
    })()
  `);
  await sleep(600);
  return clicked;
}

async function main() {
  const executable = CHROME_CANDIDATES.find((candidate) => existsSync(candidate));
  if (!executable) throw new Error('未找到 Chrome/Edge 可执行文件');

  console.log(`B05 UI smoke: ${BASE}`);
  const child = spawn(
    executable,
    [
      '--headless=new',
      '--disable-gpu',
      '--no-sandbox',
      '--no-first-run',
      '--hide-scrollbars',
      '--window-size=1600,1000',
      `--remote-debugging-port=${PORT}`,
      `--user-data-dir=${join(profile, 'ud')}`,
      'about:blank',
    ],
    { stdio: 'ignore' },
  );

  try {
    const cdp = await connect();
    const dockerDemo = process.argv.indexOf('--docker-acceptance');
    if (dockerDemo !== -1) {
      const { verifyDockerDelivery } = await import('./ui_docker_delivery.mjs');
      await verifyDockerDelivery({base:BASE, cdp, openPage, sleep}, process.argv[dockerDemo+1]);
      cdp.socket.close();
      return;
    }
    const demoIndex = process.argv.indexOf('--review-demo');
    if (demoIndex !== -1) {
      const { verifyReviewDemo } = await import('./ui_review_demo.mjs');
      await verifyReviewDemo({base:BASE, cdp, openPage, sleep}, process.argv[demoIndex+1]);
      cdp.socket.close();
      return;
    }
    if (!TASK_F_ONLY && LAYOUT_ONLY) {
      await verifyPlanEditing(cdp);
    } else if (!TASK_F_ONLY) {
      await verifyStages(cdp);
      await verifySuccess(cdp);
      await verifyPlanViews(cdp);
      await verifyFailure(cdp);
      await verifyDetailPanel(cdp);
      await verifyWorkbench(cdp);
      await verifySpecPage(cdp);
      await verifyRealError(cdp);
      await verifyPlanEditing(cdp);
    }
    if (!LAYOUT_ONLY) {
      await verifyTaskF({
        cdp, base: BASE, openPage, openStage, dragPointer, check, integration: TASK_F_INTEGRATION,
      });
    }
    cdp.socket.close();
  } finally {
    child.kill();
    await sleep(500);
  }

  console.log(failures === 0 ? '\nB05 UI smoke: PASS' : `\nB05 UI smoke: ${failures} FAILURE(S)`);
  if (failures > 0) process.exitCode = 1;
}

async function verifyStages(cdp) {
  console.log('\n[侧边栏导航]');
  const page = await openPage(cdp, BASE);

  const home = await page.evaluate(`(() => {
    const panel = document.querySelector('details.model-settings');
    return {
      stage: document.querySelector('.stage-item[aria-current="page"] b')?.textContent,
      heading: panel?.querySelector('summary')?.textContent,
      presets: [...(panel?.querySelectorAll('.model-settings-toolbar button') ?? [])].map((button) => button.textContent.trim()),
    };
  })()`);
  check(home.stage === '项目总览' && home.heading === '自定义模型设置', '首页展示自定义模型设置');
  check(home.presets.join(',') === 'DeepSeek 预设', '主页提供 DeepSeek 预设');
  await page.evaluate(`document.querySelector('.model-settings-toolbar button')?.click()`);
  const modelValue = await page.evaluate(`document.querySelector('input[aria-label="模型名称"]')?.value`);
  check(modelValue === 'deepseek-chat', '预设填入模型名称');

  const stageCount = await page.evaluate(`document.querySelectorAll('.stage-item').length`);
  check(stageCount === 10, `导航含 10 个页面（实际 ${stageCount}）`);

  const labels = [
    ['项目总览', '项目总览'],
    ['项目主理人', '项目主理人'],
    ['需求讨论', '需求讨论'],
    ['需求与方案', '需求与方案'],
    ['规格与计划', '规格与计划'],
    ['智能体执行', '智能体'],
    ['成果交付', '成果交付'],
    ['观测与回溯', '观测与回溯'],
    ['历史项目', '历史项目'],
  ];
  for (const [label, heading] of labels) {
    const clicked = await openStage(page, label);
    const content = await page.evaluate('document.querySelector(".app-content")?.innerText ?? ""');
    check(clicked && content.includes(heading), `「${label}」页渲染出「${heading}」`);
  }

  // 侧栏按阶段分组
  const groups = await page.evaluate(`document.querySelectorAll('.sidebar-section').length`);
  check(groups === 4, `侧栏分 4 组（项目 / 阶段一 / 阶段二 / 阶段三）（实际 ${groups}）`);

  await openStage(page, '编排与执行');
  const backText = await page.evaluate('document.body.innerText');
  check(backText.includes('任务计划视图'), '可切回「编排与执行」页');
  const noSix = await page.evaluate(`document.body.innerText.includes('六人确认')`);
  check(!noSix, '界面不再出现「六人确认」');
}

async function verifySuccess(cdp) {
  console.log('\n[成功场景：依赖 DAG]');
  const page = await openPage(cdp, BASE);
  await openStage(page, '编排与执行');

  const nodeCount = await page.evaluate(`document.querySelectorAll('.react-flow__node').length`);
  check(nodeCount >= 20, `DAG 节点数量 >= 20（实际 ${nodeCount}）`);

  const text = await page.evaluate('document.body.innerText');
  check(text.includes('多智能体协作开发平台') && text.includes('编排与执行'), '顶栏品牌与当前页渲染');
  check(text.includes('任务计划视图'), '任务计划视图渲染');
  check(text.includes('甘特排期'), '甘特排期入口渲染');
  check(text.includes('workflow.json'), 'workflow.json 导出入口渲染');
  check(text.includes('task.md'), 'task.md 导出入口渲染');
  check(text.includes('回放校验'), '回放校验入口渲染');
  check(text.includes('断点恢复'), '断点恢复入口渲染');
  for (const label of ['已生成', '就绪', '执行中', '等依赖', '验收中', '失败', '重试中', '已阻塞', '已通过']) {
    check(text.includes(label), `九态图例含「${label}」`);
  }
  check(text.includes('模拟数据'), '明确标注模拟数据来源');
  check(text.includes('TASK-RUN-FX-OK'), '展示运行编号');
  check(text.includes('完成 24/24'), '展示完成计数');

  const legendCount = await page.evaluate(`document.querySelectorAll('.legend-item').length`);
  check(legendCount === 9, `图例条目为 9 个（实际 ${legendCount}）`);

  const badNodes = await page.evaluate(`document.querySelectorAll('.react-flow__node').length - 24`);
  check(badNodes === 0, `节点数与计划一致 = 24（偏差 ${badNodes}）`);
}

async function verifyPlanViews(cdp) {
  console.log('\n[任务计划视图：甘特 / 时间线 / 事件流]');
  const page = await openPage(cdp, BASE);
  await openStage(page, '编排与执行');

  const ganttClicked = await openPlanView(page, '甘特排期');
  const ganttRows = await page.evaluate(`document.querySelectorAll('.gantt-row').length`);
  check(ganttClicked && ganttRows === 24, `甘特排期任务数量 = 24（实际 ${ganttRows}）`);

  const timelineClicked = await openPlanView(page, '时间线');
  const timelineRows = await page.evaluate(`document.querySelectorAll('.timeline-row').length`);
  check(timelineClicked && timelineRows === 24, `时间线任务数量 = 24（实际 ${timelineRows}）`);
  const timelineText = await page.evaluate('document.body.innerText');
  check(timelineText.includes('关键路径'), '时间线展示关键路径');

  const activityClicked = await openPlanView(page, '事件流');
  const activityItems = await page.evaluate(`document.querySelectorAll('.activity-item').length`);
  check(activityClicked && activityItems > 0, `事件流渲染出事件条目（实际 ${activityItems}）`);

  const dagClicked = await openPlanView(page, '依赖 DAG');
  const dagNodes = await page.evaluate(`document.querySelectorAll('.react-flow__node').length`);
  check(dagClicked && dagNodes === 24, `切回依赖 DAG 后节点数 = 24（实际 ${dagNodes}）`);
}

async function verifyFailure(cdp) {
  console.log('\n[失败/阻断场景]');
  const page = await openPage(cdp, BASE);
  await openStage(page, '编排与执行');
  // 切换到失败场景的下拉项
  await page.evaluate(`
    (() => {
      const select = document.querySelector('select[aria-label="模拟运行"]');
      if (!select) return 'no-select';
      const option = Array.from(select.options).find((o) => o.textContent.includes('失败'));
      if (!option) return 'no-option';
      select.value = option.value;
      select.dispatchEvent(new Event('change', { bubbles: true }));
      return option.value;
    })()
  `);
  await sleep(1200);
  const text = await page.evaluate('document.body.innerText');
  check(text.includes('已阻塞'), '失败场景出现「已阻塞」节点');
  check(text.includes('TASK-RUN-FX-FAIL'), '切换到失败运行编号');
  check(/(失败\/阻塞|失败)/.test(text), '统计卡片显示失败数');

  const blocked = await page.evaluate(`
    Array.from(document.querySelectorAll('.react-flow__node'))
      .filter((node) => node.innerText.includes('已阻塞')).length
  `);
  check(blocked > 0, `存在阻塞节点（${blocked} 个）`);
}

async function verifyDetailPanel(cdp) {
  console.log('\n[任务详情面板]');
  const page = await openPage(cdp, BASE);
  await openStage(page, '编排与执行');
  const clicked = await page.evaluate(`
    (() => {
      const node = document.querySelector('.react-flow__node');
      if (!node) return null;
      node.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      return node.innerText.split('\\n')[0];
    })()
  `);
  await sleep(800);
  const text = await page.evaluate('document.body.innerText');
  check(Boolean(clicked), `点击了节点 ${clicked || ''}`);
  for (const section of [
    '人工介入',
    '前置任务',
    '输入内容',
    '产出文件',
    '验收条件',
    '要求测试',
    '日志',
    '提交记录',
    '缺陷 / 异议',
  ]) {
    check(text.includes(section), `详情面板含「${section}」`);
  }
  check(text.includes('真实接口') || text.includes('模拟数据'), '详情面板标注数据来源');
}

async function verifyWorkbench(cdp) {
  console.log('\n[02 项目主理人]');
  const page = await openPage(cdp, BASE);
  await openStage(page, '项目主理人');
  const text = await page.evaluate('document.body.innerText');

  check(text.includes('提交想法'), '想法提交卡片渲染');
  check(text.includes('用户想法'), '第一阶段输入入口渲染');
  check(text.includes('评审达成一致'), '评审达成一致入口渲染（替代六人确认）');
  check(!text.includes('六人确认'), '不再出现六人确认');
  check(text.includes('进入开发阶段'), '阶段桥接入口渲染');
  check(text.includes('离线演示') || text.includes('模型已连接'), '模型状态徽标渲染');
  check(text.includes('继续已有项目'), '讨论结果桥接入口渲染');
  check(text.includes('你的补充'), '主理人页含你的补充区');
  check(text.includes('暂无补充记录') || text.includes('待下一阶段边界应用'), '补充区显示真实空态或待消费状态');

  const ideaInput = await page.evaluate(`Boolean(document.querySelector('textarea[aria-label="用户想法"]'))`);
  check(ideaInput, '想法输入框可用');

  // 圆桌页占位
  await openStage(page, '需求讨论');
  const round = await page.evaluate('document.body.innerText');
  check(round.includes('讨论圆桌'), '圆桌交互渲染');
  check(round.includes('规格完成度') && (round.includes('待补全') || /功能 \/ 出错提示\s*\d+ 项/.test(round)), '规格完成度卡显示待补全或真实数量');
  const phaseSteps = await page.evaluate(`document.querySelectorAll('.phase-rail-step').length`);
  check(phaseSteps === 8, `八阶段进度条渲染（实际 ${phaseSteps}）`);
  const seats = await page.evaluate(`document.querySelectorAll('.seat').length`);
  check(seats === 4, `圆桌四席位渲染（实际 ${seats}）`);
  const chatBox = await page.evaluate(`Boolean(document.querySelector('textarea[aria-label="圆桌插话"]'))`);
  check(chatBox, '圆桌插话输入框可用');

  // 观测页（E-3 真实化：无真实运行时显示空态，不伪造行）
  await openStage(page, '观测与回溯');
  const obs = await page.evaluate('document.body.innerText');
  check(obs.includes('跨阶段时间轴'), '跨阶段时间轴渲染');
  check(obs.includes('模型调用工件'), '模型调用工件表渲染');
  check(obs.includes('事后回溯'), '事后回溯渲染');
  check(obs.includes('尚无记录') || obs.includes('模型调用'), '模型调用空态/真实数据不伪造');
}

async function verifySpecPage(cdp) {
  console.log('\n[05 规格与计划]');
  const page = await openPage(cdp, BASE);
  await openStage(page, '规格与计划');
  const text = await page.evaluate('document.body.innerText');

  check(text.includes('设计规格定稿'), '规格定稿卡渲染');
  check(text.includes('还没有规格定稿') || text.includes('规格编号'), '规格卡显示空态或已加载内容');
  check(!text.includes('自定义模型设置'), '规格与计划页只显示规格与计划入口');
  check(text.includes('设计规格查看'), '设计规格查看入口渲染');
  check(text.includes('导入已有规格生成计划'), '已有规格入口默认折叠');
  await page.evaluate(`document.querySelector('.spec-import').open = true`);
  check(await page.evaluate(`document.querySelector('.spec-import').innerText.includes('从设计规格启动')`), '展开后保留已有规格启动入口');

  const specInput = await page.evaluate(`Boolean(document.querySelector('input[aria-label="设计规格路径"]'))`);
  check(specInput, '设计规格路径输入框可用');
}

async function verifyRealError(cdp) {
  console.log('\n[真实接口未连接]');
  const page = await openPage(cdp, BASE);
  await page.evaluate(`
    (() => {
      const buttons = Array.from(document.querySelectorAll('.source-switch button'));
      const real = buttons.find((b) => b.textContent.includes('真实接口'));
      if (real) real.click();
      return Boolean(real);
    })()
  `);
  await sleep(600);
  const runInput = await page.evaluate(`Boolean(document.querySelector('input[aria-label="任务运行编号"]'))`);
  check(runInput, '真实接口模式显示运行编号输入框');
  await page.evaluate(`
    (() => {
      const input = document.querySelector('input[aria-label="任务运行编号"]');
      if (!input) return false;
      const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
      setter.call(input, 'TASK-RUN-NOT-EXIST');
      input.dispatchEvent(new Event('input', { bubbles: true }));
      const button = Array.from(document.querySelectorAll('button')).find((b) => b.textContent.includes('加载运行'));
      if (button) button.click();
      return true;
    })()
  `);
  await sleep(2500);
  const text = await page.evaluate('document.body.innerText');
  const nodeCount = await page.evaluate(`document.querySelectorAll('.react-flow__node').length`);
  check(nodeCount === 0, `真实接口失败时不渲染任何（模拟）节点（实际 ${nodeCount}）`);
  check(/无法读取真实任务运行|连接失败/.test(text), '显示真实接口错误提示');
}

async function dragPointer(page, from, to) {
  await page.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: from.x, y: from.y, button: 'left', clickCount: 1 });
  for (let step = 1; step <= 6; step += 1) {
    await page.send('Input.dispatchMouseEvent', {
      type: 'mouseMoved',
      x: from.x + ((to.x - from.x) * step) / 6,
      y: from.y + ((to.y - from.y) * step) / 6,
      button: 'left',
      buttons: 1,
    });
  }
  await page.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: to.x, y: to.y, button: 'left', clickCount: 1 });
}

async function verifyPlanEditing(cdp) {
  console.log('\n[C-1a 计划编辑]');
  const page = await openPage(cdp, BASE);
  await openStage(page, '编排与执行');
  // DAG 纵向很长，放大无头视口才能把节点与连接点暴露给鼠标事件。
  await page.send('Emulation.setDeviceMetricsOverride', { width: 3000, height: 3600, deviceScaleFactor: 1, mobile: false });
  await sleep(600);
  for (let attempt = 0; attempt < 40; attempt += 1) {
    if (await page.evaluate(`document.querySelectorAll('.react-flow__edge').length > 0`)) break;
    await sleep(150);
  }
  const first = await page.evaluate(`
    (() => {
      const node = document.querySelector('.react-flow__node');
      if (!node) return null;
      const rect = node.getBoundingClientRect();
      return { id: node.getAttribute('data-id'), x: rect.left + rect.width / 2, y: rect.top + rect.height / 2, transform: node.style.transform };
    })()
  `);
  check(Boolean(first && first.id), '取得首个任务节点');

  await dragPointer(page, first, { x: first.x + 90, y: first.y + 55 });
  await sleep(400);
  const afterDrag = await page.evaluate(`
    (() => {
      const node = document.querySelector('.react-flow__node[data-id="${first.id}"]');
      return node ? node.style.transform : null;
    })()
  `);
  check(Boolean(afterDrag) && afterDrag !== first.transform, `拖动改变节点位置（${first.transform} → ${afterDrag}）`);

  await page.evaluate(`
    (() => {
      const other = Array.from(document.querySelectorAll('.react-flow__node')).find((node) => node.getAttribute('data-id') !== '${first.id}');
      other?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    })()
  `);
  await sleep(500);
  const afterRerender = await page.evaluate(`
    (() => {
      const node = document.querySelector('.react-flow__node[data-id="${first.id}"]');
      return node ? node.style.transform : null;
    })()
  `);
  check(afterRerender === afterDrag, '切换选中后拖动位置保留');
  const saved = await page.evaluate(`Object.keys(localStorage).some((key) => key.startsWith('dag-layout:'))`);
  check(saved, '布局写入 localStorage');

  const pair = await page.evaluate(`
    (() => {
      const nodes = Array.from(document.querySelectorAll('.react-flow__node')).map((node) => node.getAttribute('data-id'));
      const adj = {};
      Array.from(document.querySelectorAll('.react-flow__edge')).forEach((edge) => {
        const match = (edge.getAttribute('data-id') || '').match(/reactflow__edge-([^-]+)-([^-]+)/);
        if (match) (adj[match[1]] ||= []).push(match[2]);
      });
      const reach = (start) => {
        const seen = new Set(); const stack = [start];
        while (stack.length) {
          const id = stack.pop();
          if (seen.has(id)) continue;
          seen.add(id);
          (adj[id] || []).forEach((next) => stack.push(next));
        }
        return seen;
      };
      for (const source of nodes) {
        for (const target of nodes) {
          if (source !== target && !reach(target).has(source) && !(adj[source] || []).includes(target)) return { source, target };
        }
      }
      return null;
    })()
  `);
  check(Boolean(pair), '找到可安全连线的任务对');
  if (pair) {
    const edgesBefore = await page.evaluate(`document.querySelectorAll('.react-flow__edge').length`);
    const handles = await page.evaluate(`
      (() => {
        const rect = (selector) => {
          const element = document.querySelector(selector);
          if (!element) return null;
          const box = element.getBoundingClientRect();
          return { x: box.left + box.width / 2, y: box.top + box.height / 2 };
        };
        return {
          from: rect('.react-flow__node[data-id="${pair.source}"] .react-flow__handle-right'),
          to: rect('.react-flow__node[data-id="${pair.target}"] .react-flow__handle-left'),
        };
      })()
    `);
    check(Boolean(handles.from && handles.to), `取得 ${pair.source} → ${pair.target} 的连接点`);
    if (handles.from && handles.to) {
      await dragPointer(page, handles.from, handles.to);
      await sleep(600);
      const edgesAfter = await page.evaluate(`document.querySelectorAll('.react-flow__edge').length`);
      check(edgesAfter === edgesBefore + 1, `连线后边数 +1（${edgesBefore} → ${edgesAfter}）`);
      const text = await page.evaluate('document.body.innerText');
      check(text.includes('有未保存的修改'), '出现未保存修改徽标');
    }
  }
}

try {
  await main();
} catch (error) {
  console.error(`ERROR ${error.message}`);
  process.exitCode = 1;
} finally {
  try {
    rmSync(profile, { recursive: true, force: true });
  } catch {
    /* ignore */
  }
}

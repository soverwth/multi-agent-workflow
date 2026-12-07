/** 用 Chromium 测量大图交互、文字对比度和键盘焦点。 */
import { mkdir, writeFile } from 'node:fs/promises';
import { dirname } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import { waitUntil, withBrowser } from './browserHarness.mjs';

const BASE = process.argv[2] ?? 'http://127.0.0.1:7100';
const REPORT_PATH = fileURLToPath(new URL('../../work/ui-perf.json', import.meta.url));
const STAGES = ['项目总览', '项目主理人', '需求讨论', '需求与方案', '规格与计划', '编排与执行', 'Agent 执行', '成果交付', '观测与回溯', '历史项目'];
const FRAME_PAIR = 'new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done())))';
const CONTRAST_TARGETS = '.badge, .btn, .stat-value, td, th, .task-node-status';
const LIMITS = { nodes: 100, initialMs: 2000, fps: 30, contrast: 4.5, focus: 5 };

const evaluate = (page, fn, ...args) => page.evaluate(`(${fn})(${args.map((arg) => JSON.stringify(arg)).join(',')})`);
const round = (value, digits = 2) => Number(value.toFixed(digits));

async function measureInitialDraw(page) {
  await waitUntil(() => page.evaluate(
    'document.querySelector(\'select[aria-label="模拟运行"] option[value="large"]\') && document.querySelectorAll(".react-flow__node").length > 0',
  ), '工作台与大图选项');
  return evaluate(page, (minNodes, timeout) => new Promise((resolve, reject) => {
    const select = document.querySelector('select[aria-label="模拟运行"]');
    const start = performance.now();
    select.value = 'large';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    function probe() {
      const nodes = document.querySelectorAll('.react-flow__node').length;
      if (nodes >= minNodes) {
        requestAnimationFrame(() => requestAnimationFrame(() => resolve({
          nodes, edges: document.querySelectorAll('.react-flow__edge').length, initialMs: performance.now() - start,
        })));
      } else if (performance.now() - start > timeout) {
        reject(new Error(`只渲染到 ${nodes} 个节点`));
      } else {
        requestAnimationFrame(probe);
      }
    }
    requestAnimationFrame(probe);
  }), LIMITS.nodes, 9000);
}

async function measureDrag(page) {
  const start = await waitUntil(() => evaluate(page, () => {
    const pane = document.querySelector('.react-flow').getBoundingClientRect();
    for (const node of document.querySelectorAll('.react-flow__node')) {
      const box = node.getBoundingClientRect();
      const x = box.left + box.width / 2;
      const y = box.top + box.height / 2;
      if (x < pane.left + 10 || x + 55 > pane.right || y < pane.top + 10 || y + 35 > pane.bottom) continue;
      if (document.elementFromPoint(x, y)?.closest('.react-flow__node') === node) {
        return { id: node.dataset.id, x, y, transform: node.style.transform };
      }
    }
    return null;
  }), '可以拖动的图节点');
  await evaluate(page, () => {
    const sample = { start: performance.now(), frameCount: 0, active: true };
    window.dragSample = sample;
    function frame() {
      if (!sample.active) return;
      sample.frameCount += 1;
      requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
  });
  await page.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: start.x, y: start.y, button: 'left', clickCount: 1 });
  for (let i = 1; i <= 60; i += 1) {
    await sleep(16);
    await page.send('Input.dispatchMouseEvent', {
      type: 'mouseMoved', x: start.x + 55 * i / 60, y: start.y + 35 * i / 60, button: 'left', buttons: 1,
    });
  }
  await page.send('Input.dispatchMouseEvent', {
    type: 'mouseReleased', x: start.x + 55, y: start.y + 35, button: 'left', clickCount: 1,
  });
  return evaluate(page, (id, previous) => {
    const sample = window.dragSample;
    sample.active = false;
    const durationMs = performance.now() - sample.start;
    const node = document.querySelector(`.react-flow__node[data-id="${CSS.escape(id)}"]`);
    return { durationMs, frames: sample.frameCount, fps: 1000 * sample.frameCount / durationMs, moved: node.style.transform !== previous };
  }, start.id, start.transform);
}

function measureContrast(selector) {
  const ctx = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
  ctx.globalCompositeOperation = 'copy';
  const colors = new Map();
  function parse(value) {
    if (!colors.has(value)) {
      ctx.fillStyle = value;
      ctx.fillRect(0, 0, 1, 1);
      const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
      colors.set(value, [r, g, b, a / 255]);
    }
    return colors.get(value);
  }
  function over(front, back) {
    return back.slice(0, 3).map((component, index) => front[3] * front[index] + (1 - front[3]) * component);
  }
  function backgroundOf(element) {
    const layers = [];
    for (let node = element; node; node = node.parentElement) {
      const color = parse(getComputedStyle(node).backgroundColor);
      if (color[3]) layers.push(color);
      if (color[3] === 1) break;
    }
    return layers.reduceRight((back, front) => over(front, back), [255, 255, 255]);
  }
  function luminance(color) {
    const linear = color.slice(0, 3).map((rgb) => {
      const value = rgb / 255;
      return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
  }
  return Array.from(document.querySelectorAll(selector)).flatMap((element) => {
    const bounds = element.getBoundingClientRect();
    const css = getComputedStyle(element);
    const label = element.textContent.trim().slice(0, 50);
    if (bounds.width <= 0 || bounds.height <= 0 || css.visibility !== 'visible'
      || element.matches(':disabled, [aria-disabled="true"]') || !label) return [];
    const background = backgroundOf(element);
    const foreground = luminance(over(parse(css.color), background));
    const backLuminance = luminance(background);
    const ratio = (Math.max(foreground, backLuminance) + 0.05) / (Math.min(foreground, backLuminance) + 0.05);
    return [{ label, tag: element.tagName, className: element.className, ratio }];
  });
}

async function openStage(page, stage) {
  await evaluate(page, (label) => {
    [...document.querySelectorAll('.stage-item')].find((item) => item.textContent.includes(label)).click();
  }, stage);
  await page.evaluate(FRAME_PAIR);
}

async function verifyContrast(page) {
  const results = [];
  for (const stage of STAGES) {
    await openStage(page, stage);
    const colors = await evaluate(page, measureContrast, CONTRAST_TARGETS);
    results.push(...colors.map((color) => ({ ...color, stage })));
  }
  if (!results.length) throw new Error('未找到可检查的文字样式');
  const failing = results.filter(({ ratio }) => ratio < LIMITS.contrast);
  return {
    checked: results.length,
    minimum: Math.min(...results.map(({ ratio }) => ratio)),
    failing: failing.map((result) => ({ ...result, ratio: round(result.ratio) })),
  };
}

async function verifyFocus(page) {
  await openStage(page, '编排与执行');
  await page.evaluate('document.querySelector(".exports button").focus()');
  const focus = [];
  const seen = new Set();
  await page.send('Accessibility.enable');
  for (let i = 0; i < 16; i += 1) {
    const key = { key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9, nativeVirtualKeyCode: 9 };
    await page.send('Input.dispatchKeyEvent', { ...key, type: 'keyDown' });
    await page.send('Input.dispatchKeyEvent', { ...key, type: 'keyUp' });
    await page.evaluate(FRAME_PAIR);
    const indicator = await evaluate(page, () => {
      const element = document.activeElement;
      if (!element || element === document.body) return null;
      const edge = element.matches('.react-flow__edge');
      if (edge) {
        const path = element.querySelector('.react-flow__edge-path');
        const matrix = path?.getScreenCTM();
        const viewport = element.closest('.react-flow')?.getBoundingClientRect();
        if (!path || !matrix || !viewport) return { visible: false, edge, tag: element.tagName };
        const midpoint = path.getPointAtLength(path.getTotalLength() / 2).matrixTransform(matrix);
        const style = getComputedStyle(path);
        const visible = element.matches(':focus-visible') && parseFloat(style.strokeWidth) >= 2
          && style.stroke !== 'none'
          && midpoint.x >= Math.max(0, viewport.left) && midpoint.x <= Math.min(innerWidth, viewport.right)
          && midpoint.y >= Math.max(0, viewport.top) && midpoint.y <= Math.min(innerHeight, viewport.bottom);
        return { visible, edge, tag: element.tagName };
      }
      const style = getComputedStyle(element);
      const bounds = element.getBoundingClientRect();
      const visible = element.matches(':focus-visible') && (
        (style.outlineStyle !== 'none' && parseFloat(style.outlineWidth) > 0) || style.boxShadow !== 'none'
      ) && bounds.width > 0 && bounds.height > 0 && bounds.right > 0 && bounds.bottom > 0
        && bounds.left < innerWidth && bounds.top < innerHeight;
      return { visible, edge, tag: element.tagName };
    });
    if (!indicator) continue;
    const { objectId } = await page.evaluate('document.activeElement', false, 'ui-perf-focus');
    const { nodes } = await page.send('Accessibility.getPartialAXTree', { objectId, fetchRelatives: false });
    await page.send('Runtime.releaseObjectGroup', { objectGroup: 'ui-perf-focus' });
    const id = nodes[0]?.backendDOMNodeId;
    if (id !== undefined && seen.has(id)) break;
    if (id !== undefined) seen.add(id);
    focus.push({ ...indicator, name: nodes[0]?.name?.value?.trim() || '' });
  }
  return {
    checked: focus.length,
    visible: focus.filter((item) => item.visible).length,
    edgesChecked: focus.filter((item) => item.edge).length,
    edgesVisible: focus.filter((item) => item.edge && item.visible).length,
    unnamed: focus.filter((item) => !item.name).length,
    elements: focus,
  };
}

const report = { q04: { thresholds: { minNodes: LIMITS.nodes, maxInitialMs: LIMITS.initialMs, minFps: LIMITS.fps } },
  q08: { thresholds: { minContrast: LIMITS.contrast, minFocusable: LIMITS.focus } }, status: 'FAIL',
  measuredAt: new Date().toISOString(), baseUrl: BASE };

try {
  await withBrowser(async (cdp) => {
    const page = await cdp.openPage(BASE);
    const { product } = await cdp.send('Browser.getVersion');
    report.browser = product;
    await waitUntil(() => page.evaluate('document.querySelector(".stage-item") !== null'), '工作台导航');
    await openStage(page, '编排与执行');
    const draw = await measureInitialDraw(page);
    const drag = await measureDrag(page);
    Object.assign(report.q04, {
      nodes: draw.nodes, edges: draw.edges, initialMs: round(draw.initialMs), dragFps: round(drag.fps), dragFrames: drag.frames,
      dragDurationMs: round(drag.durationMs), nodeMoved: drag.moved,
      passed: draw.initialMs < LIMITS.initialMs && drag.moved && drag.fps >= LIMITS.fps,
    });
    const contrast = await verifyContrast(page);
    const focus = await verifyFocus(page);
    Object.assign(report.q08, {
      contrast: { ...contrast, minimum: round(contrast.minimum) }, keyboard: focus,
      passed: contrast.minimum >= LIMITS.contrast && focus.visible >= LIMITS.focus && focus.unnamed === 0
        && focus.edgesChecked > 0 && focus.edgesChecked === focus.edgesVisible,
    });
  });
  if (report.q04.passed && report.q08.passed) report.status = 'PASS';
} catch (error) {
  report.error = error.message;
}

await mkdir(dirname(REPORT_PATH), { recursive: true });
await writeFile(REPORT_PATH, JSON.stringify(report, null, 2) + '\n', 'utf8');
console.log(`UI PERF: ${report.status}（${REPORT_PATH}）`);
if (report.error) console.error(report.error);
console.log(JSON.stringify({ ...report.q04, contrast: report.q08.contrast, focus: report.q08.keyboard?.visible }));
if (report.status !== 'PASS') process.exitCode = 1;

// Read-only smoke test against a freshly started archive workbench.
import assert from 'node:assert/strict';
import { withBrowser, waitUntil } from './browserHarness.mjs';

const base = process.argv[2] ?? 'http://127.0.0.1:7100/';
const original = 'TASK-RUN-1B702DDF';
const final = 'TASK-RUN-0AAFEA66FB0D';

await withBrowser(async (browser) => {
  const page = await browser.openPage(base);
  const run = (fn, ...args) => page.evaluate('(' + fn + ')(...' + JSON.stringify(args) + ')');
  const click = (selector, name, id = '') => waitUntil(() => run((selector, name, id) => {
    const item = [...document.querySelectorAll(selector)].find(el =>
      !el.disabled && el.innerText.includes(name) && (!id || el.closest('tr')?.innerText.includes(id)));
    if (!item) return false;
    item.click();
    return true;
  }, selector, name, id), name + id);
  const nav = name => click('.stage-item', name);
  const content = (selector, label) => waitUntil(() => run((selector, label) =>
    [...document.querySelectorAll(selector)].some(el => el.innerText.includes(label)), selector, label), label);

  await nav('历史项目');
  await content('tr', 'LabFlow V1 · 人工复核版');
  await content('tr', 'LabFlow V1 · 自动返工验收版');
  await content('tr', 'LabFlow V1 · 自动返工前版本');
  await content('tr', 'LabFlow V1 · 原始执行与 T23 修复');
  await content('tr', 'RUN-6C293CAD0E');
  await click('.history-actions button', '查看过程与对话', 'RUN-6C293CAD0E');
  await content('.app-content', 'RUN-6C293CAD0E');
  await nav('历史项目');
  await click('.history-actions button', '查看需求与方案', 'RUN-6C293CAD0E');
  await content('.app-content', 'REQ-V1-007');
  await nav('历史项目');
  await click('.history-actions button', '查看执行结果', original);
  await content('.meta-line', original);
  await content('body', '23/23');
  await nav('观测与回溯');
  await content('tr', 'T23');
  assert.equal(await run(() => [...document.querySelectorAll('tr')].filter(el =>
    el.innerText.includes('T23') && el.innerText.includes('失败')).length), 2);
  await nav('历史项目');
  await click('.history-actions button', '查看交付成果', final);
  await content('.dr-panel', final);
  await content('.dr-panel .dr-reviewed', '复测通过');
  await content('.dr-stats', '7 / 7');
  await content('a[download]', '下载源码包');
  assert.ok(await run(id => [...document.querySelectorAll('a[download]')].some(el =>
    el.href.endsWith('/api/delivery/' + id + '/package')), final));
  await click('.dr-panel button', '验收报告');
  await content('.dr-panel', '下载项目档案');
  await nav('历史项目');
  const latest = 'TASK-RUN-171C46B0D62A';
  await click('.history-actions button', '查看交付成果', latest);
  await content('.dr-panel', latest);
  await content('.dr-panel .dr-reviewed', '复测通过');
  await content('.dr-stats', '7 / 7');
  await content('.dr-auto', '11 / 11');
  await click('.dr-panel button', '问题与返工');
  await content('.dr-card', '已复验');
  await content('.dr-card', 'LF04-owner');
  assert.ok(await run(id => [...document.querySelectorAll('a[download]')].some(el =>
    el.href.endsWith('/api/delivery/' + id + '/package')), latest));
  console.log('LabFlow history, execution, timeout trace and both deliveries OK');
});

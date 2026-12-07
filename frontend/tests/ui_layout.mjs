/**
 * 结构化布局检查（替代肉眼看截图）：
 * 读取关键元素的实际渲染盒模型，断言侧栏在左、顶栏在上、内容区无横向溢出、卡片不超出视口。
 */
import { setTimeout as sleep } from 'node:timers/promises';
import { waitUntil, withBrowser } from './browserHarness.mjs';

const BASE = process.argv[2] ?? 'http://127.0.0.1:7100';

const PROBE = `(() => {
  const box = (sel) => { const el = document.querySelector(sel); if (!el) return null; const r = el.getBoundingClientRect(); return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height), sw: el.scrollWidth, cw: el.clientWidth }; };
  return {
    viewport: { w: window.innerWidth, h: window.innerHeight },
    header: box('.app-header'), sidebar: box('.sidebar'), main: box('.app-main'), content: box('.app-content'),
    page: box('.page') || box('.stage-panel'),
    docOverflowX: document.documentElement.scrollWidth > window.innerWidth,
    firstCard: box('.card') || box('.stat-card'),
    pageScrollX: (() => { const p = document.querySelector('.page') || document.querySelector('.stage-panel'); return p ? p.scrollWidth > p.clientWidth : null; })(),
    cardsOverflow: Array.from(document.querySelectorAll('.card, .stat-card, .requirement-section')).filter(el => { const r = el.getBoundingClientRect(); return r.right > window.innerWidth + 1 || r.left < -1; }).length,
    inlineColors: [...document.querySelectorAll('[style*="#"]')].map(el => el.getAttribute('style')),
  };
})()`;

async function main() {
  let failures = 0;
  const check = (ok, msg) => { console.log(`  ${ok ? 'PASS' : 'FAIL'} ${msg}`); if (!ok) failures += 1; };
  await withBrowser(async (cdp) => {
    const page = await cdp.openPage(BASE);
    await waitUntil(() => page.evaluate('document.querySelector(".stage-item") !== null'), '工作台导航');

    for (const label of ['编排与执行', '项目主理人', '需求讨论', '规格与计划', '观测与回溯', '项目总览', '需求与方案', 'Agent 执行', '成果交付', '历史项目']) {
      await page.evaluate(`[...document.querySelectorAll('.stage-item')].find(x => x.textContent.includes(${JSON.stringify(label)})).click()`);
      await sleep(150);
      const p = await page.evaluate(PROBE);
      console.log(`\n[${label}]`);
      if (label === '编排与执行') {
        check(p.header && p.header.y === 0 && p.header.h >= 50 && p.header.h <= 70, `顶栏贴顶、高度 ${p.header?.h}px（期望 50–70）`);
        check(p.sidebar && p.sidebar.x === 0 && p.sidebar.w >= 200 && p.sidebar.w <= 240, `侧栏贴左、宽度 ${p.sidebar?.w}px（期望 200–240）`);
        check(p.sidebar && p.sidebar.y === p.header.h, `侧栏从顶栏下方开始（y=${p.sidebar?.y}）`);
        check(p.main && p.main.x === p.sidebar.w, `内容区紧跟侧栏（x=${p.main?.x}）`);
      }
      check(p.header && p.sidebar && p.main, '壳层三要素（顶栏/侧栏/内容区）均渲染');
      check(!p.docOverflowX, '文档无横向溢出');
      check(p.pageScrollX !== true, '页面容器无横向滚动');
      check(p.cardsOverflow === 0, `无卡片超出视口（${p.cardsOverflow} 个）`);
      check(p.page && p.page.h > 300, `内容区高度 ${p.page?.h}px`);
      check(p.inlineColors.length === 0, `内联十六进制色值（${p.inlineColors.length} 个）`);
      if (p.inlineColors.length) console.error(p.inlineColors.slice(0, 3));
    }
    // 窄屏（平板）断点
    await page.resize(820, 1000);
    await sleep(150);
    const n = await page.evaluate(PROBE);
    console.log('\n[窄屏 820px]');
    check(n.sidebar && n.sidebar.y === n.header.h && n.sidebar.h < 200, `侧栏折叠为横向条（h=${n.sidebar?.h}px）`);
    check(!n.docOverflowX, '窄屏无横向溢出');
  });
  console.log(failures === 0 ? '\nLAYOUT: PASS' : `\nLAYOUT: ${failures} FAILURE(S)`);
  if (failures) process.exitCode = 1;
}
main().catch((e) => { console.error('ERROR', e.message); process.exitCode = 1; });

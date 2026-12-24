// Only run against the platform's reconstructed, byte-matched task manager template.
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { createServer } from 'node:net';
import { withBrowser, waitUntil } from './browserHarness.mjs';

let server;
let launched = false;
const tests = new Set(process.argv.length > 3 ? process.argv.slice(3) : ['invalid','create','refresh','filter','restart']);
async function stop() {
  if (server && server.exitCode === null && !server.signalCode) {
    const ended = once(server, 'exit');
    server.kill();
    await ended;
  }
}
async function start(url, port) {
  server = spawn(process.argv[2], ['-I', '-S', 'backend/app.py', '--port', String(port)],
    { stdio: 'ignore', windowsHide: true });
  await waitUntil(async () => {
    try { return server.exitCode === null && (await fetch(url, {signal:AbortSignal.timeout(700)})).ok; }
    catch { return false; }
  }, '启动受控样例', 4000);
}

try {
  const socket = createServer();
  socket.listen(0, '127.0.0.1');
  await once(socket, 'listening');
  const port = socket.address().port;
  await new Promise(resolve => socket.close(resolve));
  const url = 'http://127.0.0.1:' + port + '/';
  const api = url + 'api/tasks';
  await start(url, port);
  await withBrowser(async cdp => {
    const {evaluate:ev, send} = await cdp.openPage(url);
    const check = (expr, label) => waitUntil(() => ev(expr), label, 3500);
    const row = "document.querySelector('#task-list li[data-id]')";
    const saved = row + "?.querySelector('.row-status')?.value==='done' && " + row + "?.querySelector('.title')?.textContent==='验收任务'";
    const empty = "document.querySelector('#task-list')?.textContent.includes('没有符合条件')";
    const setFilter = (id, value) => ev("(()=>{const e=document.getElementById('" + id + "');e.value='" + value + "';e.dispatchEvent(new Event('change'))})()");
    const reload = async () => {
      const stamp = await ev('performance.timeOrigin');
      await send('Page.reload');
      await check('performance.timeOrigin !== ' + stamp + " && document.readyState==='complete'", '重新加载');
    };
    launched = true;
    await check(empty + " && document.querySelector('#task-form button')?.innerText==='新增任务'", '加载任务列表');
    if (tests.has('invalid')) for (const body of [{title:'   '}, {title:'非法',priority:'invalid'}]) {
      const res = await fetch(api, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
      if (res.status !== 400 || (await (await fetch(api)).json()).items.length) throw Error('无效输入');
    }
    if (!['create','refresh','filter','restart'].some(key=>tests.has(key))) return;
    await ev("document.querySelector('#task-title').value='验收任务';document.querySelector('#task-priority').value='high';document.querySelector('#task-form button').click()");
    await check(row + "?.querySelector('.title')?.textContent==='验收任务'", '新增');
    if (tests.has('refresh')) {
      await reload();
      await check(row + "?.querySelector('.title')?.textContent==='验收任务'", '刷新后仍有任务');
    }
    if (!tests.has('filter') && !tests.has('restart')) return;
    if (tests.has('filter')) {
      await setFilter('filter-priority', 'low');
      await check(empty, '低优先级');
      await setFilter('filter-priority', 'high');
      await check(row + "?.querySelector('.row-status')?.value==='todo'", '高优先级');
    }
    await ev("const state=document.querySelector('.row-status');state.value='done';state.dispatchEvent(new Event('change'))");
    await check("fetch('/api/tasks').then(r=>r.json()).then(d=>d.items[0]?.status==='done')", '保存状态');
    if (tests.has('filter')) {
      await setFilter('filter-status','todo');
      await check(empty, '待办');
      await setFilter('filter-status','done');
      await check(saved, '完成');
    }
    if (!tests.has('restart')) return;
    await stop();
    await start(url, port);
    await reload();
    await check(saved, '重启持久化');
    await ev(row + ".querySelector('button').click()");
    await check(empty, '删除');
    await reload();
    await check(empty, '刷新后仍为空');
  });
  console.log('PASS');
} catch (error) {
  console.error(error.message);
  process.exitCode = launched ? 2 : 1;
} finally {
  await stop();
}

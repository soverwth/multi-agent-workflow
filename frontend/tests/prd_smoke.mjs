/** PRD 真实浏览器验收：node tests/prd_smoke.mjs http://127.0.0.1:7120 RUN-71011FF33D */
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

const BASE = process.argv[2] || 'http://127.0.0.1:7120';
const RUN_ID = process.argv[3] || 'RUN-71011FF33D';
const OUTPUT = resolve('../work/prd-ui-preview');
mkdirSync(OUTPUT, { recursive: true });
const DOWNLOAD = join(OUTPUT, 'downloads');
mkdirSync(DOWNLOAD, { recursive: true });
const CHROME = [
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
  'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
  'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
].find((candidate) => existsSync(candidate));
if (!CHROME) throw new Error('未找到 Chrome 或 Edge');
const profile = mkdtempSync(join(tmpdir(), 'prd-smoke-'));
const sleep = (ms) => new Promise((resolveSleep) => setTimeout(resolveSleep, ms));
let failures = 0;
function check(condition, message) {
  console.log(`${condition ? 'PASS' : 'FAIL'} ${message}`);
  if (!condition) failures += 1;
}

class Cdp {
  constructor(socket) {
    this.socket = socket;
    this.id = 0;
    this.pending = new Map();
    this.errors = [];
    this.badResponses = [];
    this.requests = 0;
    socket.addEventListener('message', (event) => {
      const message = JSON.parse(event.data);
      if (message.id) {
        const pending = this.pending.get(message.id);
        if (!pending) return;
        this.pending.delete(message.id);
        if (message.error) pending.reject(new Error(message.error.message));
        else pending.resolve(message.result);
        return;
      }
      if (message.method === 'Runtime.exceptionThrown') this.errors.push(message.params.exceptionDetails.text);
      if (message.method === 'Runtime.consoleAPICalled' && message.params.type === 'error') this.errors.push('console.error');
      if (message.method === 'Network.requestWillBeSent') this.requests += 1;
      if (message.method === 'Network.responseReceived' && message.params.response.status >= 400) {
        this.badResponses.push(`${message.params.response.status} ${message.params.response.url}`);
      }
    });
  }
  send(method, params = {}, sessionId) {
    const id = ++this.id;
    return new Promise((resolveSend, reject) => {
      this.pending.set(id, { resolve: resolveSend, reject });
      this.socket.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
    });
  }
  async evaluate(expression, sessionId) {
    const result = await this.send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }, sessionId);
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.text || '页面脚本异常');
    return result.result.value;
  }
}

async function connect() {
  for (let attempt = 0; attempt < 60; attempt += 1) {
    try {
      const version = await (await fetch('http://127.0.0.1:9334/json/version')).json();
      const socket = new WebSocket(version.webSocketDebuggerUrl);
      await new Promise((resolveSocket, reject) => {
        socket.addEventListener('open', resolveSocket, { once: true });
        socket.addEventListener('error', reject, { once: true });
      });
      return new Cdp(socket);
    } catch { await sleep(250); }
  }
  throw new Error('CDP 连接超时');
}

async function main() {
  const initial = await fetch(`${BASE}/api/runs/${encodeURIComponent(RUN_ID)}/prd`);
  if (!initial.ok) throw new Error(`读取初始需求文档失败 ${initial.status}`);
  const { prd } = await initial.json();
  const nextVersion = prd.revision + 1;
  const filename = `${RUN_ID}_PRD_r${nextVersion}.md`;
  const child = spawn(CHROME, [
    '--headless=new', '--disable-gpu', '--no-sandbox', '--no-first-run',
    '--remote-debugging-port=9334', `--user-data-dir=${join(profile, 'ud')}`, 'about:blank',
  ], { stdio: 'ignore' });
  let cdp;
  try {
    cdp = await connect();
    const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
    const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
    await cdp.send('Page.enable', {}, sessionId);
    await cdp.send('Runtime.enable', {}, sessionId);
    await cdp.send('Network.enable', {}, sessionId);
    await cdp.send('Browser.setDownloadBehavior', { behavior: 'allow', downloadPath: DOWNLOAD, eventsEnabled: true });
    await cdp.send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false }, sessionId);
    await cdp.send('Page.navigate', { url: BASE }, sessionId);
    await sleep(2000);
    const evaluate = (expression) => cdp.evaluate(expression, sessionId);
    const clickText = (selector, text) => evaluate(`(() => {
      const item = Array.from(document.querySelectorAll(${JSON.stringify(selector)})).find((node) => node.textContent.includes(${JSON.stringify(text)}));
      if (!item) return false; item.click(); return true;
    })()`);

    check(await clickText('.source-switch button', '真实接口'), '切换到真实接口');
    check(await clickText('.stage-item', '需求与方案'), '打开需求与方案页面');
    await sleep(500);
    await evaluate(`(() => {
      const select = document.querySelector('#discussion-select');
      const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set;
      setter.call(select, ${JSON.stringify(RUN_ID)});
      select.dispatchEvent(new Event('change', { bubbles: true }));
    })()`);
    await sleep(2500);
    const documentText = await evaluate(`document.querySelector('.prd-document')?.innerText || ''`);
    check(documentText.includes('校园二手教材交换平台'), '展示真实项目标题');
    check(documentText.includes('产品目标') && documentText.includes('验收条件'), '方案与验收条件采用结构化阅读视图');
    check(!documentText.includes("{'title':"), '不再向普通读者展示 Python 字典原文');
    check(await evaluate(`document.querySelectorAll('.prd-requirement').length`) >= 5, '需求条目完整渲染');
    check(await evaluate(`document.documentElement.scrollWidth <= innerWidth`), '桌面页面无横向溢出');
    check(await evaluate("document.querySelector('.prd-editions [aria-pressed=true]')?.textContent==='标准版'"), '标准版默认选中');
    check(documentText.includes('前置条件') && documentText.includes('主流程') && documentText.includes('异常与边界场景'), '标准版显示流程和异常');
    check(await clickText('.prd-document-actions button','下载标准版'), '下载标准版');
    await sleep(800);
    const standard = readFileSync(join(DOWNLOAD, RUN_ID+'_PRD_r'+prd.revision+'_standard.md'), 'utf8');
    check(await clickText('.prd-editions button','精简版'), '切换至精简版');
    await sleep(200);
    check(await clickText('.prd-document-actions button','下载精简版'), '下载精简版');
    await sleep(800);
    const brief = readFileSync(join(DOWNLOAD, RUN_ID+'_PRD_r'+prd.revision+'_brief.md'), 'utf8');
    const review = await (await fetch(BASE+'/api/runs/'+RUN_ID+'/specification-review')).json();
    check(standard === review.standard.markdown && standard.length > brief.length, '标准版下载与展示内容一致');
    check(brief === review.brief.markdown && !brief.includes('讨论决定与角色确认'), '精简版与页面数据一致');
    check(await clickText('.prd-editions button','详版'), '保留完整文档');
    await sleep(200);
    check(await clickText('.prd-editions button','标准版'), '返回标准文档');
    await sleep(200);
    const desktop = await cdp.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false }, sessionId);
    await import('node:fs').then(({ writeFileSync }) => writeFileSync(join(OUTPUT, 'desktop.png'), Buffer.from(desktop.data, 'base64')));

    await evaluate(`(() => {
      const input = document.querySelector('#requirement-search');
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
      setter.call(input, '绝不存在的需求关键词');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    })()`);
    await sleep(250);
    check(await evaluate(`document.body.innerText.includes('没有符合当前条件的需求')`), '需求搜索显示明确空状态');
    check(await clickText('.prd-requirements-section button', '清除筛选'), '清除筛选可操作');
    await sleep(250);
    check(await evaluate(`document.querySelectorAll('.prd-requirement').length`) >= 5, '清除筛选后恢复需求列表');
    await evaluate(`document.querySelector('.prd-requirement summary').click()`);
    await sleep(150);
    check(await evaluate(`!document.querySelector('.prd-requirement').open`), '需求条目可收起');

    check(await clickText('.prd-tabs button', '讨论过程'), '切换到讨论过程');
    await sleep(150);
    check(await evaluate(`document.body.innerText.includes('四个角色的独立观点')`), '讨论证据页可见');
    check(await clickText('.prd-tabs button', '设计规格'), '切换到设计规格');
    await sleep(150);
    check(await evaluate(`document.querySelector('[aria-label="设计规格"]')?.innerText.includes('评审发现与待确认项')`), '设计规格与评审证据可见');
    check(await clickText('.prd-tabs button', '需求文档'), '返回需求文档');
    await sleep(150);

    check(await clickText('.prd-document-actions button', '编辑文档'), '进入编辑模式');
    await evaluate(`(() => {
      const input = document.querySelector('#prd-problem');
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
      setter.call(input, input.value.replaceAll(' 浏览器验收修订。', '').replaceAll('申请记录仅双方可见。', '').replaceAll(' 交换双方应能通过校内账号确认进度。', '') + ' 交换双方应能通过校内账号确认进度。申请记录仅双方可见。');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    })()`);
    await sleep(150);
    check(await clickText('.prd-editor-toolbar button', '保存为新版本'), '保存用户修订');
    await sleep(2500);
    check(await evaluate(`document.body.innerText.includes('修改已保存为 r${nextVersion}')`), `页面确认已生成 r${nextVersion}`);
    check(await evaluate(`document.body.innerText.includes('申请记录仅双方可见。')`), '修订内容重新渲染');
    check(await evaluate(`document.querySelectorAll('.prd-versions > ol > li').length`) === prd.versions.length + 1, '版本记录保留旧快照并追加新版本');

    await evaluate(`window.scrollTo(0, 0); document.querySelector('.stage-panel')?.scrollTo(0, 0)`);
    check(await clickText('.prd-versions button', '下载 r'+prd.revision+' 讨论归档'), '下载编辑前的讨论归档');
    await sleep(800);
    const archive = JSON.parse(readFileSync(join(DOWNLOAD,RUN_ID+'_r'+prd.revision+'_discussion.json'), 'utf8'));
    check(archive.brief===brief && archive.r1_sha256===prd.sha256, '归档保留原版正文与哈希');
    check(archive.standard===standard, '归档保留标准版');
    check(await clickText('.prd-editions button','详版'), '下载前切换至完整文档');
    await sleep(200);
    check(await clickText('.prd-document-actions button', '下载文档'), '点击下载独立需求文档');
    await sleep(1500);
    const downloaded = readdirSync(DOWNLOAD).includes(filename);
    check(downloaded, `浏览器实际下载 r${nextVersion} Markdown 文件`);
    if (downloaded) {
      const markdown = readFileSync(join(DOWNLOAD, filename), 'utf8');
      check(markdown.includes('申请记录仅双方可见。'), '下载文件包含刚才保存的修改');
      check(!markdown.includes('控制伪代码') && !markdown.includes('控制事件回放'), '下载文件不包含流程伪代码或事件日志');
    }

    check(await clickText('.prd-editions button','标准版'), '手机端检查标准版');
    await cdp.send('Emulation.setDeviceMetricsOverride', { width: 375, height: 812, deviceScaleFactor: 1, mobile: true }, sessionId);
    await sleep(500);
    await evaluate(`document.querySelector('.stage-panel')?.scrollTo(0, 0)`);
    check(await evaluate(`document.documentElement.scrollWidth <= innerWidth`), '375 px 页面无横向溢出');
    check(await evaluate(`document.querySelector('.stage-panel').scrollWidth <= document.querySelector('.stage-panel').clientWidth + 1`), 'PRD 内容区无横向溢出');
    const smallControls = await evaluate(`Array.from(document.querySelectorAll('.requirements-workspace button')).filter((node) => {
      const rect = node.getBoundingClientRect(); const style = getComputedStyle(node);
      return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && rect.height < 40;
    }).map((node) => ({ text: node.textContent.trim(), height: node.getBoundingClientRect().height }))`);
    check(smallControls.length === 0, `手机端主要按钮触控高度达标${smallControls.length ? `：${JSON.stringify(smallControls)}` : ''}`);
    const mobile = await cdp.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false }, sessionId);
    await import('node:fs').then(({ writeFileSync }) => writeFileSync(join(OUTPUT, 'mobile.png'), Buffer.from(mobile.data, 'base64')));

    check(cdp.errors.length === 0, `浏览器无脚本或 console 错误${cdp.errors.length ? `：${cdp.errors.join('；')}` : ''}`);
    check(cdp.badResponses.length === 0, `浏览器无 HTTP 4xx/5xx${cdp.badResponses.length ? `：${cdp.badResponses.join('；')}` : ''}`);
    await cdp.send('Page.navigate', { url: BASE+'/?prd='+RUN_ID }, sessionId);
    await sleep(1800);
    check(await evaluate("document.querySelector('.prd-document')?.innerText.includes('校园二手教材交换平台')"), '标准需求直达链接打开正确项目');
    await cdp.send('Page.navigate', { url: BASE+'/?repairs' }, sessionId);
    await sleep(1500);
    check(await evaluate("document.querySelector('dialog[open]')?.innerText.includes('项目修复记录')"), '修复记录直达链接');
    console.log(`Network requests: ${cdp.requests}`);
    cdp.socket.close();
  } finally {
    if (cdp) cdp.socket.close();
    child.kill();
    await sleep(400);
    rmSync(profile, { recursive: true, force: true });
  }
  console.log(failures ? `PRD browser smoke: ${failures} FAILURE(S)` : 'PRD browser smoke: PASS');
  if (failures) process.exitCode = 1;
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});

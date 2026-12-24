import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, realpathSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';

const CHROME_PATHS = [
  process.env.CHROME_BIN,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  '/usr/bin/chromium',
  '/usr/bin/google-chrome',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
].filter(Boolean);

export async function waitUntil(probe, label, timeout = 12_000) {
  const deadline = Date.now() + timeout;
  do {
    const result = await probe();
    if (result) return result;
    await sleep(50);
  } while (Date.now() < deadline);
  throw new Error(`等待超时：${label}`);
}

class Cdp {
  #nextId = 0;
  #pending = new Map();

  constructor(socket) {
    this.socket = socket;
    socket.addEventListener('message', ({ data }) => {
      const message = JSON.parse(data);
      const pending = this.#pending.get(message.id);
      if (!pending) return;
      this.#pending.delete(message.id);
      clearTimeout(pending.timer);
      if (message.error) pending.reject(new Error(message.error.message));
      else pending.resolve(message.result);
    });
    socket.addEventListener('close', () => {
      for (const { reject, timer } of this.#pending.values()) {
        clearTimeout(timer);
        reject(new Error('CDP 连接已关闭'));
      }
      this.#pending.clear();
    });
  }

  send(method, params = {}, sessionId) {
    const id = ++this.#nextId;
    return new Promise((resolveCommand, reject) => {
      if (this.socket.readyState !== WebSocket.OPEN) {
        reject(new Error('CDP 未连接'));
        return;
      }
      const timer = setTimeout(() => {
        this.#pending.delete(id);
        reject(new Error(`CDP 命令超时：${method}`));
      }, 12_000);
      this.#pending.set(id, { resolve: resolveCommand, reject, timer });
      this.socket.send(JSON.stringify({ id, method, params, sessionId }));
    });
  }

  async openPage(url, width = 1600, height = 1000) {
    const { targetId } = await this.send('Target.createTarget', { url: 'about:blank' });
    const { sessionId } = await this.send('Target.attachToTarget', { targetId, flatten: true });
    const send = (method, params) => this.send(method, params, sessionId);
    const resize = (width, height) => send('Emulation.setDeviceMetricsOverride', {
      width, height, deviceScaleFactor: 1, mobile: false,
    });
    const evaluate = async (expression, returnByValue = true, objectGroup) => {
      const result = await send('Runtime.evaluate', { expression, returnByValue, awaitPromise: true, objectGroup });
      if (result.exceptionDetails) {
        throw new Error(result.exceptionDetails.exception?.description ?? result.exceptionDetails.text);
      }
      return returnByValue ? result.result.value : result.result;
    };
    await send('Page.enable');
    await send('Runtime.enable');
    await resize(width, height);
    const navigation = await send('Page.navigate', { url });
    if (navigation.errorText) throw new Error(`页面访问失败：${navigation.errorText}`);
    return { send, resize, evaluate };
  }
}

export async function withBrowser(run) {
  const executable = CHROME_PATHS.find(existsSync);
  if (!executable) throw new Error('未找到 Chrome/Edge，请设置 CHROME_BIN');
  const tempRoot = realpathSync(tmpdir());
  const profile = mkdtempSync(join(tempRoot, 'b05-browser-'));
  const child = spawn(executable, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--disable-background-timer-throttling', '--window-size=1600,1000',
    '--remote-debugging-port=0', `--user-data-dir=${profile}`, 'about:blank',
  ], { stdio: 'ignore', windowsHide: true });
  let startupError;
  child.on('error', (error) => { startupError = error; });
  const exited = new Promise((done) => child.once('close', done));
  let socket;
  try {
    const portFile = join(profile, 'DevToolsActivePort');
    const [port, path] = await waitUntil(() => {
      if (startupError) throw startupError;
      if (child.exitCode !== null) throw new Error(`浏览器启动失败（${child.exitCode}）`);
      if (!existsSync(portFile)) return null;
      const parts = readFileSync(portFile, 'utf8').trim().split(/\r?\n/);
      return parts.length >= 2 ? parts : null;
    }, 'Chromium DevTools 端口');
    socket = new WebSocket(`ws://127.0.0.1:${port}${path}`);
    await new Promise((done, reject) => {
      socket.addEventListener('open', done, { once: true });
      socket.addEventListener('error', () => reject(new Error('连接 Chromium DevTools 失败')), { once: true });
    });
    return await run(new Cdp(socket));
  } finally {
    socket?.close();
    child.kill();
    await Promise.race([exited, sleep(1000)]);
    if (dirname(resolve(profile)) === tempRoot && basename(profile).startsWith('b05-browser-')) {
      rmSync(profile, { recursive: true, force: true, maxRetries: 3 });
    }
  }
}

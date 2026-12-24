// Audited, single-file LabFlow UI only. Run the submitted Python backend exclusively in offline Docker.
import { spawn } from 'node:child_process';
import { createHash, randomBytes } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { createInterface } from 'node:readline';
import { once } from 'node:events';
import { withBrowser, waitUntil } from './browserHarness.mjs';

const pageBytes = readFileSync('frontend/index.html');
const image = process.env.B06_DOCKER_IMAGE || '';
const name = process.argv[2];
if (createHash('sha256').update(pageBytes).digest('hex') !==
    '681841561ee6521432fc104271e4e6995fd9af893e02940e27d3e21527ed2e0a' ||
    !/^sha256:[a-f0-9]{64}$/.test(image) || !/^labflow-ui-[a-f0-9]{32}$/.test(name)) process.exit(1);

// Pipe only JSON requests to loopback inside the container. No network or host mounts.
const relay = String.raw`
import sys, os, json, base64, subprocess, time, http.client
from pathlib import Path
secret, backend, page = json.loads(sys.stdin.readline())
for path, content in (("backend/app.py",backend), ("frontend/index.html",page)):
    Path(path).parent.mkdir()
    Path(path).write_bytes(base64.b64decode(content))
p = subprocess.Popen([sys.executable,"-B","backend/app.py","--port","8079","--db","/tmp/browser.db"],
    stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
    env={**os.environ,"LABFLOW_DEMO_CODE":secret})
def request(method,path,body,session):
    conn = http.client.HTTPConnection("127.0.0.1",8079,timeout=5)
    try:
        conn.request(method,path,body.encode("utf8"),{"Content-Type":"application/json","X-Lab-Session":session})
        res = conn.getresponse()
        return [res.status,res.read(256000).decode("utf8")]
    finally:
        conn.close()
try:
    for _ in range(100):
        try:
            if request("GET","/","","")==[200,base64.b64decode(page).decode("utf8")]:
                break
        except OSError:
            pass
        time.sleep(.08)
    else:
        raise RuntimeError("no matching UI")
    print("READY",flush=True)
    for line in sys.stdin:
        print(json.dumps(request(*json.loads(line))),flush=True)
finally:
    p.terminate()
    p.wait(4)
`;
const code = randomBytes(16).toString('hex');
const child = spawn('docker',['run','--rm','--name',name,'-i','--pull=never','--read-only',
  '--network=none','--cap-drop=ALL','--security-opt=no-new-privileges','--user=10001:10001',
  '--pids-limit=64','--memory=512m','--cpus=1','--tmpfs=/tmp:rw,nodev,nosuid,size=64m',
  '-w','/tmp','--entrypoint','python',image,'-I','-B','-u','-c',relay],
  {stdio:['pipe','pipe','ignore'],windowsHide:true});
child.stdin.on('error',()=>{});
const lines = createInterface({input:child.stdout})[Symbol.asyncIterator]();
child.stdin.write(JSON.stringify([code,readFileSync('backend/app.py').toString('base64'),pageBytes.toString('base64')])+'\n');
let next = Promise.resolve();
function call(method,path,body='',session='') {
  const result = next.then(async()=>{
    child.stdin.write(JSON.stringify([method,path,body,session])+'\n');
    return JSON.parse((await lines.next()).value);
  });
  next=result.then(()=>{},()=>{});
  return result;
}

let gate, origin, step='startup';
const server=createServer(async(req,res)=>{
  try {
    if ('http://'+req.headers.host!==origin || (req.headers.origin && req.headers.origin!==origin)) {
      res.writeHead(403).end();return;
    }
    if (req.url==='/') {
      res.writeHead(200,{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store',
        'Content-Security-Policy':"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; form-action 'none'"}).end(pageBytes);
      return;
    }
    if (!/^\/api\/[a-z0-9/_-]+$/.test(req.url) || !['GET','POST'].includes(req.method)) {
      res.writeHead(404).end();return;
    }
    let body='';
    for await (const chunk of req) body+=chunk;
    const [status,raw]=await call(req.method,req.url,body,req.headers['x-lab-session']);
    if (req.method==='POST' && gate && gate.path===req.url) {
      gate.arrived({status,data:JSON.parse(raw)});
      await gate.ready;
    }
    res.writeHead(status,{'Content-Type':'application/json','Cache-Control':'no-store'}).end(raw);
  } catch {res.writeHead(502).end();}
});

class Failed extends Error {}
function expect(value) { if(!value) throw new Failed(step); }
const deadline = new Promise((_,reject)=>setTimeout(()=>reject(new Error('environment timeout')),48000).unref());
async function test(browser) {
  const {evaluate:ev}=await browser.openPage(origin+'/');
  const check=async expression=>{
    try {await waitUntil(()=>ev(expression),step,4000);} catch {throw new Failed(step);}
  };
  const click=async selector=>{
    const el='document.querySelector('+JSON.stringify(selector)+')';
    await check(el+'?.getClientRects().length > 0');
    await ev(el+'.click()');
  };
  const fill=async fields=>{
    for (const [id,value] of Object.entries(fields))
      await ev('document.getElementById('+JSON.stringify(id)+').value='+JSON.stringify(value));
  };
  const read=async path=>{
    const [status,raw]=await call('GET','/api/'+path,'',await ev("sessionStorage.getItem('lab_session')"));
    expect(status===200); return JSON.parse(raw);
  };
  // Hold back every mutation response until the UI has been checked for a premature success message.
  async function submit(label,path,selector,success,expected=200) {
    step=label;
    await ev('document.querySelector("#toasts").replaceChildren()');
    const response=Promise.withResolvers(), release=Promise.withResolvers();
    gate={path:'/api/'+path,arrived:response.resolve,ready:release.promise};
    let result;
    try {
      await click(selector);
      result=await Promise.race([response.promise,new Promise((_,reject)=>setTimeout(()=>reject(new Failed(label)),5000).unref())]);
      expect(result.status===expected && !await ev('!!document.querySelector(".toast:not(.err)")'));
    } finally {release.resolve();gate=null;}
    if (expected===200) await check('document.querySelector(".toast:not(.err)")?.textContent.includes('+JSON.stringify(success)+')');
    else {
      await check('!!document.querySelector(".toast.err")');
      expect(!await ev('!!document.querySelector(".toast:not(.err)")'));
    }
    return result.data;
  }
  const nav=page=>click('#nav [data-page="'+page+'"]');
  async function login(user) {
    step='login';
    if (await ev('!!sessionStorage.getItem("lab_session")')) {
      await click('#logoutBtn');
      await check('!sessionStorage.getItem("lab_session")');
    }
    await check('!!document.querySelector("#loginUser")');
    await fill({loginUser:user,loginPass:code});
    await submit('login','login','#loginForm button','欢迎');
    expect((await read('me')).username===user);
  }

  await login('admin');
  await nav('users'); await click('#usNew');
  await fill({ufUser:'probe_user',ufName:'UI test'});
  const account=await submit('account','users','#usForm [type=submit]','账户已保存');
  expect((await read('users')).some(u=>u.id===account.id && u.username==='probe_user'));
  await login('lab'); await nav('labs');
  await click('[data-labedit]');
  await fill({lfCap:'11'});
  const lab=await submit('maintenance','labs','#labForm [type=submit]','实验室配置已保存');
  expect((await read('labs')).some(l=>l.id===lab.id && l.capacity===11));
  await check('!!document.querySelector("[data-labedit]")');
  expect(!await ev('/删除|移除/.test(document.querySelector("#page-labs").innerText)'));
  await login('student1'); await nav('apply');
  await check('!!document.querySelector("#applyLab")?.value');
  await fill({applyDate:new Date(Date.now()+7*86400000).toISOString().slice(0,10),applyStart:'09:00',applyEnd:'10:00'});
  const apply=()=>submit('apply','bookings','#applyForm button','申请已提交');
  const first=await apply();
  const state=async(id,value)=>expect((await read('bookings')).some(b=>b.id===id && b.status===value));
  await state(first.id,'pending');
  await submit('duplicate','bookings','#applyForm button','',409);
  expect((await read('bookings')).length===1);
  await fill({applyStart:'11:00',applyEnd:'12:00'});
  const second=await apply();
  await state(second.id,'pending');
  await login('teacher'); await nav('approve');
  await click('[data-approve="'+first.id+'"]');
  await submit('approve','bookings/'+first.id+'/approve','#apForm [type=submit]','已批准预约');
  await state(first.id,'approved');
  await click('[data-reject="'+second.id+'"]');
  await fill({rjReason:'UI regression'});
  await submit('reject','bookings/'+second.id+'/reject','#rjForm [type=submit]','已驳回预约');
  await state(second.id,'rejected');
  await login('student1'); await nav('bookings');
  await ev('window.confirm=()=>true');
  await submit('cancel','bookings/'+first.id+'/cancel','[data-cancel="'+first.id+'"]','预约已取消');
  await state(first.id,'cancelled');
}
try {
  if ((await lines.next()).value!=='READY') throw Error('backend unavailable');
  server.listen(0,'127.0.0.1'); await once(server,'listening');
  origin='http://127.0.0.1:'+server.address().port;
  await withBrowser(browser=>Promise.race([test(browser),deadline]));
  console.log('VERIFIED');
} catch(error) {
  if(error instanceof Failed){console.log('ASSERT '+step);process.exitCode=2;}
  else { console.error('Probe unavailable at '+step); process.exitCode=1; }
} finally {
  child.stdin.end();
  server.closeAllConnections();
  server.close();
}

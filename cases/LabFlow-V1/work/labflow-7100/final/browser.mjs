import {withBrowser,waitUntil} from './browserHarness.mjs'
import fs from 'node:fs'
import {fileURLToPath} from 'node:url'
import {spawn} from 'node:child_process'
import {randomBytes} from 'node:crypto'
import {createServer} from 'node:net'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
const base=fileURLToPath(new URL('.',import.meta.url)),cwd=fs.mkdtempSync(join(tmpdir(),'labflow-ui-'))
const source=process.argv[2]||join(base,'V1')
for(const dir of ['backend','frontend'])fs.cpSync(join(source,dir),join(cwd,dir),{recursive:true})
const sock=createServer();await new Promise(ok=>sock.listen(0,'127.0.0.1',ok))
const port=sock.address().port,url='http://127.0.0.1:'+port
await new Promise(ok=>sock.close(ok))
const code=randomBytes(10).toString('hex')
let proc
const results=[]
async function start(){
 proc=spawn('python',['-B','-X','utf8','backend/app.py','--port',String(port),'--db','ui-test.sqlite3'],{cwd,windowsHide:true,env:{PATH:process.env.PATH,SYSTEMROOT:process.env.SYSTEMROOT,TEMP:tmpdir(),LABFLOW_DEMO_CODE:code}})
 await waitUntil(async()=>{try{return (await fetch(url+'/api/health')).ok}catch{return false}},'启动')
}
async function stop(){if(proc&&proc.exitCode===null)await new Promise(ok=>{proc.once('exit',ok);proc.kill()})}
try{
 await start()
 await withBrowser(async cdp=>{
 const page=await cdp.openPage(url,1380,900)
 const ev=page.evaluate
 async function click(sel){
  await waitUntil(()=>ev('!!document.querySelector('+JSON.stringify(sel)+')'),sel,4000)
  const {x,y}=await ev('(()=>{let el=document.querySelector('+JSON.stringify(sel)+');el.scrollIntoView({block:"center"});let r=el.getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2}})()')
  for(const type of ['mousePressed','mouseReleased'])await page.send('Input.dispatchMouseEvent',{type,x,y,button:'left',clickCount:1})
 }
 async function check(label,expr){
  try{await waitUntil(()=>ev(expr),label,4500)}
  catch(e){console.log((await ev('document.body.innerText')).slice(0,390));throw e}
  results.push(label);console.log('PASS',label)
 }
 async function shot(name){
  fs.writeFileSync(join(base,name+'.png'),Buffer.from((await page.send('Page.captureScreenshot',{format:'png'})).data,'base64'))
 }
 const has=t=>'document.body.innerText.includes('+JSON.stringify(t)+')'
 async function fill(k,v){await ev('document.querySelector('+JSON.stringify(k)+').value='+JSON.stringify(v))}
 async function login(u,title){
  await waitUntil(()=>ev("!!document.querySelector('#signin')"),'登录')
  await fill('[name=username]',u);await fill('[name=password]',code)
  await click('#signin button')
  await check(u+' 登录 '+title,'document.querySelector("h1")?.textContent==='+JSON.stringify(title))
 }
 async function logout(){await click('[data-action=logout]');await waitUntil(()=>ev("!!document.querySelector('#signin')"),'退出')}
 await login('student1','预约日历')
 await fill('[name=start]','10:00');await fill('[name=end]','11:00');await fill('[name=people]','8');await fill('[name=reason]','嵌入式系统课程实验')
 await shot('01-预约日历')
 await click('#apply button')
 await check('创建待审批申请',has('嵌入式系统课程实验')+'&&!!document.querySelector(".pending")')
 await logout();await login('teacher','审批中心')
 await click('[data-action=approve]')
 await check('教师批准', '!!document.querySelector(".approved")')
 await click('summary')
 await check('审批历史记录显示教师和决定',has('周老师')+'&&document.querySelector("details").innerText.includes("已批准")')
 await shot('02-教师审批')
 await logout();await login('student1','预约日历')
 await check('学生看到占用时段',has('已占用')+'&&!!document.querySelector(".busy")')
 await stop();await start()
 await page.send('Page.reload')
 await check('服务重启后占用保留','document.readyState==="complete" && !!document.querySelector(".busy")')
 await click('[data-id=list]');await click('[data-action=cancel]')
 await check('学生取消成功','!!document.querySelector(".cancelled")')
 await click('[data-id=schedule]')
 await check('重新查询日历释放时段','!!document.querySelector(".slot")&&!document.querySelector(".busy")')
 await logout();await login('lab','实验室管理')
 await fill('form[data-lab="1"] [name=capacity]','15')
 await click('form[data-lab="1"] button')
 await check('维护配置后重新加载',has('开放配置已保存')+'&&document.querySelector("form[data-lab] [name=capacity]").value==="15"')
 await logout();await login('admin','账户管理')
 await fill('#createUser [name=username]','labtest');await fill('#createUser [name=name]','测试学员');await click('#createUser button')
 await check('新建账号后列表刷新',has('测试学员'))
 await page.resize(390,844);await check('手机宽度无横向溢出','document.documentElement.scrollWidth<=390')
 await logout();await page.resize(1380,900)
 const file=join(cwd,'frontend/index.html')
 fs.writeFileSync(file,fs.readFileSync(file,'utf8').replace('<title>','<title>更新测试 · '))
 await page.send('Page.reload')
 await check('修改静态前端后普通刷新生效','document.title.startsWith("更新测试")')
 await shot('03-登录')
 })
 fs.writeFileSync(join(base,'browser.json'),JSON.stringify({source:source.split(/[\\/]/).pop(),timestamp:new Date(),results},null,2))
}finally{await stop();fs.rmSync(cwd,{recursive:true,force:true})}

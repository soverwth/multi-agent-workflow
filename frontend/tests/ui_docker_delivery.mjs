import {writeFileSync, existsSync} from 'node:fs';
import {join} from 'node:path';

export async function verifyDockerDelivery({base, cdp, openPage, sleep}, rid) {
  if(base!=='http://127.0.0.1:7210'||!/^TASK-RUN-[A-F0-9]+$/.test(rid))throw Error('仅允许 7210 本地运行');
  const folder=join('..','work','docker-acceptance',rid);
  const api=async (route,data)=>{
    const r=await fetch(base+'/api/'+route, data?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}:{});
    if(!r.ok)throw Error((await r.text()).slice(0,300));
    return r.json();
  };
  const path='task-runs/'+rid+'/acceptance';
  const read=async()=> (await api(path)).review;
  const initial=await read();
  if((await api('health')).version!=='local-preview'||initial.mode!=='runner'||!initial.usable||
      initial.checks.signed!==1||!initial.baseline.plan.startsWith('PLAN-review-demo-DOCKER-')||
      !existsSync(join(folder,'container.json'))) throw Error('演练运行或签名不匹配');
  const check=async (page,expr,label)=>{
    for(let i=0;i<60;i++){
      if(await page.evaluate('Boolean('+expr+')')){console.log('PASS',label);return;}
      await sleep(150);
    }
    throw Error(label);
  };
  const capture=async(page,name)=>{
    const png=await page.send('Page.captureScreenshot',{format:'png'});
    writeFileSync(join(folder,name+'.png'),Buffer.from(png.data,'base64'));
  };
  let app=(await api('runtime/start',{run_id:rid})).process;
  const name='联调验收-'+Date.now();
  const row="[...document.querySelectorAll('#task-list li[data-id]')].find(el=>el.querySelector('.title')?.textContent==='"+name+"')";
  const ready="document.querySelector('#status-line')?.textContent.includes('已加载')";
  try{
    const page=await openPage(cdp,'http://127.0.0.1:'+app.port+'/');
    await check(page,ready,'真实交付应用已加载');
    const tasksUrl='http://127.0.0.1:'+app.port+'/api/tasks';
    const listing=async()=>JSON.stringify((await (await fetch(tasksUrl)).json()).items);
    const before=await listing();
    for (const invalid of [{title:'   '},{title:name,priority:'invalid'},{title:name,status:'invalid'}]){
      const res=await fetch(tasksUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(invalid)});
      if(res.status!==400 || await listing()!==before) throw Error('无效输入处理错误');
    }
    console.log('PASS 空白标题、错误优先级和错误状态均被拒绝，数据不变');
    await page.evaluate("document.querySelector('#task-title').value='"+name+"';document.querySelector('#task-priority').value='high';document.querySelector('#task-form button').click()");
    await check(page,row,'新增任务');
    const change=async (selector,val)=>{
      await page.evaluate("(()=>{const el="+selector+"; document.querySelector('#status-line').textContent=''; el.value='"+val+"';el.dispatchEvent(new Event('change',{bubbles:true}))})()");
      await check(page,ready,'服务端响应 '+val);
    };
    await change('('+row+").querySelector('.row-status')",'done');
    for(const [field,val,show] of [['priority','low',false],['priority','high',true],['status','todo',false],['status','done',true]]){
      await change("document.querySelector('#filter-"+field+"')",val);
      await check(page,show?row:'!('+row+')',field+' 筛选 '+val);
    }
    const old=app.pid;
    app=(await api('runtime/restart',{run_id:rid,owner_token:app.owner_token})).process;
    if(old===app.pid)throw Error('重启未生效');
    await page.send('Page.reload',{ignoreCache:true});
    await sleep(1000);
    await check(page,'('+row+")?.querySelector('.row-status').value==='done'",'后端重启与页面刷新后状态保留');
    await capture(page,'behavior');
    await page.evaluate("document.querySelector('#status-line').textContent='';("+row+").querySelector('button.danger').click()");
    await check(page,ready+'&&!('+row+')','删除本次创建的演练条目');
    await page.send('Page.reload',{ignoreCache:true});
    await sleep(800);
    await check(page,ready+'&&!('+row+')','刷新后确认删除');
  } finally {
    await api('runtime/stop',{run_id:rid,owner_token:app.owner_token});
  }
  for(const [req,evidence] of [['R1','接口拒绝三类无效输入且数据不变。浏览器点击新增，查询到 '+name],['R2','浏览器实测两项筛选、修改状态、受控重启后 SQLite 数据保留、删除和刷新均通过。']]){
    const s=await read();
    if(s.version!==initial.version) throw Error('交付物发生变化，停止提交');
    await api(path,{action:'review',revision:s.revision,req,verdict:'pass',evidence});
  }
  const final=await read();
  if(final.result!=='reviewed'||final.version!==initial.version)throw Error(final.result);
  const report=await openPage(cdp,base+'/?review='+rid+'&check=3');
  await check(report,"document.querySelector('.dr-panel pre')?.textContent.includes('独立签名节点 1 / 1')",'报告显示独立签名和最终复测');
  await check(report,"document.querySelector('.dr-panel a[href*=repairs]')?.textContent.includes('修复差异')",'从验收报告追溯自动修复');
  await report.evaluate("[...document.querySelectorAll('.dr-panel button')].find(b=>b.textContent==='下载项目档案').click()");
  await check(report,"document.querySelector('.dr-panel')?.innerText.includes('项目档案已生成')",'验收页下载本版项目档案');
  await report.evaluate("document.querySelector('.dr-panel').scrollIntoView({block:'start'})");
  await sleep(250);
  await capture(report,'acceptance');
  const repair=await openPage(cdp,base+'/?repairs='+final.repairs[0].job);
  await check(repair,"document.querySelector('dialog[open]')?.innerText.includes('修复 2/3')",'修复详情显示两次修复');
  await repair.evaluate("(()=>{const entry=[...document.querySelectorAll('dialog details details')].find(x=>x.querySelector('summary').innerText.includes('修复差异'));if(entry){entry.open=true;entry.scrollIntoView({block:'center'})}})()");
  await sleep(250);
  await capture(repair,'repair');
  writeFileSync(join(folder,'验收报告.md'),await report.evaluate('document.querySelector(".dr-panel pre").textContent'));
  writeFileSync(join(folder,'验收记录.json'),JSON.stringify(final,null,2));
}

import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

export async function verifyReviewDemo({base, cdp, openPage, sleep}, rid) {
  if(base !== 'http://127.0.0.1:7210' || !/^TASK-RUN-[A-Z0-9-]+$/.test(rid))
    throw Error('仅支持 7210 独立副本的演练运行');
  const request = async (path, data) => {
    const res = await fetch(base+'/api/'+path, data ? {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)} : {});
    const json = await res.json();
    if(!res.ok) throw Error(json.error);
    return json;
  };
  const path='task-runs/'+rid+'/acceptance';
  const review = async () => (await request(path)).review;
  const original=await review();
  const health=await request('health');
  if(health.version!=='local-preview'||health.llm.enabled||original.mode!=='mock'||!original.parent||
      !original.baseline.plan.startsWith('PLAN-review-demo-'))throw Error('不是指定的离线演练');
  const folder=join('..','work','review-tests',rid);
  mkdirSync(folder,{recursive:true});
  const capture=async(page,title)=>{
    const shot=await page.send('Page.captureScreenshot',{format:'png'});
    writeFileSync(join(folder,title+'.png'),Buffer.from(shot.data,'base64'));
  };
  async function expect(page,expr,title) {
    for(let i=0;i<40;i++){
      if(await page.evaluate('Boolean('+expr+')')){console.log('PASS',title);return;}
      await sleep(120);
    }
    throw Error(title+' / '+String(await page.evaluate('document.body.innerText')).slice(0,500));
  }
  const before=await openPage(cdp,base+'/?review='+original.parent);
  await expect(before,'document.querySelector(".dr-panel .dr-failed")','原版识别缺失按钮');
  await capture(before,'1-original');
  const app=await request('runtime/start',{run_id:rid});
  const url='http://127.0.0.1:'+app.process.port;
  const name='演练-'+Date.now();
  try{
    const p=await openPage(cdp,url);
    await expect(p,'document.querySelector("#task-form button")?.textContent==="新增任务"','修复版存在新增按钮');
    await p.evaluate(`document.querySelector('#task-title').value='${name}';document.querySelector('#task-form button').click()`);
    const visible=`document.querySelector('#task-list')?.innerText.includes('${name}')`;
    await expect(p,visible,'点击新增后列表出现新任务');
    for(const [field,v,show] of [['priority','high',false],['priority','medium',true],['status','done',false],['status','todo',true]]){
      await p.evaluate(`(()=>{const el=document.querySelector('#filter-${field}');el.value='${v}';el.dispatchEvent(new Event('change'));})()`);
      await expect(p,show?visible:'!('+visible+')','筛选 '+field+'='+v);
    }
    await p.send('Page.reload',{ignoreCache:true});
    await sleep(1000);
    await expect(p,visible,'刷新后任务保留');
    await capture(p,'2-behavior');
  }finally{
    await request('runtime/stop',{run_id:rid,owner_token:app.process.owner_token});
  }
  const actions = original.result==='simulation' ? [] : [
    {action:'review',req:'R1',verdict:'pass',evidence:'浏览器自动化实测 · 点击新增任务，列表出现 '+name+'。'},
    {action:'review',req:'R2',verdict:'pass',evidence:'浏览器自动化实测 · 高优先级和已完成均过滤掉该任务，中优先级和待办均显示，强制刷新后仍可见。'},
  ];
  const issue=original.issues.find(i=>!i.closed && i.origin===original.parent && i.req==='R1');
  if(issue)actions.push({action:'resolve',ref:issue.id,evidence:'浏览器复验新增与筛选成功，证据见 '+rid+'/2-behavior.png'});
  for(const action of actions){
    const s=await review();
    if(s.version!==original.version)throw Error('文件或任务已变化，停止记录复测结果');
    await request(path,{...action,revision:s.revision});
  }
  const after=await openPage(cdp,base+'/?review='+rid+'&check=2');
  await expect(after,'document.querySelector(".dr-simulation")','模拟复验始终标注演练');
  await expect(after,'document.querySelector(".dr-table")?.innerText.includes("frontend/index.html")','比较页显示变化文件');
  await capture(after,'3-comparison');
  await after.evaluate('document.querySelectorAll(".dr-tabs button")[3].click()');
  await expect(after,'document.querySelector(".dr-panel pre")?.textContent.includes("浏览器自动化实测")','验收报告包含行为证据');
  writeFileSync(join(folder,'验收报告.md'),await after.evaluate('document.querySelector(".dr-panel pre").textContent'));
  writeFileSync(join(folder,'验收记录.json'),JSON.stringify(await review(),null,2));
  await capture(after,'4-report');
  await after.send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
  await sleep(400);
  await expect(after,'document.querySelector(".dr-panel").scrollWidth <= document.querySelector(".dr-panel").clientWidth+1','窄屏验收区域没有横向溢出');
  await capture(after,'5-narrow');
}

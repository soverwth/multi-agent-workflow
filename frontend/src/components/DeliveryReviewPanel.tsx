import { useState, useEffect } from 'react';
import { acceptanceMarkdown, deliveryReview, statusText, type DeliveryState, type Impact, type Issue } from '../api/deliveryReview';
import './DeliveryReviewPanel.css';

type Props = {
  base:string; runId:string; taskId?:string; runStatus?:string;
  onVersion:(id:string)=>void; onExecute:(id:string)=>void; onRequirements:()=>void;
};
const tabs = ['需求核验','问题与返工','版本与回归','验收报告'];
const Badge = ({value}:{value:string}) => <span className={'dr-badge dr-'+value}>{statusText[value] || value}</span>;
const ids = (keys:string[]) => keys.join('、') || '无';

function download(state:DeliveryState, json:boolean) {
  const file = new Blob([json ? JSON.stringify(state,null,2) : acceptanceMarkdown(state)],
    {type: json ? 'application/json' : 'text/markdown;charset=utf-8'});
  saveFile(file, state.run_id+'-验收-'+state.version.slice(0,8)+(json?'.json':'.md'));
}

function saveFile(file:Blob, filename:string) {
  const url = URL.createObjectURL(file);
  const a = document.createElement('a');
  a.href=url;
  a.download=filename;
  a.click();
  setTimeout(()=>URL.revokeObjectURL(url), 2000);
}

export function DeliveryReviewPanel({base,runId,taskId,runStatus,onVersion,onExecute,onRequirements}:Props) {
  const [s,set] = useState<DeliveryState>();
  const [tab,view] = useState(() => {
    if (taskId) return 1;
    const params = new URLSearchParams(location.search);
    const i = Number(params.get("check"));
    return params.get("review")===runId && [1,2,3].includes(i) ? i : 0;
  });
  const [busy,lock] = useState(false);
  const [notice,say] = useState('');
  const [error,warn] = useState('');
  const [req,pick] = useState('');
  const [targets,choose] = useState<string[]>(taskId?[taskId]:[]);
  const [scope,preview] = useState<{id:string;impact:Impact}>();
  const [compare,select] = useState(-1);
  const [evidence,note] = useState('');
  useEffect(()=>{
    const ctl=new AbortController();
    const {signal}=ctl;
    async function load() {
      const initial=(await deliveryReview(base,runId,undefined,signal)).review;
      if (signal.aborted || !initial) return;
      set(initial);warn('');say('');lock(false);
      if (initial.repair?.active || !initial.automatic?.needs_probe) return;
      lock(true);
      say('正在逐项执行隔离测试，原项目数据保持不变…');
      try {
        const result=await deliveryReview(base,runId,{revision:initial.revision,action:'auto'},signal);
        if (!signal.aborted && result.review) set(result.review);
      } finally {
        if (!signal.aborted) {lock(false);say('');}
      }
    }
    load().catch(e=>{if(!signal.aborted){lock(false);say('');warn(String(e.message));}});
    return ()=>ctl.abort();
  },[base,runId,runStatus]);

  useEffect(()=>{
    if (!s?.repair?.active) return;
    const ctl=new AbortController();
    let timer:number;
    async function poll() {
      try {
        const result=await deliveryReview(base,runId,undefined,ctl.signal);
        if (ctl.signal.aborted || !result.review) return;
        set(result.review);
        if (result.review.repair?.active) timer=window.setTimeout(poll,2500);
      } catch {
        if (!ctl.signal.aborted) warn('暂时无法获取返工进度，请刷新并复查。');
      }
    }
    timer=window.setTimeout(poll,2500);
    return ()=>{ctl.abort();window.clearTimeout(timer);};
  },[base,runId,s?.repair?.active]);

  async function exportRecords(state:DeliveryState) {
    if (busy || state.run_id!==runId) return;
    lock(true);warn('');say('');
    try {
      const url=base.replace(/\/+$/, '')+'/api/task-runs/'+encodeURIComponent(runId)+'/project-records';
      const response=await fetch(url+'?revision='+encodeURIComponent(state.revision),{cache:'no-store'});
      if (!response.ok) {
        const result=await response.json();
        throw Error(result.error?.message || result.error || '项目档案导出失败');
      }
      saveFile(await response.blob(),runId+'-项目档案-'+state.revision.slice(0,12)+'.zip');
      say('项目档案已生成，源码包可在成果交付页单独下载。');
    } catch (e) {warn(e instanceof Error?e.message:'项目档案导出失败');}
    finally {lock(false);}
  }

  async function act(action:string, payload:Record<string,unknown>={}, message='') {
    if (busy) return false;
    lock(true); warn(''); say('');
    try {
      const d=await deliveryReview(base,runId,action?{revision:s?.revision,action,...payload}:undefined);
      if (!action && d.review?.automatic?.can_probe) {
        say('正在重新执行各项需求的隔离测试…');
        d.review=(await deliveryReview(base,runId,{revision:d.review.revision,action:'auto'})).review;
      }
      if (d.review) {set(d.review);preview(undefined);}
      if (d.impact) preview({id:String(payload.ref),impact:d.impact});
      if (d.child) {onVersion(d.child);return true;}
      say(message);
      return true;
    } catch(e) {say('');warn(e instanceof Error?e.message:'操作失败');return false;}
    finally {lock(false);}
  }

  const current=s?.requirements.find(r=>r.id===req) ?? s?.requirements[0];
  const linked=(s?.tasks||[]).filter(t=>t.selectable);
  const comp=s?.comparisons[compare<0?(s.parent?0:s.comparisons.length-1):compare];
  const opened=(s?.issues.filter(i=>!i.closed&&!i.child).length || 0) + (s?.repair?.defects.length || 0);
  const verified=s?.requirements.filter(r=>r.status==='pass').length || 0;
  const cases=s?.requirements.flatMap(r=>r.cases||[]) || [];

  function issueCard(i:Issue) {
    const plan=scope?.id===i.id ? scope.impact : null;
    return <article className="dr-card" key={i.id}>
      <div className="dr-row"><strong>{i.id} · {statusText[i.kind]}</strong>
        <span>{i.req || '项目级'} · {ids(i.targets)}</span>
        <Badge value={i.closed?'已复验':i.child?'已创建返工版本':'待处理'} /></div>
      <p><b>复现</b>　{i.steps}</p><p><b>实际</b>　{i.actual}</p><p><b>期望</b>　{i.expected}</p>
      {i.closed ? <p>复验证据　{i.verification}</p> : i.child ?
        <button type="button" onClick={()=>onVersion(i.child!)}>查看 {i.child} →</button> :
        i.kind==='requirement'?<button type="button" onClick={onRequirements}>返回需求与方案修订基线</button>:
        i.kind==='permission'?<p>请在执行阶段核对权限或运行环境。反馈不会授予额外权限。</p>:
        <>
          <div className="dr-row">
            <button type="button" disabled={busy} onClick={()=>void act('impact',{ref:i.id})}>分析返工范围</button>
            {!s?.can_fork && <span>{s?.holds?.length ? '先在原运行核对调用或修复授权 · '+ids(s.holds) : '请先暂停并等待已派发节点收尾，再刷新。'}</span>}
          </div>
          {plan && <div className="dr-inset">
            <strong>重跑 {plan.redo.length} 个节点，复用 {plan.reuse.length} 个</strong>
            <p>复用　{ids(plan.reuse)}</p>
            {plan.redo.map(k=><div key={k}>{k} · {plan.reasons[k]}</div>)}
            <p>将创建独立的{statusText[s?.mode||'']}版本。保留原版，去「编排与执行」启动新运行。</p>
            <button type="button" className="primary" disabled={busy||!s?.can_fork}
              onClick={()=>void act('fork',{ref:i.id,token:plan.token})}>确认创建返工版本</button>
          </div>}
          {i.origin!==runId && <form className="dr-row" onSubmit={e=>{
            e.preventDefault(); void act('resolve',{ref:i.id,evidence:new FormData(e.currentTarget).get('proof')},'已记录复验，问题在本版关闭。');
          }}>
            <input aria-label="问题复验证据" name="proof" required maxLength={1200} placeholder="功能复测步骤与实际结果"/>
            <button disabled={busy||!s?.usable}>复验并关闭</button>
          </form>}
        </>}
    </article>;
  }

  return <section className="dr-panel" aria-label="交付验收与返工">
    <header className="dr-row"><h3>交付验收</h3>
      {s && <><Badge value={s.result}/><span>{statusText[s.mode]||s.mode} · {s.version.slice(0,10)}</span></>}
      <button type="button" className="dr-end" disabled={busy||s?.repair?.active} onClick={()=>void act('',{},'已按当前文件重新检查。')}>刷新并复查</button>
    </header>
    {error && <p className="dr-error" role="alert">{error}</p>}
    {notice && <p className="dr-note" role="status">{notice}</p>}
    {!s ? !error && <p>正在读取需求和文件摘要…</p> : <>
      <div className="dr-stats">
        <div><span>需求复核通过</span><strong>{verified} / {s.requirements.length}</strong></div>
        <div><span>待处理问题</span><strong>{opened}</strong></div>
        <div><span>独立签名节点</span><strong>{s.checks.signed} / {s.tasks.length}</strong></div>
        <div><span>最终文件</span><strong>{Object.keys(s.files).length}</strong></div>
      </div>
      {s.automatic && <section className="dr-auto" aria-label="自动验收结果" aria-live="polite">
        <div className="dr-row"><strong>自动验收</strong>
          <span>自动通过 {s.automatic.passed.length} 项</span>
          <span>人工复核 {s.automatic.manual.length} 项</span>
          <span>未通过 {s.checks.failed.length} 项</span>
          <span>待验证 {s.checks.pending.length} 项</span>
        </div>
        {cases.length ? <p>独立检查 {cases.filter(c=>c.status==='pass').length} / {cases.length} 通过。应用测试使用隔离容器，报告检查核对实测证据。未覆盖的验收条件仍需复核。</p> : s.automatic.can_probe
          ? <p>已匹配全栈样例，复查时将用临时数据库执行接口与浏览器测试。</p>
          : !!s.checks.pending.length && <p>已检查交付文件、页面规则和独立测试证据。缺少验证的需求请补充受控测试或手动复测。</p>}
        {s.automatic.warnings.map(w=><p key={w} className="dr-warn">待排查　{w}</p>)}
        {s.repair?.active && <p role="status">正在自动返工并复测，完成后将更新结果。可在编排与执行中查看进度。</p>}
        {s.repair?.message && <p role="status">{s.repair.message}</p>}
        {s.repair?.defects.map(d=><p className="dr-warn" key={d.req+d.case}>
          {d.req} · {d.case} · {d.file} → {ids(d.targets)}　{d.actual}
        </p>)}
        {s.repair?.enabled && <div className="dr-row">
          <span>重跑 {ids(s.repair.redo||[])}，复用 {s.repair.reuse?.length} 个节点。将调用已配置模型生成独立版本，最多一轮。</span>
          <button type="button" className="primary" disabled={busy} onClick={()=>void act('repair_auto',{max_rounds:1})}>自动返工并复测</button>
        </div>}
        {s.repair && !s.repair.enabled && !s.repair.active && s.automatic.can_probe && !s.repair.message &&
          !s.children.length && !opened && !!cases.length && !s.checks.failed.length &&
          <details><summary>失败时自动返工</summary>
            <p>本次复测若定位到明确失败，将调用模型返工一轮并复测全部用例。保留当前版本。证据不足不会触发返工。</p>
            <button type="button" disabled={busy} onClick={()=>void act('verify_repair',{max_rounds:1},'复测完成，未触发返工。')}>复测并在失败时自动返工</button>
          </details>}
      </section>}
      <p className="dr-meta">{s.run_id} · {s.baseline.spec} · {s.baseline.plan_version}
        {s.mode!=='runner' && ' · 演练数据不计入真实交付验收'}</p>
      {s.parent && <div className="dr-row dr-note">
        <span>返工版本 · 已复用 {s.tasks.filter(t=>t.reused).length} 个节点</span>
        <button onClick={()=>onVersion(s.parent!)}>查看原版本</button>
        <button onClick={()=>onExecute(runId)}>前往编排与执行</button>
      </div>}
      {!!s.children.length && <div className="dr-row">返工记录 {s.children.map(c=><button key={c} onClick={()=>onVersion(c)}>{c} →</button>)}</div>}
      <nav className="dr-tabs" aria-label="验收视图">{tabs.map((t,i)=><button key={t} aria-pressed={tab===i} onClick={()=>view(i)}>{t}</button>)}</nav>
      {tab===0 && <>
        {!s.usable && <div className="dr-warn">
          {s.status!=='SUCCEEDED'&&<p>任务状态为 {s.status}，请先完成编排与执行。</p>}
          {!!s.checks.missing.length && <p>缺少交付文件　{ids(s.checks.missing)}</p>}
          {!!s.checks.invalid.length && <p>文件摘要不符　{ids(s.checks.invalid)}</p>}
          {!!s.checks.unverified.length && <p>缺少已验收的对应文件　{ids(s.checks.unverified)}</p>}
        </div>}
        {!current ? <p>旧计划没有可核对的需求条目。仍可提交项目级问题。</p> :
          <div className="dr-split">
            <div className="dr-list">{s.requirements.map(r=><button type="button" key={r.id}
              aria-pressed={r.id===current.id} onClick={()=>{pick(r.id);note('');}}>
              <span>{r.id} · {r.title}</span><Badge value={r.status}/></button>)}</div>
            <div className="dr-detail" key={current.id}>
              <strong>{current.title}</strong><p>{current.description}</p>
              <p>关联节点　{ids(current.tasks)}</p>
              {!current.criteria.length && <p className="dr-warn">原规格缺少验收标准，无法认定通过。</p>}
              <ol>{current.criteria.map((c,i)=><li key={i}>{c}</li>)}</ol>
              <ul>{current.constraints.map((c,i)=><li key={'c'+i}>约束 · {c}</li>)}</ul>
              {current.cases?.map(c=><article className="dr-card" key={c.id}>
                <div className="dr-row"><Badge value={c.status}/><strong>{c.id}</strong><span>{c.file}</span>
                  {c.seconds!==undefined && <span>{c.seconds} 秒</span>}</div>
                <p>对应验收条件　{c.covers.join('、')||'补充检查'}</p>
                <p>预期　{c.expected}</p><p>实际　{c.actual}</p>
              </article>)}
              {current.binding && <details><summary>独立测试配置</summary>
                <p>在平台的可信测试清单中使用以下需求指纹绑定用例。验收条件修改后需重新核对用例。</p>
                <code style={{overflowWrap:'anywhere'}}>{current.binding}</code>
              </details>}
              {s.rules.filter(c=>c.req===current.id).map(c=><div key={c.id} className="dr-row">
                <Badge value={c.status}/><span>{c.label}「{c.value}」</span></div>)}
              {current.automatic && <p className="dr-auto"><b>自动核验　</b>{current.automatic.reason}</p>}
              <details><summary>添加页面检查</summary>
                <p>只检查最终 HTML 的文字或按钮。动态内容与点击行为需实际复测。新增规则将重置本版复核状态，原证据保留在报告中。</p>
                <form className="dr-row" onSubmit={async e=>{
                  e.preventDefault();const f=e.currentTarget;
                  if(await act('rule',{req:current.id,...Object.fromEntries(new FormData(f))},'已重新核验页面。'))f.reset();
                }}>
                  <select name="kind" aria-label="检查方式"><option value="button">存在按钮</option><option value="contains">页面包含</option><option value="excludes">页面不含</option></select>
                  <input name="value" aria-label="检查内容" required maxLength={120} placeholder="例如 开始"/>
                  <button disabled={busy}>添加并检查</button>
                </form>
              </details>
              {current.evidence && current.method!=='automatic' && <p>上次复测　{current.evidence}</p>}
              <label>行为复测证据<textarea rows={2} value={evidence} maxLength={1200} placeholder="在哪个页面执行了什么操作，实际结果如何？" onChange={e=>note(e.target.value)}/></label>
              <div className="dr-row">
                {['pass','fail'].map(v=><button key={v} className={v==='pass'?'primary':''}
                  disabled={busy||!evidence.trim()||(v==='pass'&&(current.automatic?.status==='fail'||!s.usable||!current.criteria.length||!current.tasks.length||s.rules.some(c=>c.req===current.id&&c.status!=='pass')))}
                  onClick={async()=>{if(await act('review',{req:current.id,evidence,verdict:v},'已保存复测证据。'))note('');}}>
                  {v==='pass'?'复测通过':'记录失败'}</button>)}
                <button onClick={()=>{pick(current.id);choose([]);view(1);}}>反馈此需求</button>
              </div>
            </div>
          </div>}
      </>}
      {tab===1 && <>
        {s.repair?.defects.map(d=><article className="dr-card" key={d.req+d.case}>
          <div className="dr-row"><strong>{d.req} · {d.case}</strong><Badge value="fail" /></div>
          <p>定位　{d.file} → {ids(d.targets)}</p>
          <p>预期　{d.expected}</p><p>实际　{d.actual}</p>
          <button type="button" onClick={()=>{pick(d.req);note('');view(0);}}>查看关联需求</button>
        </article>)}
        {[...s.issues].reverse().map(issueCard)}
        <details open={!opened || !!taskId || !!req}><summary>提交新问题</summary>
          <form className="dr-form" onSubmit={async e=>{
            e.preventDefault();const f=e.currentTarget;
            if (await act('feedback',{...Object.fromEntries(new FormData(f)),req,targets},'问题已登记，请分析返工范围。')) {
              f.reset();choose([]);pick('');note('');
            }
          }}>
            <label>问题类型<select name="kind">{['ui','behavior','quality','requirement','permission'].map(k=><option key={k} value={k}>{statusText[k]}</option>)}</select></label>
            <label>关联需求<select value={req} onChange={e=>{pick(e.target.value);choose([]);note('');}}>
              <option value="">项目级问题</option>
              {s.requirements.map(r=><option key={r.id} value={r.id}>{r.id} · {r.title}</option>)}</select></label>
            <label className="dr-wide">定位问题节点（可多选）
              <select aria-label="选择返工任务" value="" onChange={e=>{if(e.target.value)choose([...targets,e.target.value]);}}>
                <option value="">选择节点，系统会自动推算下游依赖</option>
                {[...linked].sort((a,b)=>Number(b.refs.includes(req))-Number(a.refs.includes(req))).filter(t=>!targets.includes(t.id)).map(t=>
                  <option key={t.id} value={t.id}>{t.refs.includes(req)?'关联 · ':''}{t.id} · {t.goal.slice(0,65)}</option>)}
              </select>
            </label>
            {!!targets.length && <div className="dr-row dr-wide">{targets.map(k=><button type="button" key={k} onClick={()=>choose(targets.filter(v=>v!==k))}>{k} ×</button>)}</div>}
            <label className="dr-wide">复现步骤<input name="steps" required maxLength={500} placeholder="页面、环境和操作步骤"/></label>
            <label>实际表现<textarea name="actual" required maxLength={500} rows={2}/></label>
            <label>期望结果<textarea name="expected" required maxLength={500} rows={2}/></label>
            <button className="primary" disabled={busy||!targets.length}>登记问题</button>
          </form>
        </details>
      </>}
      {tab===2 && <>
        <div className="dr-row">
          <button disabled={busy} onClick={async()=>{if(await act('checkpoint',{},'已冻结需求结论和文件摘要。'))select(s.comparisons.length);}}>保存当前对照版本</button>
          {!!s.comparisons.length && <select aria-label="对照版本" value={comp?s.comparisons.indexOf(comp):0} onChange={e=>select(Number(e.target.value))}>
            {s.comparisons.map((p,i)=><option key={i} value={i}>{p.run_id!==runId?'原版本':'快照 '+(i+(s.parent?0:1))} · {p.version.slice(0,10)}</option>)}</select>}
        </div>
        {!comp ? <p>修改前保存快照，修改后点击「刷新并复查」。返工版本自动保留创建时的原版摘要。</p> :
          <>
            <p>与 {comp.run_id} 比较，{comp.files.length} 个文件变化，{comp.regressions.length} 项由通过变为失败，{comp.retest.length} 项需重新验证。</p>
            <div className="dr-table">
              {comp.files.map(f=><div key={f.path}><span>{f.change} · {f.path}</span>
                <code title={f.before}>{f.before?.slice(0,10)||'—'}</code><code title={f.after}>{f.after?.slice(0,10)||'—'}</code></div>)}
            </div>
            <div className="dr-table"><div><b>需求与页面检查</b><b>原版本</b><b>当前</b></div>
              {comp.checks.map(c=><div key={c.id}><span>{c.id} · {c.title}</span><Badge value={c.before}/><Badge value={c.after}/></div>)}
            </div>
          </>}
        <details><summary>查看节点执行与复用情况</summary>
          {s.tasks.map(t=><p key={t.id}>{t.id} · {t.reused?'复用原运行证据':'执行 '+t.attempt+' 次'} · {t.state}　{t.goal}</p>)}
        </details>
      </>}
      {tab===3 && <>
        <div className="dr-row">
          {s.repairs?.map(r => <a className="btn" key={r.job} href={'/?repairs='+r.job} target="_blank" rel="noreferrer">{r.task} 修复差异与复测</a>)}
          <button className="primary" disabled={busy || s.run_id!==runId} onClick={()=>exportRecords(s)}>下载项目档案</button>
          <button onClick={()=>download(s,false)}>下载验收报告</button>
          <button onClick={()=>download(s,true)}>导出 JSON</button>
        </div>
        <p>档案包含任务使用的需求快照、执行与修复记录、测试报告和交付清单。已冻结的讨论随档案导出，源码包另行下载。</p>
        <details open><summary>验收与返工记录</summary>
          {s.timeline.length===0 && <p>当前尚未记录复测或问题。</p>}
          {[...s.timeline].reverse().map((e,i)=><p key={i}>{new Date(e.time).toLocaleString()} · {statusText[e.action]} {e.ref} {statusText[e.verdict||'']} {e.evidence}</p>)}
        </details>
        <details><summary>报告预览</summary><pre>{acceptanceMarkdown(s)}</pre></details>
      </>}
    </>}
  </section>;
}

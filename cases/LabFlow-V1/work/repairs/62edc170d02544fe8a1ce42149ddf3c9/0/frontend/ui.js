'use strict'
const $=s=>document.querySelector(s), app=$('#app'), toast=$('#toast')
const esc=s=>String(s??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const roles={student:'学生',teacher:'教师',lab:'实验室管理员',admin:'系统管理员'}
const statuses={pending:'待审批',approved:'已批准',rejected:'已驳回',cancelled:'已取消'}
const logo=`<div class="brand"><span class="mark"><svg width="27" height="27" viewBox="0 0 30 30"><path d="M10 4h10m-8 0v9L5 24q-1 2 2 2h16q3 0 2-2l-7-11V4M9 18h12" fill="none" stroke="currentColor" stroke-linejoin="round" stroke-width="2.5"/></svg></span>LabFlow</div>`
let me,tab,selected=1,records=[],labs=[],users=[],session='',timer,seq=0
const date=(offset=0,base=new Date())=>{const d=new Date(base);d.setDate(d.getDate()+offset);return [d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-')}
let day=date(1)
function say(msg,error=false){clearTimeout(timer);toast.textContent=msg;toast.className=error?'error':'';toast.hidden=false;timer=setTimeout(()=>toast.hidden=true,3500)}
async function api(path,data){
 const r=await fetch('/api/'+path,{signal:AbortSignal.timeout(15000),method:data?'POST':'GET',headers:{'Content-Type':'application/json','X-Lab-Session':session},body:data?JSON.stringify(data):undefined})
 const d=await r.json()
 if(!r.ok){if(r.status===401 && session)login();throw Error(({invalid_time:'时间格式有误',outside_opening_hours:'时段超出开放时间或起止顺序有误',invalid_date:'请输入合法日期'})[d.error]||d.error)}
 return d
}
const options=(map,v)=>Object.entries(map).map(([k,label])=>`<option value="${esc(k)}" ${String(v)===k?'selected':''}>${esc(label)}</option>`).join('')
function login(){
 seq++;session='';sessionStorage.removeItem('lf');me=null;tab=null;records=[];users=[];selected=1;day=date(1)
 app.innerHTML=`<div class="hero"><div class="login"><div class="intro">${logo}
 <h1>实验室预约与管理</h1><p>查询空闲时段，提交预约，追踪审批进度。</p>
 <svg class="art" viewBox="0 0 370 200" fill="none" aria-hidden="true">
 <path d="M10 171H350M10 185H350M62 30V170M310 30V170" stroke="#446392" stroke-dasharray="5 5"/>
 <g stroke="#88e4d3" stroke-width="3" stroke-linejoin="round"><path d="M48 56h54m-44 0v36L27 154q-6 16 11 16h74q17 0 11-16L92 92V56"/>
 <path d="M45 123q16-9 30 0t30 0l15 30q6 14-9 14H38q-13 0-7-14Z" fill="#39c9ba" stroke="none"/>
 <path d="M146 170V54h102v116m-90-100h30v25h-30zm48 0h30v25h-30zm-48 42h30v25h-30zm48 0h30v25h-30zM157 54V28h79v26"/>
 <path d="M280 62h47m-39 0v85a16 16 0 0 0 32 0V62"/><path d="M292 108h24v39a12 12 0 0 1-24 0Z" fill="#699df8" stroke="none"/></g>
 <g fill="#80ebd4"><circle cx="66" cy="110" r="4"/><circle cx="82" cy="90" r="3"/><circle cx="290" cy="23" r="8"/></g></svg></div>
 <form id="signin"><h2>登录工作台</h2><label>本地账号<input name="username" list="ids" required value="student1" autocomplete="username"></label>
 <datalist id="ids">${options({student1:'学生 · 林言',student2:'学生 · 江宁',teacher:'教师',lab:'实验室管理员',admin:'系统管理员'})}</datalist>
 <label>演示口令<input type="password" name="password" required placeholder="输入启动终端显示的口令" autocomplete="current-password"></label>
 <button class="primary">登录</button><small>本地演示账户<br>学生 student1 / student2　教师 teacher<br>实验室管理员 lab　系统管理员 admin</small></form></div></div>`
}
const btn=(a,label,id='',css='')=>`<button type="button" class="${css}" data-action="${a}" data-id="${esc(id)}">${label}</button>`
function stat(label,n){return `<div class="stat"><small>${label}</small><strong>${n}</strong></div>`}
async function render(){
 const key=++seq
 const menus={student:{schedule:'预约日历',list:'我的预约'},teacher:{list:'审批中心',schedule:'预约日历'},lab:{labs:'实验室管理',schedule:'预约日历'},admin:{users:'账户管理'}}[me.role]
 tab=tab||Object.keys(menus)[0]
 const [l,r,u]=await Promise.all([api('labs'),menus.list?api('bookings'):[],menus.users?api('users'):[]])
 if(key!==seq)return
 labs=l;records=r;users=u
 let body=''
 if(tab==='schedule'){
  const live=labs.filter(l=>l.enabled), lab=live.find(l=>l.id===selected)||live[0]
  if(!lab)body='<section>当前没有开放的实验室</section>'
  else{
   selected=lab.id
   const a=await api('calendar?lab_id='+selected+'&date='+day)
   if(key!==seq)return
   const days=Array.from({length:7},(_,i)=>date(i,day+'T12:00:00')).map(d=>btn('day',`${'日一二三四五六'[new Date(d+'T12:00:00').getDay()]}<b>${d.slice(8)}</b>`,d,day===d?'primary':'')).join('')
   body=`<section><div class="toolbar"><label>实验室<select id="labSelect">${options(Object.fromEntries(live.map(l=>[l.id,l.name])),selected)}</select></label><label>起始日期<input id="day" type="date" value="${day}"></label>${btn('day','今天',date())}</div>
   <div class="days">${days}</div><div class="row"><h2>${esc(lab.name)}</h2><span>${lab.opens} – ${lab.closes}　最多 ${lab.capacity} 人</span></div>
   <div class="slots">${a.free.map(x=>`<span class="slot">空闲　${x.start} – ${x.end}</span>`).join('')}${a.busy.map(x=>`<span class="slot busy">已占用　${x.start} – ${x.end}</span>`).join('')}</div></section>`
   if(me.role==='student')body+=`<section><h2>申请预约 · ${day}</h2><form id="apply" class="forms">
   <label>开始时间<input name="start" type="time" value="${lab.opens}" required></label><label>结束时间<input name="end" type="time" required></label>
   <label>使用人数<input name="people" type="number" min="1" max="${lab.capacity}" value="1" required></label><label>用途<input name="reason" maxlength="200" placeholder="例如 单片机课程实验"></label>
   <div class="row wide"><small>整间预约，审批通过后占用时段。</small><button class="primary">提交预约</button></div></form></section>`
  }
 }else if(tab==='list'){
  body=`<div class="stats">${['pending','approved','all'].map(s=>stat(statuses[s]||'全部预约',records.filter(r=>s==='all'||s===r.status).length)).join('')}</div><section><div class="toolbar"><label>搜索预约<input id="find" placeholder="姓名、实验室或日期"></label><label>审批状态<select id="filter">${options({'':'全部状态',...statuses})}</select></label></div><div id="rows"></div></section>`
 }else if(tab==='users'){
  body=`<section><h2>新建本地账户</h2><form id="createUser" class="toolbar"><label>账号<input name="username" required pattern="[a-zA-Z][a-zA-Z0-9_]{2,31}"></label><label>姓名<input name="name" required maxlength="32"></label><label>角色<select name="role">${options(roles)}</select></label><button class="primary">创建账户</button></form></section>
  <section><h2>本地账户 · ${users.length}</h2>${users.map(u=>`<div class="record row"><span><b>${esc(u.name)}</b>${esc(u.username)}</span>${me.id===u.id?'当前管理员':`<div class="stack"><select aria-label="角色" id="role${u.id}">${options(roles,u.role)}</select>${btn('role','保存角色',u.id)}${btn('enable',u.enabled?'停用':'启用',u.id)}</div>`}</div>`).join('')}</section>`
 }else{
  body=`<section><h2>开放配置</h2>${[...labs,{}].map(l=>`<form class="record toolbar" data-lab="${l.id||''}"><label>实验室名称<input required name="name" value="${esc(l.name)}"></label><label>开放<input required name="opens" type="time" value="${l.opens||'08:00'}"></label><label>关闭<input name="closes" type="time" required value="${l.closes||'20:00'}"></label><label>容量<input name="capacity" type="number" required min="1" value="${l.capacity||10}"></label><label>状态<select name="enabled">${options({1:'开放',0:'停用'},l.enabled??1)}</select></label><button class="primary">${l.id?'保存':'新增'}</button></form>`).join('')}</section>`
 }
 app.innerHTML=`<div class="shell"><aside class="nav">${logo}${Object.entries(menus).map(([k,v])=>btn("tab",v,k,tab===k?'on':'')).join('')}<div class="account">${esc(me.name)}<small>${roles[me.role]}</small></div>${btn('logout','退出登录')}</aside><main><div class="row"><div><small>LabFlow　/　${roles[me.role]}工作台</small><h1>${menus[tab]}</h1></div>${btn('refresh','刷新数据')}</div>${body}</main></div>`
 if(tab==='list')list(0)
}
function list(page){
 const s=$('#find').value.toLowerCase(),v=$('#filter').value
 const arr=records.filter(r=>(!v||v===r.status)&&[r.student,r.lab,r.date,r.reason].join(' ').toLowerCase().includes(s))
 $('#rows').innerHTML=(arr.slice(page*6,page*6+6).map(r=>{
 const actions=me.role==='teacher'&&r.status==='pending'?btn('approve','批准',r.id,'primary')+btn('reject','驳回',r.id,'danger'):me.role==='student'&&['approved','pending'].includes(r.status)?btn('cancel','取消预约',r.id):''
 return `<article class="record" data-record="${r.id}"><div class="row"><span><b>${esc(r.lab)}</b><span class="pill ${r.status}">${statuses[r.status]}</span></span><span>${r.date}　${r.start} – ${r.end}</span></div>
 <div class="row"><span>${esc(r.student)} · ${r.people} 人　${esc(r.reason)}</span><span class="stack">${actions}</span></div>
 <details><summary>审批历史 · #${r.id}</summary>${r.history.map(h=>`<div>${h.created}　${esc(h.actor_name)}　${statuses[h.status]}　${esc(h.note)}</div>`).join('')}</details></article>`
 }).join('')||'<div class="empty">没有符合条件的预约</div>')+`<div class="row"><small>共 ${arr.length} 条</small><div class="stack">${page?btn('page','上一页',page-1):''}${arr.length>(page+1)*6?btn('page','下一页',page+1):''}</div></div>`
}
async function safe(f){
 try{await f()}catch(e){
  const offline=e.name==='TimeoutError'||e.name==='TypeError'
  say(offline?'连接中断或超时，请刷新核对结果后再操作':e.message,true)
 }
}
app.oninput=e=>{if(e.target.id==='find')list(0)}
app.onchange=e=>safe(async()=>{
 if(e.target.id==='filter')return list(0)
 if(e.target.id==='day'&&e.target.value)day=e.target.value
 else if(e.target.id==='labSelect')selected=Number(e.target.value)
 else return
 await render()
})
app.onsubmit=e=>{
 e.preventDefault()
 const form=e.target,d=Object.fromEntries(new FormData(form))
 safe(async()=>{
 const submit=form.querySelector('button')
 if(submit.disabled)return
 submit.disabled=true
 try{
 if(form.id==='signin'){
  const result=await api('login',d)
  me=result.user;session=result.session;sessionStorage.setItem('lf',session)
 }else if(form.id==='apply'){
  await api('bookings',{...d,date:day,lab_id:selected,people:Number(d.people)})
  tab='list';say('已提交预约，等待审批')
 }else if(form.id==='createUser'){await api('users',d);say('账户已创建')}
 else {if(form.dataset.lab)d.id=Number(form.dataset.lab);await api('labs',{...d,capacity:Number(d.capacity),enabled:d.enabled==='1'});say('开放配置已保存')}
 await render()
 }finally{submit.disabled=false}
 })
}
app.onclick=e=>safe(async()=>{
 const node=e.target.closest('button[data-action]')
 if(!node)return
 const {action:a,id}=node.dataset
 if(a==='logout'){await api('logout',{});return login()}
 if(a==='tab')tab=id
 if(a==='page')return list(Number(id))
 if(a==='day')day=id
 if(['approve','reject','cancel'].includes(a)){
  const reason=a==='reject'?prompt('请输入驳回原因'):''
  if(reason===null)return
  await api('bookings/'+id+'/'+a,{reason});say('预约状态已更新')
 }
 if(a==='enable'||a==='role'){
  const u=users.find(u=>String(u.id)===id)
  await api('users',{id:u.id,role:a==='role'?$('#role'+id).value:u.role,enabled:a==='role'?!!u.enabled:!u.enabled});say('账户已更新')
 }
 await render()
})
if(location.protocol!=='file:' && !location.pathname.startsWith('/preview/')){
 session=sessionStorage.getItem('lf')||''
 if(!session)login()
 else safe(async()=>{me=await api('me');await render()})
}

import {useEffect, useRef, useState} from 'react'

type Entry = {stage:string; at:number; round:number; log?:string; code?:number|null; diff?:string; cause?:string; plan?:string; passed?:boolean; expected?:string; version:string}
type Job = {max_rounds?:number;operation?:string;decision?:string;expires?:number;binding?:string;fault?:{code:string;action:string};id:string; project:string; status:string; round:number; deadline:number; events:Entry[]}

const labels:Record<string,string> = {RUNNING:'执行中',FAILED:'已停止',PASSED:'通过',BLOCKED:'阻塞',APPROVAL:'待确认',PAUSED:'已暂停',PUBLISHING:'发布中',begin:'开始',resume:'恢复',patch:'修复差异',verdict:'独立验收结论',install:'安装依赖',build:'构建',start:'启动',health:'健康检查',test:'回归测试',accept:'独立验收',service_log:'服务日志',service_exit:'进程状态',cleanup:'清理容器',publish:'写回源码',sandbox:'创建隔离环境',upload:'传入快照',proposal:'待确认方案'}
export function RepairPanel() {
  const selected = new URLSearchParams(location.search).get('repairs') || ''
  const dialog=useRef<HTMLDialogElement>(null)
  const [open,setOpen]=useState(()=>new URLSearchParams(window.location.search).has('repairs'))
  const [engine,setEngine]=useState('')
  const [jobs,setJobs]=useState<Job[]>([])
  const [error,setError]=useState('')
  useEffect(()=>{
    if(open && !dialog.current?.open) dialog.current?.showModal()
  },[open])
  useEffect(()=>{
    if(!open) return
    const controller=new AbortController()
    const read=async()=>{
      try {
        const r=await fetch('/api/repairs'+(selected?'?id='+encodeURIComponent(selected):''),{signal:controller.signal,cache:'no-store'})
        if(!r.ok) throw Error(String(r.status))
        const data=await r.json()
        setEngine(data.docker_at_start || '')
        setJobs(data.jobs)
        setError('')
      } catch(e){if(!controller.signal.aborted)setError(String(e))}
    }
    void read()
    const t=setInterval(read,3000)
    return ()=>{clearInterval(t);controller.abort()}
  },[open,selected])
  return <>
    <button type="button" className="btn sm" onClick={()=>setOpen(true)}>修复记录</button>
    {open && <dialog ref={dialog} aria-label="项目修复记录" onClose={()=>setOpen(false)} style={{textAlign:'left',whiteSpace:'normal',overflowWrap:'anywhere',fontSize:14,margin:'auto',width:'min(900px,94vw)',height:'80vh',border:'1px solid #abc',borderRadius:14,padding:24,overflow:'auto',color:'#173834'}}>
      <button style={{float:'right'}} onClick={()=>dialog.current?.close()}>关闭</button>
      <h2>项目修复记录</h2>
      {engine && <p>本次启动已连接 Docker · {engine} · 修复容器禁用外部网络</p>}
      <p>{error || (jobs.length?(selected?'当前节点的修复记录':'最近 15 次任务')+' · 每 3 秒刷新':'暂无修复记录。仅绑定本地修复配置的真实任务会在这里生成记录。')}</p>
      {jobs.map(j=><details key={j.id} open={selected===j.id} style={{padding:'16px 0',borderBottom:'1px solid #dae7e4'}}>
        <summary style={{cursor:'pointer'}}>{j.project} · {labels[j.status]??j.status} · 修复 {j.round}/{j.max_rounds??3}</summary>
        <p>{j.id} · 截止 {new Date(j.deadline*1000).toLocaleString()}</p>
        {j.fault && j.status!=='PASSED' && <p>{j.fault.code} · {j.fault.action}</p>}
        {j.decision && <p>授权状态 {j.decision} · {j.binding}</p>}
        {j.status==='APPROVAL' && <section>
          <p>核对补丁后仅授权本次文件变更，验证失败时保留原版本。到期 {new Date((j.expires??0)*1000).toLocaleString()}</p>
          <pre style={{whiteSpace:'pre-wrap'}}>{[...j.events].reverse().find(e=>e.stage==='proposal')?.diff}</pre>
          {['approve','reject'].map(choice=><button key={choice} onClick={async()=>{
            const token=window.prompt('输入本地 --resume 命令显示的一次性令牌')
            if(!token)return
            const res=await fetch('/api/repairs/decision',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:j.id,operation:j.operation,choice,token})})
            if(!res.ok)window.alert('请查看授权状态和事件，操作未执行或已拒绝')
          }}>{choice==='approve'?'批准一次':'拒绝'}</button>)}
        </section>}
        {j.events.map((e,i)=><details key={i} style={{padding:6}}>
          <summary style={{cursor:'pointer'}}>{new Date(e.at*1000).toLocaleTimeString()} · 第 {e.round} 轮 · {labels[e.stage]??e.stage} {e.code!==undefined?'退出码 '+(e.code??'超时'):''} {e.passed===undefined?'':e.passed?'通过':'失败'} {e.cause}</summary>
          <pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{[e.version,e.plan,e.diff,e.log,e.expected].filter(Boolean).join('\n')}</pre>
        </details>)}
      </details>)}
    </dialog>}
  </>
}

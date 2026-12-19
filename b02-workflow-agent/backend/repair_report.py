"""Export immutable repair evidence from B03, excluding pending approvals."""
import json
import os
import time
import threading

_export_lock = threading.Lock()
from uuid import uuid4
import sqlite3
from contextlib import closing
from .repair_job import ROOT, RepairState, digest


def export():
    with _export_lock:
        _export_snapshot()


def _export_snapshot():
    db=RepairState(ROOT)
    with closing(sqlite3.connect(db.db)) as conn:
        jobs=[json.loads(row[0]) for row in conn.execute("SELECT body FROM jobs ORDER BY rowid DESC")]
    lines=["# 阻塞修复运行记录","","按创建时间倒序列出全部运行，包括调试期间的失败。FAILED 表示任务没有交付，预算和错误契约的反向测试需结合断言判断。点击编号查看完整阶段日志。","","| 修复记录 | 项目 | 绑定任务 | 结果 | 轮数 | 秒 |","|---|---|---|---|---:|---:|"]
    details=[]
    for job in jobs:
        key=job["id"]
        safe={k:v for k,v in job.items() if k not in ("pending","token")}
        payload=json.dumps(safe,indent=2,ensure_ascii=False).encode()
        dst=ROOT/key/("evidence-"+str(job["rev"])+".json")
        if not dst.exists():
            temp=dst.with_suffix("."+uuid4().hex+".tmp")
            try:
                temp.write_bytes(payload)
                try:
                    os.link(temp,dst)
                except FileExistsError:
                    pass  # Concurrent winner must still pass the byte comparison below.
            finally:
                temp.unlink(missing_ok=True)
        if dst.read_bytes()!=payload:
            raise ValueError("existing evidence changed")
        events=job["events"]
        duration=events[-1]["at"]-events[0]["at"]
        lines.append(f"| [{key[:10]}]({key}/{dst.name}) | {job['project'].split(chr(92))[-1]} | {job.get('binding') or '本地'} | {job['status']} | {job['round']} | {duration:.1f} |")
        details.extend(["","## "+key,"","证据 SHA-256 "+digest(payload),"","基线 "+job["base"],"","最后候选 "+job["version"],""])
        for e in events:
            stage=e["stage"]
            if stage=="patch":
                details.extend([f"第 {e['round']} 轮。{e['cause']}。{e['plan']}。","","\x60\x60\x60diff",e["diff"],"\x60\x60\x60",""])
            elif stage=="verdict":
                details.append("- B06 独立验收"+("通过" if e["passed"] else "拒绝"))
            elif stage in ("install","build","start","test","accept","integrity","runtime","reap"):
                details.append(f"- 第 {e['round']} 轮 {stage} 退出码 {e['code'] if e['code'] is not None else '超时，无正常退出码'}")
    index=ROOT/(uuid4().hex+".tmp")
    try:
        index.write_text("\n".join(lines+details),encoding="utf-8")
        for attempt in range(6):
            try:
                os.replace(index,ROOT/"运行记录.md")
                break
            except PermissionError:
                if os.name != "nt" or attempt == 5:
                    raise
                time.sleep(.02 * 2**attempt)
    finally:
        index.unlink(missing_ok=True)
    print("exported",len(jobs))


if __name__=="__main__":
    export()

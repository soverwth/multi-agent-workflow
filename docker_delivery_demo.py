"""Run the local 7210 container acceptance, without remote models or existing projects."""
from pathlib import Path
import os, sys, json, hashlib, secrets, subprocess, io, zipfile
from urllib.request import urlopen
from uuid import uuid4
from review_demo import http, plan, BASE, ROOT

work = ROOT / "work"
b02 = ROOT / "b02-workflow-agent"
sys.path.insert(0, str(b02))
from backend.fullstack_scaffold import build_fullstack_scaffold
from backend.task_api import TaskApi
from backend.llm import OpenAICompatibleClient

def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")

def run():
    h = http("health")
    if h["version"] != "local-preview" or h["llm"]["enabled"] or Path(h["cwd"]) != b02:
        raise RuntimeError("仅支持本地离线 7210 副本")
    from preview_docker import connect
    if not connect():
        raise RuntimeError("缺少本机 7210 隔离环境")
    image = os.environ["B06_DOCKER_IMAGE"]
    subprocess.run(["docker","image","inspect","--format","{{.Id}}",image],check=True)
    client = OpenAICompatibleClient()
    client.configure(enabled=False)
    api = TaskApi(b02/"data"/"task-state.db", execution_mode="runner", llm_client=client)
    o = api.orchestrator
    doc = plan("DOCKER-" + uuid4().hex[:8].upper())
    doc["title"] = doc["source_spec"]["title"] = "个人任务管理 · Docker 自动修复验收"
    doc["source_spec"]["requirements"][1]["acceptance"].append("修改状态后刷新仍然生效，删除后列表不再显示")
    doc["input_snapshot"]["spec_sha256"] = hashlib.sha256(json.dumps(doc["source_spec"],sort_keys=True).encode()).hexdigest()
    files = build_fullstack_scaffold(doc["title"])
    files["DELIVERY.md"] = "# 个人任务管理\n\n在项目目录运行 python backend/app.py 后打开 http://127.0.0.1:5000/ 。\n\n运行 python -m unittest discover -s backend/tests -v 复测接口和 SQLite 持久化。\n"
    task = doc["tasks"][0]
    task.update(goal="修复后端启动和健康接口，验收完整任务管理项目",req_refs=["R1","R2"],
                acceptance=["通过 CRUD 和 SQLite 回归","健康接口返回约定字段","页面可以新增并筛选任务"],
                write_scope=list(files),outputs=list(files),required_test_ids=["TC-API","TC-HEALTH"],
                retry_budget=3,timeout=480)
    doc.update(tasks=[task],topological_order=["T01"])
    pid = o.load_plan(doc)["plan_id"]
    rid = o.create_run(pid,execution_mode="runner")["run_id"]
    print(rid,flush=True)
    project = api.deliverables_root/rid
    folder = work/"repair-bindings"/rid
    evidence = work/"docker-acceptance"/rid
    for d in (project,folder,evidence):
        d.mkdir(parents=True,exist_ok=False)
    for path,body in files.items():
        if path == "backend/app.py":
            body = body.replace("def init_db(path: str) -> None:", "def init_db(path: str) -> None").replace('"service": "task-manager"','"servcie": "task-manager"')
        (project/path).parent.mkdir(parents=True,exist_ok=True)
        (project/path).write_bytes(body.encode())
    health = ["python","-c","import urllib.request as u;print(u.urlopen('http://127.0.0.1:8090/api/health').read().decode())"]
    expected = '{"status": "ok", "service": "task-manager"}'
    test = ["python","-m","unittest","discover","-s","backend/tests","-v"]
    start = ["python","backend/app.py","--port","8090","--db","/tmp/acceptance.sqlite3"]
    check = """import subprocess,sys,time,urllib.request,json
p=subprocess.Popen([sys.executable,'backend/app.py','--port','8090','--db','/tmp/verify.sqlite3'])
try:
 for n in range(50):
    try:
        response=urllib.request.urlopen('http://127.0.0.1:8090/api/health',timeout=1)
        break
    except OSError: time.sleep(.1)
 else: raise AssertionError('no service')
 assert json.load(response)=={'status':'ok','service':'task-manager'}
 assert '新增任务' in urllib.request.urlopen('http://127.0.0.1:8090/').read().decode()
 print('PASS: health contract and frontend')
finally:
 p.terminate()
 p.wait(timeout=3)
"""
    suite = dict(cases=[dict(test_id="TC-API",command=test),dict(test_id="TC-HEALTH",command=["python","-c",check])])
    dump(folder/"suite.json",suite)
    os.environ.update(B06_EVIDENCE_KEY=secrets.token_hex(32), B06_EVIDENCE_SUITE=str(folder/"suite.json"))
    dump(folder/"T01.json",dict(project=str(project),image=image,editable=["backend/app.py"],
        delivery_files=list(files), require_signed_evidence=True,plan_version=doc["plan_version"],
        case_ids={"TC-API":"test","TC-HEALTH":"accept"},install=["python","-m","pip","check"],
        build=["python","-m","compileall","-q","backend"],start=start,health=health,test=test,
        accept=health,expected=expected))
    state = o.run(rid)["run"]
    item = state["tasks"][0]
    print(state["status"],item["error"],item["blocked_reason"],item["review"],flush=True)
    if state["status"]!="SUCCEEDED": raise RuntimeError("未通过编排验收")
    result = api.store.get_task_state(rid,"T01")["result"]
    job_id=result["repair_job"]
    job=http("repairs?id="+job_id)["jobs"][0]
    print(job_id,job["status"],job["round"])
    assert job["status"]=="PASSED" and job["round"]==2
    assert all((project/k).read_bytes()==v.encode() for k,v in files.items())
    dump(evidence/"container.json",dict(run=rid,job=job_id,image=image,events=job["events"],gate=item["review"],report=result["evidence"]["report"]))
    package=http("delivery/"+rid+"/package",run_id=rid)
    with urlopen(BASE+package["package_url"]) as resp:
        data=resp.read()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert set(z.namelist())==set(files)|{"MANIFEST.json"}
        assert all(z.read(k)==v.encode() for k,v in files.items())
        assert json.loads(z.read("MANIFEST.json"))==package["manifest"]
    (evidence/"source.zip").write_bytes(data)
    status=http("task-runs/"+rid+"/acceptance")["review"]
    print(status["checks"],flush=True)
    assert status["usable"] and status["checks"]["signed"]==1
    return rid

def acceptance_bundle(rid):
    folder = work/"docker-acceptance"/rid
    state = json.loads((folder/"验收记录.json").read_bytes())
    audit = json.loads((folder/"container.json").read_bytes())
    if (state["result"] != "reviewed" or state["mode"] != "runner" or state["checks"]["signed"] != 1
            or state["run_id"] != audit["run"] or state["version"] != http("task-runs/"+rid+"/acceptance")["review"]["version"]):
        raise RuntimeError("验收结论与当前版本不一致")
    patches = [e for e in audit["events"] if e["stage"]=="patch"]
    summary = ["# Docker 自动修复与交付验收", "", "运行 "+rid, "修复记录 "+audit["job"],
               "固定镜像 "+audit["image"], "",
               "本地内置前后端示例注入两个故障，规则修复仅允许修改 backend/app.py。未使用在线模型。"]
    for event in patches:
        summary.extend(["", "## 第 "+str(event["round"])+" 次修复", event["cause"], event["plan"],
                        "", "```diff",event["diff"].rstrip(),"```"])
    summary.extend(["", "## 最终结果", "", "独立容器回归、接口契约比对和 B06 签名校验均通过。浏览器验证新增、筛选、状态修改、重启持久化和删除。具体记录见验收报告与 container.json。",
                    "", "源码包 SHA-256  "+hashlib.sha256((folder/"source.zip").read_bytes()).hexdigest(),
                    "", "签名在运行时核验，包内未保存密钥，不提供离线重新签名。"])
    (folder/"自动修复.md").write_text("\n".join(summary)+"\n", encoding="utf8")
    with zipfile.ZipFile(folder/"交付与验收.zip","w",zipfile.ZIP_DEFLATED) as archive:
        for name in ("source.zip","自动修复.md","验收报告.md","验收记录.json","container.json",
                     "repair.png","behavior.png","acceptance.png"):
            archive.write(folder/name,name)
    with zipfile.ZipFile(folder/"交付与验收.zip") as archive:
        if archive.testzip() is not None:
            raise RuntimeError("交付包完整性检查未通过")
    print(folder/"交付与验收.zip")


if __name__=="__main__":
    rid = run()
    subprocess.run(["node","tests/ui_smoke.mjs",BASE,"--docker-acceptance",rid],
                   cwd=ROOT/"frontend",check=True)
    acceptance_bundle(rid)

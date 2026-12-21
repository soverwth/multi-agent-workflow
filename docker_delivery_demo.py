"""Run the local 7210 container acceptance, without remote models or existing projects."""
from pathlib import Path
import os, sys, json, hashlib, secrets, subprocess, io, zipfile
from urllib.request import Request, urlopen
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

def discussion_plan():
    """Use the workflow's real discussion bridge, with explicit offline fixture edits."""
    title = "个人任务管理 · Docker 自动修复验收"
    constraints = "前后端本机运行，SQLite 持久化。"
    discussion = http("runs", idea=title, constraints=constraints, max_rounds=2)["run"]["run_id"]
    path = "runs/" + discussion
    http(path + "/until-control-point", run_id=discussion)
    http(path + "/confirm", run_id=discussion)
    template = plan("DOCKER-" + uuid4().hex[:8].upper())
    requirements = template["source_spec"]["requirements"]
    for item in requirements:
        item["actor"] = "个人任务管理者"
    requirements[0].update(
        preconditions=["打开本机任务页，等待列表加载完成。"],
        main_flow=["填写任务标题并选择优先级，点击新增任务。",
                   "前端去除标题两端的空白，向后端提交标题、优先级和初始状态。",
                   "后端保存任务并返回编号。前端重新读取列表，用户可以按标题找到刚新增的任务。"],
        exception_flows=["标题为空或仅含空白时不能创建任务。", "接口收到不支持的状态或优先级时拒绝写入。"],
        input_fields=[dict(name="title", label="任务标题", type="string", required=True),
                      dict(name="priority", label="优先级", type="string", required=False)],
        output_fields=[dict(name="id", label="任务编号", type="integer", required=True)],
        constraints=["新任务默认为待办。优先级可选低、中、高，接口未传优先级时按中处理。"])
    requirements[0]["acceptance"].append("接口提交纯空白标题或无效优先级时返回 400，列表无新增任务")
    requirements[1].update(
        title="按状态和优先级筛选，保存任务变更",
        description="用户可以专注查看符合条件的任务，更新进度或删除任务，重新打开页面后继续使用上次保存的结果。",
        preconditions=["已有一条可修改的高优先级任务。"],
        main_flow=["将任务状态从待办切换为已完成，等待保存成功。",
                   "分别选择优先级和状态，列表只保留同时满足两个条件的条目。",
                   "重启服务并刷新页面，核对该任务的状态，再删除任务并重新加载列表。"],
        exception_flows=["没有匹配项时不显示其他任务。清除筛选后可以再次看到未删除的任务。"],
        input_fields=[dict(name="status", label="状态筛选", type="string", required=False),
                      dict(name="priority", label="优先级筛选", type="string", required=False)],
        output_fields=[dict(name="items", label="匹配的任务列表", type="array", required=True)],
        constraints=["状态可选待办、进行中和已完成。重启时使用原数据库文件。"])
    requirements[1]["acceptance"].extend(["高优先级的已完成任务在待办筛选下不可见，切回已完成后可见",
                                           "重启服务并刷新后仍能读到已完成状态，删除后刷新不再显示该任务"])
    edit = dict(title=title, expected_revision=http(path + "/prd")["prd"]["revision"],
                requirements=requirements, overview=dict(
                    problem="个人任务散落在临时记录中，用户难以判断哪些事项需要优先处理，也容易在重启应用后丢失已完成的进度。",
                    constraints=constraints),
                proposal={"objectives":["通过同一张任务列表记录待办、核对优先级并跟踪完成状态。"],
                    "scope_in":["单人使用，支持新增、查询、筛选、更新状态和删除任务。"],
                    "scope_out":["本次演练不覆盖多用户协作、跨设备同步和公网部署。"],
                    "risks":[{"risk":"启动时改用其他数据库会看到不同的任务列表。",
                              "mitigation":"从相同目录启动并保持数据库路径一致。"}],
                    "architecture": {"frontend": "HTML、CSS 和 JavaScript 任务表单与列表",
                        "backend": "Python HTTP 服务，负责参数校验、查询和更新。",
                        "database": "SQLite，默认保存到工作目录下的 tasks.sqlite3。",
                        "api": "通过 /api/tasks 新增和查询任务，按编号修改或删除。通过 /api/health 检查服务状态。"},
                    "validation_plan":["先用接口用例检查参数校验和增删改查，再通过浏览器验证筛选、刷新和服务重启。",
                                       "使用独立测试任务，复测完成后删除该条记录。"]}, open_questions=[],
                note="离线验收样例，补齐两项需求的操作流程、数据字段和异常处理。")
    with urlopen(Request(BASE + "/api/" + path + "/prd", method="PATCH", data=json.dumps(edit).encode(),
                         headers={"Content-Type": "application/json"}), timeout=40) as res:
        edited = json.load(res)["prd"]
    bridge = http("task-runs/from-discussion", discussion_run_id=discussion, delivery_type="full-web-project")
    doc = http("task-plans/" + bridge["run"]["plan_id"])["plan"]["document"]
    source = doc["phase1_source"]
    assert source["r1_sha256"] == edited["sha256"] and source["prd_revision"] == edited["revision"]
    print(discussion, "PRD r" + str(edited["revision"]), "B01", doc["plan_version"], flush=True)
    # A deterministic repair exercise has one operator-bound task, not the full B01 implementation DAG.
    doc["plan_version"] = template["plan_version"]
    doc["generated_by"] = "Local Docker repair fixture"
    task = template["tasks"][0]
    task.update(project_id=doc["project_id"], spec_version=doc["spec_version"], inputs=[doc["spec_version"]],
                contract_version=doc["contract_version"], design_refs=["DS-R1", "DS-R2"])
    return doc, task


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
    doc, task = discussion_plan()
    files = build_fullstack_scaffold(doc["title"])
    files["DELIVERY.md"] = """# 个人任务管理

解压 source.zip 后进入包含 backend 和 frontend 的目录。使用 Python 3.11 和标准库，无需配置密钥。
运行 python backend/app.py 后打开 http://127.0.0.1:5000/ 。若端口占用，可加 --port 8090 并同步修改访问地址。
前端保存后刷新页面。后端修改后按 Ctrl+C 停止，再从同一目录启动。默认数据库为当前目录的 tasks.sqlite3。
运行 python -m unittest discover -s backend/tests -v 复测接口和 SQLite 持久化。
这是面向本机的单用户示例，不含账号管理和公网部署配置。
"""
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
    route = BASE + "/api/task-runs/" + rid + "/project-records?revision=" + state["revision"]
    with urlopen(route, timeout=40) as res:
        records = res.read()
    with zipfile.ZipFile(io.BytesIO(records)) as z:
        assert z.testzip() is None
        archive = json.loads(z.read("需求/讨论归档.json"))
        assert archive["run_id"] == state["baseline"]["discussion"] and archive["r1_sha256"] == state["baseline"]["r1"]
        assert archive["brief"].strip() == z.read("需求/精简PRD.md").decode().strip()
        assert archive["standard"].strip() == z.read("需求/标准PRD.md").decode().strip()
        assert json.loads(z.read("验收/验收记录.json"))["revision"] == state["revision"]
        manifest = json.loads(z.read("交付/MANIFEST.json"))
        assert {f["path"]: f["sha256"] for f in manifest["files"]} == state["files"]
        repairs = json.loads(z.read("执行/故障与修复.json"))["repairs"]
        assert repairs[0]["job"] == audit["job"] and sum(e["stage"] == "patch" for e in repairs[0]["events"]) == 2
        for line in z.read("SHA256SUMS.txt").decode().splitlines():
            sha, filename = line.split("  ", 1)
            assert hashlib.sha256(z.read(filename)).hexdigest() == sha
    (folder/"项目档案.zip").write_bytes(records)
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
        for name in ("source.zip","项目档案.zip","自动修复.md","验收报告.md","验收记录.json","container.json",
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

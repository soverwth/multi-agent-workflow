"""Reproducible local-only demonstration on port 7210. Does not invoke a model."""
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen, Request
from urllib.error import HTTPError
from uuid import uuid4

BASE = "http://127.0.0.1:7210"
ROOT = Path(__file__).resolve().parent


def http(path, **data):
    req = Request(BASE + "/api/" + path, data=json.dumps(data).encode() if data else None,
                  headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=40) as res:
            return json.load(res)
    except HTTPError as exc:
        raise RuntimeError(exc.read().decode()[:500]) from exc


def plan(suffix):
    project = "review-demo-" + suffix
    reqs = [
        {"req_id": "R1", "title": "新增任务", "description": "用户通过表单创建一条个人任务。",
         "acceptance": ["页面有「新增任务」按钮", "输入标题提交后，新任务出现在列表中"], "priority":"must"},
        {"req_id": "R2", "title": "任务筛选与持久化", "description": "按状态、优先级查看任务，刷新后数据保留。",
         "acceptance": ["筛选只显示匹配项", "刷新列表后已创建的任务仍存在"], "priority":"must"},
    ]
    contract = "C1-v1.0"
    spec = "S1-v1.0"
    baseline = {"requirements": reqs, "project_id": project, "title": "任务管理 · 返工演练"}
    def task(key, goal, refs, deps, files):
        return {"task_id": key, "role_id": "AgentIntegrationAgent", "block_id": "B04", "project_id": project,
                "req_refs": refs, "design_refs": ["DS-1"], "contract_version": contract, "spec_version": spec,
                "goal": goal, "inputs": [spec], "outputs": ["artifact-"+key], "depends_on": deps,
                "capability": "BE-01", "write_scope": files, "acceptance": [goal],
                "required_test_ids": ["TC-"+key], "priority":"P0", "timeout":60, "retry_budget":1,
                "escalation_target":"B02 WorkflowAgent"}
    tasks = [
        task("T01", "实现任务存储与查询", ["R2"], [], ["backend/**"]),
        task("T02", "创建表单和新增任务按钮", ["R1"], [], ["frontend/index.html"]),
        task("T03", "实现状态和优先级筛选", ["R2"], ["T01"], ["frontend/app.js"]),
        task("T04", "整合前后端并核对新增流程", ["R1","R2"], ["T02","T03"], ["README.md"]),
        task("T05", "回归测试与交付验证", ["R1","R2"], ["T04"], ["checks/**"]),
    ]
    return {"project_id":project,"spec_version":spec,"contract_version":contract,"title":baseline["title"],
            "generated_by":"Local deterministic demo","plan_version":"PLAN-"+project+"-v1.0",
            "generated_at":"2026-12-18T00:00:00Z", "source_spec":baseline, "delivery_type":"full-web-project",
            "tasks":tasks,"topological_order":[t["task_id"] for t in tasks],"required_requirements":["R1","R2"],
            "input_snapshot":{"spec_sha256":hashlib.sha256(json.dumps(baseline,sort_keys=True).encode()).hexdigest(),
                              "spec_version":spec,"contract_version":contract,"requirement_count":2,"design_entry_count":1}}


def run_demo():
    health = http("health")
    if health["version"] != "local-preview" or Path(health["cwd"]) != ROOT / "b02-workflow-agent" or health["llm"]["enabled"]:
        raise RuntimeError("仅允许在本副本的离线预览中演练。")
    suffix = uuid4().hex[:8].upper()
    loaded = http("task-plans/load", plan=plan(suffix))
    parent = http("task-runs", plan_id=loaded["plan"]["plan_id"])["run"]["run_id"]
    def execute(rid):
        path = "task-runs/"+rid
        assert http(path)["run"]["execution_mode"] == "mock"
        http(path+"/run", max_steps=20)
        assert http(path)["run"]["status"] == "SUCCEEDED"
        http("delivery/"+rid+"/scaffold", port=5000)
    def review(rid, action="", **body):
        path = "task-runs/"+rid+"/acceptance"
        s = http(path)["review"]
        return http(path, action=action, revision=s["revision"], **body) if action else s
    execute(parent)
    # Inject a reversible, isolated UI fault before taking the initial snapshot.
    page = ROOT / "work" / "deliverables" / parent / "frontend" / "index.html"
    html = page.read_text(encoding="utf8")
    assert '<button type="submit">新增任务</button>' in html
    page.write_text(html.replace('<button type="submit">新增任务</button>', ''), encoding="utf8")
    # Static button check comes directly from the imported acceptance criterion.
    assert review(parent)["checks"]["failed"] == ["R1"]
    issue = review(parent, "feedback", req="R1", kind="ui", targets=["T02"], steps="进入任务管理，查看标题输入框右侧。",
                   actual="没有新增按钮，无法用鼠标提交。", expected="出现新增任务按钮并可提交。")["review"]["issues"][0]
    scope = review(parent,"impact",ref=issue["id"])["impact"]
    assert set(scope["reuse"]) == {"T01","T03"}
    child = review(parent, "fork", ref=issue["id"], token=scope["token"])["child"]
    execute(child)
    current = review(child)
    assert current["rules"][0]["status"] == "pass"
    print(json.dumps({"original":parent,"repair":child,"issue":issue["id"],"redo":scope["redo"],
                      "reused":scope["reuse"],"version":current["version"]},ensure_ascii=False))


if __name__ == "__main__":
    run_demo()

"""Read-only project records. No arbitrary file paths, source trees or runtime settings."""
import hashlib
import io
import json
import re
import zipfile

from .delivery import scan_secrets
from .delivery_review import DeliveryReview
from .requirement_cases import report_case
from .errors import WorkflowError
from .prd_brief import read_frozen, scrub


def _encode(value):
    value = scrub(value)
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
    if scan_secrets(text) or re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", text):
        raise WorkflowError("项目档案疑似含凭据，已停止导出。请先移除敏感内容。", 409)
    return (text.rstrip() + "\n").encode()


def _requirements(controller, source, state, files):
    if source.get("archive_sha256"):
        archive = read_frozen(controller.store, source.get("run_id"), source.get("prd_revision"),
                              source["archive_sha256"])
        if not archive.get("r1_sha256") or archive["r1_sha256"] != state["baseline"]["r1"]:
            raise WorkflowError("讨论归档与任务的 R1 摘要不一致。", 409)
        files["需求/讨论归档.json"] = archive
        files["需求/精简PRD.md"] = archive["brief"]
        if archive.get("standard"):
            files["需求/标准PRD.md"] = archive["standard"]
        return f"讨论 {archive['run_id']} · PRD r{archive['revision']} · R1 {archive['r1_sha256']}"
    origin = "旧计划未冻结讨论，按任务输入导出" if source.get("run_id") else "导入规格，无关联讨论"
    lines = ["# 需求快照", "", origin, ""]
    for req in state["requirements"]:
        lines.extend([f"## {req['id']} · {req['title']}", req["description"], ""])
        lines.extend("- 约束 " + item for item in req["constraints"])
        lines.extend("- 验收 " + item for item in req["criteria"])
        lines.append("")
    files["需求/规格快照.md"] = "\n".join(lines)
    return origin


def _repairs(state):
    if not state["repairs"]:
        return []
    from .repair_job import ROOT, RepairState
    store = RepairState(ROOT)
    records = []
    for ref in state["repairs"]:
        try:
            job = store.read(ref["job"])
        except KeyError:
            records.append({**ref, "status": "记录缺失"})
            continue
        if job.get("binding") != state["run_id"] + "/" + ref["task"]:
            raise WorkflowError("自动修复记录与任务不匹配。", 409)
        fields = ("stage", "at", "round", "version", "cause", "plan", "diff", "code", "passed", "patch_id")
        events = [{key: e[key] for key in fields if key in e} for e in job["events"]]
        records.append({**ref, "status": job["status"], "events": events})
    return records


def _report(state, tasks):
    result = {"reviewed": "复测通过", "simulation": "模拟演练通过", "failed": "验收有问题", "pending": "待验证"}
    lines = ["# 测试与验收报告", "", f"{state['run_id']} · {state['mode']} · {result[state['result']]}",
             "", "交付版本 " + state["version"], "", f"签名核验通过的节点数 {state['checks']['signed']}",
             "", "## 需求复测"]
    for req in state["requirements"]:
        lines.extend(["", f"### {req['id']} · {req['title']} · {req['status']}",
                      "自动核验　" + req["automatic"]["reason"],
                      "人工复测　" + req["evidence"] if req["method"] == "manual" else ""])
        for case in req.get("cases", []):
            lines.extend(report_case(case))
    for issue in state["issues"]:
        lines.append(f"- {issue['id']} · {issue.get('req')} · {issue['targets']} · "
                     + (issue.get("verification") or issue.get("child") or "待处理"))
    lines.extend(["", "## 页面检查"])
    for rule in state["rules"]:
        lines.append(f"- {rule['req']} · {rule['label']} {rule['value']} · {rule['status']}")
    lines.extend(["", "## 任务与质量门"])
    for task in state["tasks"]:
        lines.append(f"- {task['id']} · {task['state']} · {task['gate'] or '未评审'} · {task['goal']}")
    lines.extend(["", "## 测试用例"])
    for task in tasks:
        for case in task["test_results"]:
            lines.append(f"- {task['task_id']} · {case.get('test_id')} · {case.get('status')}")
    if not any(t["test_results"] for t in tasks):
        lines.append("尚无用例执行结果。")
    for key, label in (("missing", "缺少文件"), ("invalid", "产物异常"), ("unverified", "未验证文件")):
        if state["checks"][key]:
            lines.append(f"- {label} " + "、".join(state["checks"][key]))
    return "\n".join(lines)


def project_records(api, controller, rid, revision):
    review = DeliveryReview(api)
    state = review.read(rid)
    if revision != state["revision"]:
        raise WorkflowError("验收记录或交付版本已变化，请刷新后重新导出。", 409)
    plan = api.store.get_plan_document(state["baseline"]["plan"])
    source = plan.get("phase1_source") or {}
    files = {}
    origin = _requirements(controller, source, state, files)
    run = api.orchestrator.snapshot(rid)
    fields = ("task_id", "goal", "depends_on", "req_refs", "state", "attempt_id", "retry_count",
              "required_test_ids", "error", "blocked_reason")
    tasks = []
    for task in run["tasks"]:
        row = {k: task.get(k) for k in fields}
        row["test_results"] = [{k: case.get(k) for k in ("test_id", "status")}
                               for case in task.get("test_results") or [] if isinstance(case, dict)]
        row["attempts"] = [{k: a.get(k) for k in ("attempt_id", "state", "started_at", "finished_at", "reason")}
                           for a in task["attempts"]]
        tasks.append(row)
    files["执行/任务记录.json"] = {
        "baseline": state["baseline"], "status": run["status"], "mode": state["mode"], "tasks": tasks,
    }
    files["执行/故障与修复.json"] = {"faults": state["faults"], "repairs": _repairs(state)}
    files["验收/测试报告.md"] = _report(state, tasks)
    files["验收/验收记录.json"] = state
    files["交付/MANIFEST.json"] = {"run_id": rid, "version": state["version"],
                                  "delivery_type": state["baseline"]["delivery_type"],
                                  "files": [{"path": k, "sha256": v} for k, v in state["files"].items()]}
    if "DELIVERY.md" in state["files"]:
        notes = api.deliverables_root / rid / "DELIVERY.md"
        if (notes.resolve() != notes or notes.stat().st_size > 2_000_000
                or hashlib.sha256((body := notes.read_bytes())).hexdigest() != state["files"]["DELIVERY.md"]):
            raise WorkflowError("交付说明已变更或过大，请核查后再导出。", 409)
        files["交付/DELIVERY.md"] = body.decode("utf-8-sig", errors="replace")
    files["项目档案.md"] = "\n\n".join(["# 项目档案 · " + rid, origin, "交付版本 " + state["version"],
        "档案记录本次导出时的执行与验收状态。详情见验收目录，未通过的项目仍可导出。",
        "交付清单按本次验收的文件摘要生成。源码包请从成果交付页另行下载。",
        "已附交付说明。" if "DELIVERY.md" in state["files"] else "本次尚无交付说明。"])
    contents = {name: _encode(value) for name, value in files.items()}
    contents["SHA256SUMS.txt"] = "".join(
        f"{hashlib.sha256(body).hexdigest()}  {name}\n" for name, body in contents.items()).encode()
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in contents.items():
            archive.writestr(name, body)
    if review.read(rid)["revision"] != revision:
        raise WorkflowError("导出过程中验收记录或交付版本已变化，请刷新后重试。", 409)
    return output.getvalue()

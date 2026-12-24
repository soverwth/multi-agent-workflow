"""Isolate the B03 storage adapter for immutable, selective reruns."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .delivery_review import EVENT
from .errors import WorkflowError
from workflow_runtime.canonical import plan_input_hash


def fork_run(api, run, child, plan, info, *, link_parent=True):
    if plan.get("input_hash") and plan_input_hash(plan) != plan["input_hash"]:
        raise WorkflowError("计划内容已改变，请重新确认规格。", 409)
    store, orch = api.store, api.orchestrator
    parent = run["run_id"]
    root = api.deliverables_root
    root.mkdir(parents=True, exist_ok=True)
    source = root / parent
    dest = root / child
    origin = {t["task_id"]: t for t in store.list_task_states(parent)}
    now = datetime.now(timezone.utc).isoformat()
    with TemporaryDirectory(dir=root, prefix=".review-") as tmp:
        # Copy, never hard-link. Only reuse files attributed to a successful node.
        if run["execution_mode"] == "runner":
            for key in info["reuse"]:
                for artifact in origin[key]["artifacts"]:
                    name = artifact["path"]
                    if name not in info["previous"]["files"] or (source / name).resolve() != source / name:
                        raise WorkflowError("无法安全复用产物，请重新计算影响范围。", 409)
                    data = (source / name).read_bytes()
                    if hashlib.sha256(data).hexdigest() != artifact["sha256"]:
                        raise WorkflowError("复用文件摘要不符，请刷新后重试。", 409)
                    target = Path(tmp) / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
        # Create both links and inherited state in a single SQLite transaction.
        with store._tx() as db:
            def link(rid, payload):
                db.execute("""INSERT INTO task_run_events
                    (event_id,run_id,sequence,event_type,plan_version,input_snapshot,producer,payload_json,occurred_at)
                    SELECT ?,?,COALESCE(MAX(sequence),0)+1,?,?,?,'B02',?,?
                    FROM task_run_events WHERE run_id=?""",
                    (uuid4().hex, rid, EVENT, run["plan_version"], run["input_snapshot"],
                     json.dumps(payload, ensure_ascii=False), now, rid))

            db.execute("""INSERT INTO task_runs
                (run_id,plan_id,plan_version,project_id,spec_version,contract_version,input_snapshot,
                 status,execution_mode,created_at,updated_at)
                SELECT ?,plan_id,plan_version,project_id,spec_version,contract_version,input_snapshot,
                       'PAUSED',execution_mode,?,? FROM task_runs WHERE run_id=?""", (child, now, now, parent))
            for task in plan["tasks"]:
                key = task["task_id"]
                if key in info["reuse"]:
                    old = origin[key]
                    if old["state"] != "SUCCEEDED":
                        raise WorkflowError("原任务状态已变更，不能复用。", 409)
                    # No fabricated attempt, signature or fresh gate decision.
                    db.execute("""INSERT INTO task_run_tasks
                        (run_id,task_id,state,attempt_id,retry_count,rev,candidate_commit,artifacts_json,
                         evidence_refs_json,result_json)
                        VALUES (?,?,'SUCCEEDED',0,0,0,?,?,?,?)""", (
                            child, key, old["candidate_commit"], json.dumps(old["artifacts"]),
                            json.dumps([f"{parent}/{key}/attempt-{old['attempt_id']}"]),
                            json.dumps({"reused_from": parent})))
                else:
                    db.execute("""INSERT INTO task_run_tasks (run_id,task_id,state,attempt_id,retry_count,rev)
                               VALUES (?,?,'PENDING',0,0,0)""", (child, key))
            link(child, info)
            if link_parent:
                refs = [info["ref"]]
                if info.get("automatic_repair"):
                    refs = []
                    for issue in info["issues"]:
                        refs.append(issue["id"])
                        link(parent, {"action": "feedback", "ref": issue["id"], "issue": issue,
                                      "version": info["previous"]["version"]})
                link(parent, {"action": "child", "ref": info["ref"], "refs": refs, "run_id": child,
                              "version": info["previous"]["version"]})
            Path(tmp).rename(dest)
    meta = api._delivery_meta(parent)
    api._save_delivery_meta(child, {"delivery_type": info["previous"]["baseline"]["delivery_type"],
                                    "project_title": meta.get("project_title"), "interfaces": meta.get("interfaces", [])})
    current = store.get_run(child)
    orch._refresh_dependencies(current, plan, orch._task_map(plan))
    orch.control_run(child, "resume")
    orch._observe_run(current, "REWORK_CREATED", parent=parent, issue_id=info["ref"])

"""Local operator bindings only. Never read commands or a project path from HTTP."""
import json
import os
import re
from pathlib import Path
from .repair_job import ROOT, execute, snapshot, version, digest
from b04.gateway_runner import assert_in_scope
from b03_implementation.repair_state import RepairState


def completed_repair(run, task, job_id):
    """A decision alone cannot unblock dispatch. Require the published, bound job."""
    if not job_id or not (ROOT / "repairs.sqlite").is_file():
        return False
    try:
        job = RepairState(ROOT).read(job_id)
        return (job.get("binding") == run + "/" + task and job["status"] == "PASSED"
                and not job.get("in_flight") and job.get("decision") not in ("pending", "expired", "rejected"))
    except (KeyError, OSError, ValueError):
        return False


def dispatch_registered(request, client=None, *, delivery_root=None):
    run, task=request["run_id"],request["task_id"]
    if not all(re.fullmatch(r"[a-zA-Z0-9_-]+",s) for s in (run,task)):
        return None
    config=ROOT.parent/"repair-bindings"/run/(task+".json")
    expected = request.get("expected_repair_job")
    def blocked(reason):
        return dict(status="BLOCKED",task_id=task,attempt_id=request["attempt_id"],
                    error=reason,execution_mode="runner",simulated=False,repair_job=expected)
    if not config.is_file():
        return blocked("missing repair binding") if expected else None
    try:
        spec=json.loads(config.read_bytes())
        if not all(assert_in_scope(p,request["write_scope"]) for p in spec["editable"]):
            return blocked("repair outside task scope")
        artifacts = spec.get("delivery_files", spec["editable"])
        if (not isinstance(artifacts, list) or not set(spec["editable"]) <= set(artifacts)
                or any(not assert_in_scope(p, request["write_scope"]) for p in artifacts)):
            return blocked("repair artifacts outside task scope")
        suite = os.environ.get("B06_EVIDENCE_SUITE", "").strip()
        signed = spec.get("require_signed_evidence") is True
        if signed:
            from b04.evidence_bridge import load_key
            if not suite or not load_key() or not delivery_root:
                return blocked("environment missing signed evidence configuration")
            if (config.parent / spec["project"]).resolve() != Path(delivery_root).resolve() / run:
                return blocked("repair outside delivery scope")
        cases=spec["case_ids"]
        if set(cases)!=set(request["required_test_ids"]) or not set(cases.values())<={"test","accept"}:
            return blocked("unmapped test ids")
        if spec["plan_version"]!=request["plan_version"]:
            return blocked("stale operator binding")
        if expected:
            if not completed_repair(run, task, expected):
                return blocked("repair not published")
            job = RepairState(ROOT).read(expected)
            if job["profile"] != digest(config.read_bytes()) or Path(job["config_path"]).resolve() != config.resolve():
                return blocked("stale operator binding")
        else:
            job=execute(config,model_client=client,binding=run+"/"+task,limits=(request["timeout"],request["retry_budget"]),allow_model=spec.get("allow_model") is True)
        if job["status"]!="PASSED":
            result=blocked(job["id"]+" "+job["status"]+" "+job["events"][-1].get("log",""))
            if job.get("fault"):
                result["fault"]=job["fault"]
            result["repair_job"] = job["id"]
            result["evidence_refs"]=[job["id"]]
            return result
        data=snapshot(Path(job["project"]))
        if version(data)!=job["version"]:
            return blocked("changed since acceptance")
        evidence={e["stage"]:e for e in job["events"] if e["version"]==job["version"]}
        if not evidence["verdict"]["passed"] or any(evidence[k]["code"]!=0 for k in ("test","accept")):
            return blocked("missing test evidence")
        logs=[dict(name=k,sha256=digest(evidence[k]["log"].encode())) for k in ("test","accept")]
        output = dict(execution_mode="runner",simulated=False,status="SUCCEEDED",repair_job=job["id"],task_id=task,
                    attempt_id=request["attempt_id"],candidate_commit=job["version"][:40],
                    artifacts=[dict(path=p,sha256=digest(data[p]),bytes=len(data[p]),kind="file")
                               for p in artifacts],logs=logs,evidence_refs=[job["id"]],
                    test_results=[dict(test_id=k,status="PASS",log_ref=v) for k,v in cases.items()])
        if signed:
            from b04.evidence_bridge import build_evidence, evidence_context
            output["evidence"] = build_evidence(
                artifact_root=Path(job["project"]), deliverables_root=Path(delivery_root),
                context=evidence_context(request, task, request["attempt_id"], output["candidate_commit"]),
                suite_path=suite, required_test_ids=request["required_test_ids"], required_artifacts=artifacts)
            if not output["evidence"]:
                return blocked("required signed evidence unavailable")
        return output
    except Exception as exc:
        return blocked("repair: "+str(exc))

"""Offline bridges between B02, B03, B04 and the operator-owned repair store."""
import json
from pathlib import Path
from unittest.mock import patch

from test_task_orchestrator import (OrchestratorTestCase, make_plan, make_task, execution_result,
                                    TaskOrchestrationError)
from backend.task_api import _ensure_blocks_on_path
_ensure_blocks_on_path()
from backend import repair_binding as bridge


class RepairIntegration(OrchestratorTestCase):
    def test_ambiguous_result_is_never_retried(self):
        def executor(request):
            return dict(status="FAILED", error="MODEL_API_TIMEOUT: timeout", send_state="unknown",
                        task_id=request["task_id"], attempt_id=request["attempt_id"])
        o, run = self.loaded_run([make_task(retry_budget=3)], executor=executor)
        rid = run["run_id"]
        o.run(rid)
        node = self.build().snapshot(rid)["tasks"][0]
        self.assertEqual(("BLOCKED", 1, False), (node["state"], node["attempt_id"], node["can_recover"]))
        self.assertEqual("RESULT_UNKNOWN", node["attempts"][0]["fault"]["code"])
        with self.assertRaises(TaskOrchestrationError):
            o.recover_technical_failure(rid, "T01")

    def test_unsent_keeps_original_evidence_and_budget(self):
        def executor(req):
            if req["attempt_id"] == 1:
                return dict(status="FAILED", error="connection refused", send_state="unsent",
                            task_id=req["task_id"], attempt_id=1)
            return execution_result(req)
        o, run = self.loaded_run([make_task(retry_budget=1)], executor=executor)
        node = o.run(run["run_id"])["run"]["tasks"][0]
        self.assertEqual("SUCCEEDED", node["state"])
        first, final = node["attempts"]
        self.assertEqual(("NOT_SENT", 1), (first["fault"]["code"], first["retry_budget"]))
        self.assertIsNone(final["fault"])
        events = self.store.list_run_events(run["run_id"], event_type="TASK_REJECTED")
        self.assertEqual(first["fault"], events[0]["payload"]["fault"])

    def test_recovery_only_consumes_a_published_bound_repair(self):
        root = Path(self._temp.name)
        store = bridge.RepairState(root / "repairs")
        job = dict(id="b"*32, rev=0, status="APPROVAL", binding="TASK-RUN-TEST/T01", decision="pending")
        store.save(job)
        calls = []

        def executor(req):
            calls.append(req)
            if len(calls) == 1:
                return dict(status="BLOCKED", task_id="T01", attempt_id=1, error="approval required",
                            repair_job=job["id"], evidence_refs=[job["id"]])
            return execution_result(req)
        o = self.build(executor=executor)
        tasks = [make_task(retry_budget=2), make_task("T02", depends_on=("T01",))]
        pid = o.load_plan(make_plan(tasks))["plan_id"]
        rid = o.create_run(pid, run_id="TASK-RUN-TEST", execution_mode="runner")["run_id"]
        with patch.object(bridge, "ROOT", root/"repairs"):
            o.run(rid)
            self.assertEqual(len(calls), 1)
            for status, decision, binding in [
                ("APPROVAL", "pending", rid+"/T01"), ("BLOCKED", "expired", rid+"/T01"),
                ("BLOCKED", "rejected", rid+"/T01"), ("RUNNING", "approved", rid+"/T01"),
                ("PASSED", "approved", rid+"/T02"),
            ]:
                job.update(status=status, decision=decision, binding=binding)
                store.save(job)
                self.assertFalse(o.snapshot(rid)["tasks"][0]["can_recover"])
                with self.assertRaises(TaskOrchestrationError):
                    o.recover_technical_failure(rid, "T01")
            job.update(binding=rid+"/T01")
            store.save(job)
            self.assertTrue(o.snapshot(rid)["tasks"][0]["can_recover"])
            self.assertEqual(["T02"], o.recover_technical_failure(rid, "T01")["resumed_downstream"])
            self.assertEqual("SUCCEEDED", o.run(rid)["run"]["status"])
            self.assertEqual(calls[1]["expected_repair_job"], job["id"])
            self.assertNotIn("expected_repair_job", calls[2])
            self.assertEqual("APPROVAL_REQUIRED", o.snapshot(rid)["tasks"][0]["attempts"][0]["fault"]["code"])

    def test_no_reexecution_if_binding_or_source_changed(self):
        root = Path(self._temp.name)
        project = root / "project"
        project.mkdir()
        src = project / "app.py"
        src.write_bytes(b"pass\n")
        cfg = root / "repair-bindings" / "TASK-RUN-TEST" / "T01.json"
        cfg.parent.mkdir(parents=True)
        profile = dict(editable=["app.py"], case_ids={"TC-1":"test"}, plan_version="v1")
        cfg.write_text(json.dumps(profile))
        store = bridge.RepairState(root/"repairs")
        job = dict(id="a"*32, rev=0, status="PASSED", binding="TASK-RUN-TEST/T01", decision="approved",
                   profile=bridge.digest(cfg.read_bytes()), project=str(project), config_path=str(cfg),
                   version=bridge.version(bridge.snapshot(project)))
        job["events"] = [dict(version=job["version"], stage=stage, code=0, log="ok", passed=True)
                         for stage in ("verdict", "test", "accept")]
        store.save(job)
        req = dict(run_id="TASK-RUN-TEST", task_id="T01", attempt_id=2, expected_repair_job=job["id"],
                   plan_version="v1", write_scope=["app.py"], required_test_ids=["TC-1"])
        with patch.object(bridge, "ROOT", root/"repairs"), patch.object(bridge, "execute") as execute:
            self.assertEqual("SUCCEEDED", bridge.dispatch_registered(req)["status"])
            src.write_bytes(b"changed")
            self.assertEqual("BLOCKED", bridge.dispatch_registered(req)["status"])
            cfg.write_text(json.dumps(dict(profile, allow_model=True)))
            self.assertIn("stale", bridge.dispatch_registered(req)["error"])
            cfg.unlink()
            self.assertEqual("BLOCKED", bridge.dispatch_registered(req)["status"])
            execute.assert_not_called()

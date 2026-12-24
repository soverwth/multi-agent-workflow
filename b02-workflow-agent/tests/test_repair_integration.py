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
    def test_delivery_timeout_requires_confirmation_and_resumes_only_unfinished_stages(self):
        from backend.llm import LLMConfig, OpenAICompatibleClient, DeadlineExceeded
        from backend.task_api import TaskApi
        from b04.gateway_runner import ModelFileRunner

        root = Path(self._temp.name) / "out"
        client = OpenAICompatibleClient(LLMConfig(
            base_url="https://example.test", model="fixture", api_key="test", enabled=True))
        client.configure(timeout_seconds=900)
        self.assertEqual(client.config.timeout_seconds, 900)
        runner = ModelFileRunner(client, deliverables_root=root,
                                 on_progress=lambda *args: orch.record_progress(*args))
        orch = self.build(executor=runner)
        api = TaskApi(self.db_path, orchestrator=orch, deliverables_root=root)
        client.set_model_call_recorder(api.observation.record_model_call)
        tasks = [make_task(write_scope=["src/a.py"]),
                 make_task("T02", depends_on=("T01",), delivery_type="full-web-project", retry_budget=2,
                           write_scope=["backend/**", "frontend/**", "README.md"])]
        plan = orch.load_plan(make_plan(tasks))
        rid = orch.create_run(plan["plan_id"], execution_mode="runner")["run_id"]
        stages = []

        def respond(request, timeout, on_headers):
            body = json.loads(request.data)
            task = json.loads(body["messages"][-1]["content"])["task"]
            stage = task.get("delivery_stage", "upstream")
            stages.append(stage)
            if stage == "frontend" and stages.count(stage) == 1:
                raise DeadlineExceeded("timeout")
            files = {"upstream": {"src/a.py": "x=1"}, "backend": {"backend/app.py": "x=2"},
                     "frontend": {"frontend/index.html": "<html><head></head><body>OK</body></html>"},
                     "verification": {"README.md": "start"}}
            checks = [{"test_id": "TC-1", "target": "src/a.py", "contains": ["x=1"]}]
            if stage == "verification":
                checks = [{"test_id": "TC-1", "target": "frontend/index.html", "contains": ["OK"]}]
            data = {"files": files[stage], "checks": checks if task["required_test_ids"] else []}
            return {"choices": [{"message": {"content": json.dumps(data)}}]}

        with patch.object(client, "_request_with_deadline", side_effect=respond):
            node = orch.run(rid)["run"]["tasks"][-1]
            self.assertTrue(node["can_reconcile_timeout"], node)
            self.assertFalse((root / rid / "backend").exists())
            self.assertEqual(stages, ["upstream", "backend", "frontend"])
            for payload in ({}, {"confirmed_timeout_attempt": 2}):
                with self.assertRaises(TaskOrchestrationError):
                    api.recover(rid, {"task_id": "T02", **payload})
            confirmation = {"task_id": "T02", "confirmed_timeout_attempt": 1}
            source = root / rid / "src/a.py"
            source.write_bytes(b"x=3")
            with self.assertRaisesRegex(TaskOrchestrationError, "上游"):
                api.recover(rid, confirmation)
            source.write_bytes(b"x=1")
            existing = root / rid / "README.md"
            existing.write_bytes(b"operator")
            with self.assertRaisesRegex(TaskOrchestrationError, "已有文件"):
                api.recover(rid, confirmation)
            existing.unlink()
            api.recover(rid, confirmation)
            with self.assertRaises(TaskOrchestrationError):
                api.recover(rid, confirmation)
            final = orch.run(rid)["run"]
            self.assertEqual(final["status"], "SUCCEEDED", final["tasks"][-1])
            self.assertEqual(final["tasks"][-1]["attempts"][0]["state"], "BLOCKED")
            self.assertEqual(stages, ["upstream", "backend", "frontend", "frontend", "verification"])
            self.assertEqual(existing.read_bytes(), b"start")
            self.assertFalse(list((root / ".runtime").rglob("*.json")))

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

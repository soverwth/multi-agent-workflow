from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend import automatic_acceptance as auto
from backend.delivery_review import DeliveryReview, inventory
from backend.errors import WorkflowError
from backend.fullstack_scaffold import build_fullstack_scaffold, write_scaffold
from test_delivery import DeliveryHttpFixture, RequestHandler
from test_task_orchestrator import make_plan, make_task, execution_result, accepting_reviewer


class AutomaticEvidenceTests(unittest.TestCase):
    def test_design_mapping_needs_verified_cases_and_final_artifacts(self):
        req = {"id": "R", "tasks": ["T1"]}
        design = [{"design_id": "D", "req_refs": ["R"], "test_refs": ["TC"]}]
        files = {"index.html": "hash"}
        task = {"task_id": "T1", "state": "SUCCEEDED", "required_test_ids": ["TC"],
                "test_results": [{"test_id": "TC", "status": "PASS"}], "design_refs": ["D"],
                "artifacts": [{"path": "index.html", "sha256": "hash"}]}

        def proof(signed=True):
            return auto.signed_tests(req, design, [task], {"T1"} if signed else set(), files, set(files))

        self.assertIn("TC", proof())
        self.assertIsNone(proof(False))
        task["test_results"][0]["status"] = "FAIL"
        self.assertIsNone(proof())
        task["test_results"][0]["status"] = "PASS"
        files["app.js"] = "extra"
        self.assertIsNone(proof())
        del files["app.js"]
        design[0]["test_refs"].append("TC-UNTESTED")
        self.assertIsNone(proof())

    def test_page_presence_and_simulations_are_not_behavior_evidence(self):
        req = {"tasks": ["T1"], "criteria": ["点击查询后有结果"]}
        for eligible, proof in [(False, "TC"), (True, None)]:
            status, _ = auto.assess(req, [{"status": "pass"}], eligible=eligible, signed_proof=proof, probe=None)
            self.assertEqual(status, "pending")
        self.assertEqual(auto.assess(req, [{"status": "fail"}], eligible=True,
                                     signed_proof="TC", probe=None)[0], "fail")

    def test_static_hints_on_unbound_buttons_only(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "index.html"
            for tag, expected in [('<button id="query">提交查询</button>', 1),
                                  ('<button onclick="submit()">提交查询</button>', 0),
                                  ('<button>提交查询</button><script src="app.js"></script>', 0)]:
                path.write_text(tag, encoding="utf8")
                self.assertEqual(len(auto.page_hints(path.parent, inventory(path.parent), path.name)), expected)


class AutoAcceptanceHttpTests(DeliveryHttpFixture):
    def setUp(self):
        self.api = RequestHandler.service.task_api
        self.review = DeliveryReview(self.api)
        orch = self.api.orchestrator
        files = build_fullstack_scaffold("本机核验")
        spec = {"requirements": [{"req_id": "R1", "acceptance": ["输入标题提交后，新任务出现在列表中"]}]}
        plan = make_plan([make_task(outputs=list(files), write_scope=list(files))],
                         plan_version="PLAN-" + self._testMethodName + "-v1.0",
                         delivery_type="full-web-project", source_spec=spec)
        self.rid = orch.create_run(orch.load_plan(plan)["plan_id"], execution_mode="runner")["run_id"]
        self.root = self.deliverables / self.rid

        def execute(request):
            write_scaffold(self.root, files)
            artifacts = [{"path": name, "kind": "file", "sha256": h, "bytes": (self.root / name).stat().st_size}
                         for name, h in inventory(self.root).items()]
            return execution_result(request, simulated=False, execution_mode="runner", artifacts=artifacts)

        with patch.object(orch, "executor", execute), patch.object(orch, "reviewer", accepting_reviewer):
            orch.run(self.rid)
        self.initial = self.review.read(self.rid)
        self.assertTrue(self.initial["automatic"]["needs_probe"])

    def post(self, state, action="auto", **body):
        return self.review.change(self.rid, {"action": action, "revision": state["revision"], **body})["review"]

    def test_auto_pass_is_bound_to_version_and_does_not_clear_manual_failure(self):
        with patch.object(auto, "probe_template", return_value=("pass", "浏览器验收通过")):
            state = self.post(self.initial)
            self.assertEqual(state["result"], "reviewed")
            self.assertEqual(state["automatic"]["passed"], ["R1"])
            self.assertFalse(state["automatic"]["needs_probe"])
            self.assertEqual(self.review.read(self.rid)["timeline"], state["timeline"])
            with self.assertRaises(WorkflowError):
                self.post(self.initial)
            state = self.post(state, "review", req="R1", verdict="fail", evidence="人工发现问题")
            self.assertEqual(self.post(state)["result"], "failed")
        (self.root / "frontend/app.js").write_text("changed")
        changed = self.review.read(self.rid)
        self.assertFalse(changed["automatic"]["can_probe"])
        self.assertEqual(changed["automatic"]["passed"], [])
        self.assertEqual(changed["result"], "failed")

    def test_timeout_and_failed_probe_do_not_pass(self):
        with patch.object(auto, "probe_template", return_value=("pending", "环境不可用")):
            state = self.post(self.initial, verdict="pass")
            self.assertEqual(state["result"], "pending")
        with patch.object(auto, "probe_template", return_value=("fail", "失败")):
            failed = self.post(state)
            self.assertEqual(failed["result"], "failed")
            with self.assertRaises(WorkflowError):
                self.post(failed, "review", req="R1", verdict="pass", evidence="覆盖失败")

    def test_change_while_running_discards_probe(self):
        def changed(_, criteria):
            (self.root / "frontend/index.html").write_text("changed")
            return "pass", "过期证据"

        with patch.object(auto, "probe_template", side_effect=changed), self.assertRaises(WorkflowError):
            self.post(self.initial)
        self.assertEqual(self.review.read(self.rid)["timeline"], [])

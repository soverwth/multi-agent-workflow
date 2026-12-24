"""Exercise the real B02 -> B04 -> gate -> fork -> retest path without any provider calls."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from backend.delivery_review import DeliveryReview
from backend.errors import WorkflowError
from backend.requirement_cases import binding, verdict, check_trace
from backend.task_api import TaskApi
from test_task_orchestrator import make_task, make_plan


class RequirementLoopTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        self.prompts = prompts = []
        self.fixed = True

        class Provider:
            def enabled(self):
                return True

            def complete_json(_, **params):
                task = json.loads(params["user"])["task"]
                prompts.append(task)
                label = "开始" if "rework" in task and self.fixed else "重新开始"
                return {"files": {"index.html": "<html><head></head><body><button>" + label +
                                  "</button><p>demo</p></body></html>"},
                        "checks": [{"test_id": "TC-1", "target": "index.html", "contains": ["button"]}]}

        self.api = TaskApi(root / "runs.db", llm_client=Provider(), deliverables_root=root / "out")
        self.review = DeliveryReview(self.api)
        specs = [{"req_id": "R1", "title": "开始", "acceptance": ["按钮名是开始"]},
                 {"req_id": "R2", "title": "说明", "acceptance": ["有 demo 说明"]}]
        plan = make_plan([make_task(req_refs=["R1", "R2"], write_scope=["index.html"], outputs=["index.html"])],
                         delivery_type="single-page", source_spec={"requirements": specs})
        pid = self.api.orchestrator.load_plan(plan)["plan_id"]
        self.rid = self.api.orchestrator.create_run(pid, execution_mode="runner")["run_id"]
        self.suite = root / "suite.json"
        self.enterContext(patch.dict(os.environ, {"WF_ACCEPTANCE_SUITE": str(self.suite),
                                                  "B06_EVIDENCE_SUITE": "", "B06_EVIDENCE_KEY": ""}))
        self.api.run(self.rid, {})
        rows = []
        for r in self.review.read(self.rid)["requirements"]:
            rows.append(dict(id="CHECK-" + r["id"], req=r["id"], binding=binding(r), covers=[1],
                             expected=r["criteria"][0], file="index.html", script="check.py"))
        self.suite.write_text(json.dumps({"cases": rows}), "utf8")
        (root / "check.py").write_text("from pathlib import Path\npage=Path('index.html').read_text()\n"
            "assert ('<button>开始</button>' if case_id=='CHECK-R1' else '<p>demo</p>') in page\n", "utf8")

    def act(self, state, action, **params):
        return self.review.change(self.rid, {"revision": state["revision"], "action": action, **params})

    def verify(self, expected):
        initial = self.review.read(self.rid)
        self.assertEqual(initial["result"], "pending")
        state = self.act(initial, "auto")["review"]
        self.assertEqual(state["checks"]["failed"], ["R1"], state["requirements"])
        self.assertEqual(state["automatic"]["passed"], ["R2"])
        self.assertEqual(state["repair"]["redo"], ["T01"])
        with self.assertRaises(WorkflowError):
            self.act(state, "repair_auto", max_rounds=2)
        rid = self.act(state, "repair_auto", max_rounds=1)["child"]
        with self.assertRaises(WorkflowError):
            self.act(state, "repair_auto", max_rounds=1)
        for _ in range(600):
            result = self.review.read(rid)
            if not result["repair"]["active"]:
                break
            time.sleep(.05)
        self.assertFalse(result["repair"]["active"])
        self.assertEqual(result["result"], expected, result["repair"])
        self.assertFalse(result["repair"]["enabled"])
        self.assertEqual(bool(result["issues"][0].get("closed")), expected == "reviewed")
        self.assertEqual(len(self.prompts), 2)
        self.assertEqual(self.prompts[1]["rework"]["defects"][0]["case"], "CHECK-R1")
        self.assertEqual(self.review.read(self.rid)["result"], "failed")
        self.assertIn("重新开始", (self.root/"out"/self.rid/"index.html").read_text("utf8"))
        return result

    @unittest.skipUnless(os.getenv("B06_DOCKER_IMAGE"), "requires pinned B06 Docker appliance")
    def test_docker_real_fork_retest(self):
        self.verify("reviewed")

    def fake(self, root, files, tests, requirements=None):
        return [dict(t, status=("fail" if t["req"] == "R1" and
                 ("重新开始" in (root / "index.html").read_text("utf8")) else "pass"), actual="test")
                for t in tests]

    def test_bounded_success_and_stale_suite(self):
        with patch("backend.requirement_cases.run_independent", self.fake):
            result = self.verify("reviewed")
        (self.root/"check.py").write_text("assert False", "utf8")
        self.assertEqual(self.review.read(result["run_id"])["result"], "pending")

    def test_failed_retest_never_repeats(self):
        self.fixed = False
        with patch("backend.requirement_cases.run_independent", self.fake):
            self.verify("failed")

    def test_incomplete_evidence_and_environment(self):
        self.assertEqual(verdict({"criteria":["a","b"]}, [{"status":"pass","covers":[1]}])[0], "pending")
        with patch.dict(os.environ, {"B06_DOCKER_IMAGE":"", "B04_TEST_DOCKER_IMAGE":""}):
            state = self.act(self.review.read(self.rid), "auto")["review"]
        self.assertEqual(state["checks"]["pending"], ["R1","R2"])
        self.assertFalse(state["repair"]["enabled"])
        self.assertEqual(len(self.prompts), 1)

    def test_report_needs_measured_outcomes_for_all_requirements(self):
        reqs = [{"id": "R1"}, {"id": "R2"}]
        item = dict(id="TC1", req="R1", status="pass", file="backend/app.py", covers=[1],
                    expected="POST /api/tasks 200 后回读", actual="实测 200", seconds=1.2)
        failed = dict(item, id="TC2", req="R2", status="fail", actual="得到 409")
        self.assertEqual(check_trace([item], reqs)[0], "pending")
        self.assertEqual(check_trace([item, dict(failed, status="pending")], reqs)[0], "pending")
        self.assertEqual(check_trace([item, dict(failed, actual="")], reqs)[0], "pending")
        self.assertEqual(check_trace([item, failed], reqs)[0], "pass")

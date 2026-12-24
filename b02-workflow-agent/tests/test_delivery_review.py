import hashlib
from unittest.mock import patch

from test_delivery import DeliveryHttpFixture, RequestHandler
from test_task_orchestrator import make_plan, make_task, execution_result, accepting_reviewer
from backend.delivery_review import DeliveryReview


class DeliveryReviewTests(DeliveryHttpFixture):
    def setUp(self):
        self.api = RequestHandler.service.task_api
        self.o = self.api.orchestrator
        self.review = DeliveryReview(self.api)
        self.calls = []
        tasks = [make_task("T01"), make_task("T02"), make_task("T03", depends_on=("T01", "T02")),
                 make_task("T04", depends_on=("T03",), write_scope=["index.html"])]
        plan = make_plan(tasks, plan_version="PLAN-" + self._testMethodName + "-v1.0",
                         delivery_type="single-page",
                         source_spec={"requirements": [{"req_id": "R1", "title": "开始前保持静止",
                                                         "acceptance": ["点击开始按钮后才运行"]}]})
        self.plan_id = self.o.load_plan(plan)["plan_id"]
        self.rid = self.o.create_run(self.plan_id, execution_mode="runner")["run_id"]

        def execute(request):
            self.calls.append(request)
            tid = request["task_id"]
            path = "index.html" if tid == "T04" else f"src/generated/{tid}.txt"
            html = "<button>开始</button>" if "rework" in request else "<button>重新开始</button>"
            content = html if tid == "T04" else tid
            target = self.deliverables / request["run_id"] / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            return execution_result(request, simulated=False, execution_mode="runner", artifacts=[{"path": path, "bytes": len(content.encode()),
                "kind": "file", "sha256": hashlib.sha256(content.encode()).hexdigest()}])

        for attr, fn in (("executor", execute), ("reviewer", accepting_reviewer)):
            patcher = patch.object(self.o, attr, fn)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.o.run(self.rid)
        self.state = self.review.read(self.rid)
        self.assertEqual(self.state["status"], "SUCCEEDED")
        self.assertEqual(self.state["result"], "pending")

    def post(self, action, code=200, **args):
        body = {"revision": self.state["revision"], "action": action, **args}
        status, data = self.json_call("POST", f"/api/task-runs/{self.rid}/acceptance", body)
        self.assertEqual(status, code, data.get("error"))
        self.state = data.get("review", self.state)
        return data

    def issue(self, kind="ui"):
        self.post("feedback", req="R1", kind=kind, actual="只能重新开始", steps="打开页面",
                  expected="有开始按钮", targets=["T01"])
        return self.state["issues"][-1]["id"]

    def test_targeted_fork_regression_and_evidence(self):
        self.post("rule", req="R1", kind="button", value="开始")
        self.assertEqual(self.state["result"], "failed")
        self.post("review", 409, req="R1", verdict="pass", evidence="无效覆盖")
        ref = self.issue()
        scope = self.post("impact", ref=ref)["impact"]
        self.assertEqual(scope["redo"], ["T01", "T03", "T04"])
        self.assertEqual(scope["reuse"], ["T02"])
        self.post("fork", 409, ref=ref, token="old")
        child = self.post("fork", ref=ref, token=scope["token"])["child"]
        self.post("fork", 409, ref=ref, token=scope["token"])
        self.assertEqual(len(self.calls), 4)
        self.assertTrue((self.deliverables / child / "src/generated/T02.txt").is_file())
        self.assertFalse((self.deliverables / child / "index.html").exists())
        initial = self.o.replay(child)
        self.assertTrue(initial["consistent"], initial["mismatches"])
        self.assertEqual(initial["replayed_states"]["T02"], "SUCCEEDED")
        self.assertNotEqual(initial["replayed_states"]["T01"], "SUCCEEDED")
        self.o.run(child)
        self.assertTrue(self.o.replay(child)["consistent"])
        self.assertTrue(self.o.replay(self.rid)["consistent"])
        self.assertEqual([c["task_id"] for c in self.calls[4:]], ["T01", "T03", "T04"])
        self.assertEqual(self.calls[-1]["rework"]["issue"]["id"], ref)
        self.assertEqual(self.review.read(self.rid)["result"], "failed")
        self.rid = child
        self.state = DeliveryReview(self.api).read(child)
        self.assertEqual(self.state["rules"][0]["status"], "pass")
        self.assertEqual(self.state["comparisons"][0]["files"][0]["path"], "index.html")
        self.post("resolve", 409, ref=ref, evidence="未复验")
        self.post("review", req="R1", verdict="pass", evidence="离线测试夹具复核")
        self.post("resolve", ref=ref, evidence="对照新版本复核完成")
        self.assertEqual(self.state["result"], "reviewed")
        self.assertEqual(self.state["tasks"][1]["attempt"], 0)
        self.assertEqual(self.state["tasks"][1]["gate"], None)

    def test_drift_and_stale_revision(self):
        self.post("rule", req="R1", kind="excludes", value="批改")
        self.post("review", req="R1", verdict="pass", evidence="仅演练")
        self.post("checkpoint")
        (self.deliverables / self.rid / "index.html").write_text("批改", encoding="utf-8")
        self.post("checkpoint", 409)
        self.state = self.review.read(self.rid)
        self.assertEqual(self.state["checks"]["invalid"], ["T04"])
        self.assertIn("R1", self.state["comparisons"][0]["regressions"])
        self.assertEqual(self.state["requirements"][0]["evidence"], "")

    def test_changed_ancestor_cannot_be_reused(self):
        ref = self.issue()
        (self.deliverables / self.rid / "src/generated/T02.txt").unlink()
        self.state = self.review.read(self.rid)
        self.assertEqual(self.post("impact", ref=ref)["impact"]["reuse"], [])

    def test_sensitive_or_scope_change(self):
        self.post("rule", 400, req="R1", kind="button", value="sk-" + "q2w4"*6)
        for kind in ("requirement", "permission"):
            self.post("impact", 409, ref=self.issue(kind))

    def test_no_silent_acceptance(self):
        self.post("review", req="R1", verdict="fail", evidence="未按需求等待开始")
        self.assertEqual(self.state["result"], "failed")
        self.post("review", 400, req="R1", verdict="pass", evidence=" ")
        self.post("review", 400, req="MISSING", verdict="pass", evidence="不属于该运行")

class RunnerBoundaryTests(DeliveryHttpFixture):
    def test_real_gateway_repair_keeps_controls_and_replays_original_check(self):
        """Use the real B04 gateway and B06 gate with an offline model double."""
        import json
        from backend.task_api import TaskApi

        requests = []

        class LocalModel:
            def enabled(self):
                return True

            def complete_json(self, **kwargs):
                req = json.loads(kwargs["user"])["task"]
                requests.append(req)
                label = "开始" if "rework" in req else "重新开始"
                return {"files": {"index.html": f"<html><head></head><body><button>{label}</button></body></html>"},
                        "checks": [{"test_id": "TC-1", "target": "index.html", "contains": ["button"]}]}

        root = self.deliverables.parent
        api = TaskApi(root / "integration.db", llm_client=LocalModel(), deliverables_root=root / "out")
        plan = make_plan([make_task(write_scope=["index.html"], outputs=["index.html"])],
                         delivery_type="single-page", source_spec={"requirements": [
                             {"req_id": "R1", "title": "等待操作", "acceptance": ["页面有「开始」按钮"]}]})
        pid = api.orchestrator.load_plan(plan)["plan_id"]
        rid = api.orchestrator.create_run(pid, execution_mode="runner")["run_id"]
        review = DeliveryReview(api)

        def act(action, **kw):
            return review.change(rid, {"revision": review.read(rid)["revision"], "action": action, **kw})

        with patch.dict("os.environ", {"B06_EVIDENCE_SUITE": "", "B06_EVIDENCE_KEY": ""}):
            run = api.run(rid, {})["run"]
            self.assertEqual(run["status"], "SUCCEEDED", run["tasks"][0]["error"])
            before = review.read(rid)
            self.assertEqual(before["result"], "failed")
            self.assertEqual(before["rules"][0]["source"], "spec")
            issue = act("feedback", req="R1", targets=["T01"], kind="ui", steps="打开页面",
                        actual="按钮名称错误", expected="显示开始")["review"]["issues"][0]
            scope = act("impact", ref=issue["id"])["impact"]
            child = act("fork", ref=issue["id"], token=scope["token"])["child"]
            self.assertEqual(api.run(child, {})["run"]["status"], "SUCCEEDED")
            self.assertEqual(review.read(child)["rules"][0]["status"], "pass")
            self.assertEqual(review.read(child)["result"], "pending")
            self.assertEqual(review.read(rid)["result"], "failed")
            self.assertEqual(requests[1]["rework"]["issue"]["actual"], "按钮名称错误")
            for field in ("required_test_ids", "acceptance", "write_scope", "input_snapshot"):
                self.assertEqual(requests[0][field], requests[1][field])

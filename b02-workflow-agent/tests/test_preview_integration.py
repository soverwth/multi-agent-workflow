"""Local cross-branch integration tests. No external model or original project data."""
import json
import urllib.request
from unittest.mock import patch

from test_delivery import DeliveryHttpFixture, free_port
from backend.adapters import ROLES
from backend.app import RequestHandler


class PreviewIntegrationTests(DeliveryHttpFixture):
    def test_issue_resolution_keeps_final_review_checkpoint(self):
        controller = RequestHandler.service.controller
        run = controller.create_run("构建校园失物招领平台", max_rounds=1)
        rid = run["run_id"]
        stopped = controller.run_until_control_point(rid)
        self.assertEqual(stopped["status"], "STOPPED")
        self.assertEqual(stopped["round"], 1)
        self.assertEqual(controller.run_until_control_point(rid)["events"], stopped["events"])
        status, result = self.json_call("POST", f"/api/runs/{rid}/issues/continue", {
            "resume_only": True, "expected_event_id": stopped["events"][-1]["event_id"],
            "issues": [{"issue_id": item["issue_id"], "action": "accept",
                        "resolution": "接受本期取舍，后续使用真实数据复验。"}
                       for item in stopped["blackboard"]["discussion_issues"]],
        })
        self.assertEqual(status, 200, result)
        self.assertEqual(result["run"]["stage"], "PROPOSAL_REVIEW")
        self.assertFalse(result["run"]["blackboard"].get("r1"))

    def test_delivery_selection_reaches_runner_from_one_confirmed_discussion(self):
        service = RequestHandler.service
        api = service.task_api
        controller = service.controller
        discussion = controller.create_run("制作个人任务管理系统")
        rid = discussion["run_id"]
        controller.run_until_control_point(rid)
        controller.confirm_requirements(rid, list(ROLES))
        plans = set()
        for kind in ("exe", "single-page", "full-web-project"):
            status, result = self.json_call("POST", "/api/task-runs/from-discussion", {
                "discussion_run_id": rid, "delivery_type": kind,
            })
            self.assertEqual(status, 201, result)
            run = result["run"]
            plan = api.store.get_plan_document(run["plan_id"])
            plans.add(run["plan_id"])
            task = plan["tasks"][-1]
            self.assertEqual(kind, plan["delivery_type"])
            self.assertEqual(kind == "exe", "application.exe" in task["write_scope"])
            self.assertEqual(kind == "full-web-project", "backend/**" in task["write_scope"])
            with patch.object(api._llm_client, "enabled", return_value=True), \
                    patch("b04.windows_package.windows_compiler") as compiler:
                generated = api.create_program_run(run["run_id"])["run"]
                self.assertEqual(kind == "exe", compiler.called)
            self.assertEqual(api.get_run(generated["run_id"])["run"]["delivery_type"], kind)
            request = api.orchestrator.build_execution_request(generated, task, 1)
            self.assertEqual(request.get("delivery_type", "single-page"), kind)
            if kind == "full-web-project":
                status, _ = self.json_call("POST", "/api/delivery/" + generated["run_id"] + "/scaffold", {})
                self.assertEqual(status, 409)
        self.assertEqual(len(plans), 3)

    def test_builtin_web_project_refresh_and_restart(self):
        rid = "TASK-RUN-PREVIEW-INTEGRATION"
        self._create_full_web_run(rid)
        status, result = self.json_call("POST", "/api/delivery/" + rid + "/scaffold", {})
        self.assertEqual(status, 201, result)
        data = {"run_id": rid, "port": free_port()}
        status, result = self.json_call("POST", "/api/runtime/start", data)
        self.assertEqual(status, 201, result)
        base = "http://127.0.0.1:" + str(data["port"])
        data["owner_token"] = result["process"]["owner_token"]

        def fetch(path, method="GET", body=None):
            request = urllib.request.Request(base + path, method=method,
                data=json.dumps(body).encode() if body else None,
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.read().decode()

        try:
            item = json.loads(fetch("/api/tasks", "POST", {"title": "First", "priority": "high"}))
            path = "/api/tasks/" + str(item["id"])
            fetch(path, "PUT", {"title": "Edited", "status": "doing", "priority": "medium"})
            self.assertIn("Edited", fetch("/api/tasks?status=doing&priority=medium"))
            page = self.deliverables / rid / "frontend" / "index.html"
            self.assertNotIn("integration-marker", fetch("/"))
            page.write_text(page.read_text(encoding="utf-8") + "<!-- integration-marker -->", encoding="utf-8")
            self.assertIn("integration-marker", fetch("/"))
            status, restarted = self.json_call("POST", "/api/runtime/restart", data)
            self.assertEqual(status, 200, restarted)
            data["owner_token"] = restarted["process"]["owner_token"]
            self.assertNotEqual(result["process"]["pid"], restarted["process"]["pid"])
            self.assertIn("Edited", fetch("/api/tasks"))
            fetch(path, "DELETE")
            self.assertNotIn("Edited", fetch("/api/tasks"))
        finally:
            status, stopped = self.json_call("POST", "/api/runtime/stop", data)
            self.assertEqual(status, 200, stopped)
            self.assertEqual(stopped["status"], "confirmed")

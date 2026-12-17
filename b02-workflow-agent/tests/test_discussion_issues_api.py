"""讨论轮数上限与问题清单 HTTP 路由的端到端检查。"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent / "b03"))

from backend.adapters import ROLES  # noqa: E402
from backend.app import ApplicationService, RequestHandler  # noqa: E402


class DiscussionIssuesApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        base = Path(cls.temporary.name)
        cls.service = ApplicationService(base / "b02", base / "task.db", base / "frontend")
        RequestHandler.service = cls.service
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), RequestHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.temporary.cleanup()

    def setUp(self) -> None:
        controller = self.service.controller
        run = controller.create_run("构建校园失物招领平台", max_rounds=1)
        self.run = controller.run_until_control_point(run["run_id"])
        self.assertEqual("STOPPED", self.run["status"])

    def call(self, method: str, path: str, payload: dict | None = None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(
            self.base_url + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8") or "{}")

    def test_issue_list_and_continue_routes(self):
        status, body = self.call("GET", f"/api/runs/{self.run['run_id']}/issues")
        self.assertEqual(200, status)
        self.assertEqual(2, body["open_count"])
        self.assertEqual(1, body["max_rounds"])

        status, continued = self.call("POST", f"/api/runs/{self.run['run_id']}/issues/continue", {
            "expected_event_id": self.run["events"][-1]["event_id"],
            "issues": [{
                "issue_id": body["issues"][0]["issue_id"],
                "action": "edit",
                "content": "修改后的问题描述",
            }],
        })
        self.assertEqual(200, status)
        self.assertGreaterEqual(continued["run"]["round"], 2)
        self.assertTrue(any(
            event["type"] == "DISCUSSION_ISSUES_CONTINUED" for event in continued["run"]["events"]
        ))

    def test_update_max_rounds_route(self):
        status, body = self.call("PATCH", f"/api/runs/{self.run['run_id']}/max-rounds", {"max_rounds": 4})
        self.assertEqual(200, status)
        self.assertEqual(4, body["run"]["max_rounds"])

    def test_readiness_and_append_routes(self):
        status, readiness = self.call("GET", f"/api/runs/{self.run['run_id']}/readiness")
        self.assertEqual(200, status)
        self.assertFalse(readiness["completion_check"]["ready"])
        self.assertTrue(readiness["completion_check"]["blockers"])

        status, appended = self.call("POST", f"/api/runs/{self.run['run_id']}/append", {
            "expected_event_id": self.run["events"][-1]["event_id"],
            "rounds": 1,
            "reason": "补充首版范围说明",
        })
        self.assertEqual(200, status)
        self.assertTrue(any(event["type"] == "DISCUSSION_APPENDED" for event in appended["run"]["events"]))

    def test_from_discussion_route_rejects_unready_discussion(self):
        status, body = self.call("POST", "/api/task-runs/from-discussion", {
            "discussion_run_id": self.run["run_id"],
        })
        self.assertEqual(409, status)
        self.assertIn("需求讨论尚未满足进入开发的条件", body.get("error", ""))

    def test_semantic_risk_accept_route_and_intervention_log(self):
        controller = self.service.controller
        run = controller.create_run("构建校园失物招领平台", max_rounds=2)
        for _ in range(12):
            run = controller.run_until_control_point(run["run_id"])
            if run["status"] == "STOPPED":
                run = controller.recover(run["run_id"], run["events"][-1]["event_id"])
            if run["stage"] == "HUMAN_CONFIRMATION":
                run = controller.confirm_requirements(run["run_id"], list(ROLES))
            if run["status"] == "COMPLETED":
                break
        self.assertEqual("COMPLETED", run["status"])
        run_id = run["run_id"]
        stored = controller.store.get(run_id)
        stored["blackboard"]["semantic_review"] = {
            "semantic_status": "PENDING_AGENT_REVIEW",
            "risks": ["风险一", "风险二"],
            "reviewed_sha256": "review-hash-api",
        }
        controller.store.save(stored)

        status, readiness = self.call("GET", f"/api/runs/{run_id}/readiness")
        self.assertEqual(200, status)
        self.assertFalse(readiness["completion_check"]["ready"])
        self.assertTrue(any(
            item.get("code") == "SEMANTIC_RISKS_PENDING"
            for item in readiness["completion_check"]["blockers"]
        ))

        status, first = self.call("POST", f"/api/runs/{run_id}/semantic-risks/accept", {
            "risk_ids": ["SR-01"], "reason": "首期接受第一条风险。",
        })
        self.assertEqual(200, status, first)
        self.assertEqual(["SR-01"], first["acceptance"]["accepted_risk_ids"])
        self.assertFalse(first["completion_check"]["ready"])

        status, second = self.call("POST", f"/api/runs/{run_id}/semantic-risks/accept", {
            "risk_ids": ["SR-02"], "reason": "第二条风险后续验证。",
        })
        self.assertEqual(200, status, second)
        self.assertTrue(second["completion_check"]["ready"])

        status, log = self.call("GET", f"/api/runs/{run_id}/interventions")
        self.assertEqual(200, status)
        titles = [item.get("title") for item in log["interventions"]]
        self.assertEqual(2, titles.count("接受语义评审风险"))


if __name__ == "__main__":
    unittest.main()

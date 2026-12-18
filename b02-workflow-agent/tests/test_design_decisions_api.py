"""消歧裁决人工覆盖 HTTP 路由的端到端检查。"""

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

from backend.adapters import ROLES
from backend.app import ApplicationService, RequestHandler
from backend.phase_bridge import r1_to_design_spec


class DesignDecisionApiTests(unittest.TestCase):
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
        run = controller.create_run("设计裁决覆盖接口测试")
        run = controller.run_until_control_point(run["run_id"])
        run = controller.confirm_requirements(run["run_id"], list(ROLES))
        requirement = run["blackboard"]["r1"]["requirements"][0]
        requirement["description"] = "任意成员可创建任务并按负责人查看，跨团队数据不可见。"
        requirement["acceptance"] = ["未完成任务可按状态筛选", "标题不超过 80 字且必填"]
        controller.store.save(run)
        self.run = run
        self.spec = r1_to_design_spec(run)
        self.decision_id = self.spec["design_decisions"][0]["decision_id"]

    def patch_json(self, path: str, payload: dict):
        request = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload).encode("utf-8"),
            method="PATCH",
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())

    def test_override_returns_new_decision_and_baseline(self):
        before = r1_to_design_spec(self.run, self.service.baseline_history)
        status, body = self.patch_json(
            f"/api/runs/{self.run['run_id']}/design-decisions/{self.decision_id}",
            {"value": {"manage": "仅管理员"}, "reason": "团队确认权限收窄"},
        )

        self.assertEqual(200, status)
        decision = next(
            item for item in body["design_spec"]["design_decisions"]
            if item["decision_id"] == self.decision_id
        )
        self.assertEqual("user:override", decision["source"])
        self.assertEqual("confirmed", decision["confidence"])
        self.assertEqual(2, body["baseline"]["revision"])
        self.assertNotEqual(before["baseline"]["sha256"], body["baseline"]["sha256"])

    def test_reset_restores_default_decision(self):
        self.patch_json(
            f"/api/runs/{self.run['run_id']}/design-decisions/{self.decision_id}",
            {"value": {"manage": "仅管理员"}, "reason": "团队确认权限收窄"},
        )
        status, body = self.patch_json(
            f"/api/runs/{self.run['run_id']}/design-decisions/{self.decision_id}",
            {"reset": True},
        )

        self.assertEqual(200, status)
        decision = next(
            item for item in body["design_spec"]["design_decisions"]
            if item["decision_id"] == self.decision_id
        )
        self.assertTrue(decision["source"].startswith("rule:"))
        self.assertEqual({}, body["design_spec"]["disambiguation"]["overrides"])

    def test_unknown_decision_returns_404(self):
        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.patch_json(
                f"/api/runs/{self.run['run_id']}/design-decisions/DD-99",
                {"value": {}, "reason": "未知裁决"},
            )
        self.assertEqual(404, raised.exception.code)

    def test_missing_reason_returns_400(self):
        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.patch_json(
                f"/api/runs/{self.run['run_id']}/design-decisions/{self.decision_id}",
                {"value": {"manage": "仅管理员"}},
            )
        self.assertEqual(400, raised.exception.code)


if __name__ == "__main__":
    unittest.main()

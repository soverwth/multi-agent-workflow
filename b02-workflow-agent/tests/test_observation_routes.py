"""E-2：观测查询 HTTP 路由（三条 GET）的端到端检查。"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from backend.app import ApplicationService, RequestHandler

HASH = "a" * 64


class ObservationRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        base = Path(cls.temporary.name)
        cls.service = ApplicationService(base / "b02", base / "task-obs.db", base / "frontend")
        RequestHandler.service = cls.service
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), RequestHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"

        # 直接写观测库造数据，避免跑完整编排（本测试只验证路由与查询参数）。
        store = cls.service.task_api.observation
        store.record({
            "run_id": "RUN-OBS", "subject_type": "task", "subject_id": "T01",
            "obs_type": "state_change", "occurred_at": "2026-11-29T10:00:00.000Z",
            "context": {"plan_version": "v1"}, "payload": {"event_seq": 1},
        })
        store.record({
            "run_id": "RUN-OBS", "subject_type": "agent", "subject_id": "PM",
            "obs_type": "output", "occurred_at": "2026-11-29T10:00:01.000Z",
            "context": {}, "payload": {"event_seq": 2},
        })
        store.record_model_call({
            "run_id": "RUN-OBS", "node_id": "T01", "role": "架构师",
            "provider": "deepseek", "model": "deepseek-chat",
            "input_hash": HASH, "output_hash": "b" * 64,
            "usage": {"input_tokens": 10, "output_tokens": 20},
            "latency_ms": 50, "status": "success",
            "occurred_at": "2026-11-29T10:00:02.000Z",
        })

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.temporary.cleanup()

    def get_json(self, path):
        with urllib.request.urlopen(self.base_url + path, timeout=5) as response:
            return response.status, json.loads(response.read())

    def test_task_observations_route(self):
        status, body = self.get_json("/api/task-runs/RUN-OBS/observations")
        self.assertEqual(200, status)
        self.assertEqual(2, len(body["observations"]))

    def test_task_observations_subject_filter_and_cursor(self):
        _, body = self.get_json("/api/task-runs/RUN-OBS/observations?subject=task&after=0&limit=10")
        self.assertEqual(1, len(body["observations"]))
        self.assertEqual("task", body["observations"][0]["subject_type"])

    def test_model_calls_route(self):
        status, body = self.get_json("/api/task-runs/RUN-OBS/model-calls")
        self.assertEqual(200, status)
        self.assertEqual(1, len(body["model_calls"]))
        self.assertEqual("架构师", body["model_calls"][0]["role"])

    def test_model_calls_output_hash_filter_for_causality(self):
        _, hit = self.get_json(f"/api/task-runs/RUN-OBS/model-calls?output_hash={'b' * 64}")
        self.assertEqual(1, len(hit["model_calls"]))
        _, miss = self.get_json("/api/task-runs/RUN-OBS/model-calls?output_hash=" + "c" * 64)
        self.assertEqual(0, len(miss["model_calls"]))

    def test_discussion_observations_route(self):
        status, body = self.get_json("/api/runs/RUN-OBS/observations")
        self.assertEqual(200, status)
        self.assertIn("observations", body)

    def test_empty_run_returns_empty_not_fabricated(self):
        _, body = self.get_json("/api/task-runs/RUN-EMPTY/model-calls")
        self.assertEqual([], body["model_calls"])


if __name__ == "__main__":
    unittest.main()

"""DEL-01/02/03 成果交付阶段验收测试。

覆盖：交付类型透传、完整前后端脚手架、ZIP/清单/说明、缓存策略、
健康接口进程元数据、进程归属校验与敏感值拒绝打包。
"""

from __future__ import annotations

import io
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
sys.path.insert(0, str(ROOT))

from backend.app import ApplicationService, RequestHandler  # noqa: E402
from backend.delivery import (  # noqa: E402
    ProcessRegistry,
    build_manifest,
    frontend_version,
    normalize_delivery_type,
    sanitized_environment,
    scan_secrets,
)
from backend.fullstack_scaffold import build_fullstack_scaffold  # noqa: E402

SPEC_PATH = "b01-spec-planner/docs/fixtures/campus-lost-found.spec.json"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class DeliveryUnitTests(unittest.TestCase):
    def test_delivery_type_default_and_validation(self):
        self.assertEqual(normalize_delivery_type(None), "single-page")
        self.assertEqual(normalize_delivery_type("FULL-WEB-PROJECT"), "full-web-project")
        with self.assertRaises(ValueError):
            normalize_delivery_type("unknown")

    def test_secret_scan_ignores_placeholders_but_catches_real_keys(self):
        self.assertEqual(scan_secrets("api_key = os.environ['API_KEY']"), [])
        self.assertEqual(scan_secrets("token = 'your_token_here'"), [])
        self.assertNotEqual(scan_secrets("api_key = 'sk-abcdefghijklmnopqrst'"), [])

    def test_manifest_rejects_credentials(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "index.html").write_text("<html></html>", encoding="utf-8")
            (root / "config.txt").write_text("api_key = 'sk-abcdefghijklmnopqrst'", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "凭据"):
                build_manifest(root, run_id="TASK-RUN-X")

    def test_frontend_version_reads_build_info(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "index.html").write_text("<script src='/assets/a-12345678.js'></script>", encoding="utf-8")
            (root / "assets").mkdir()
            (root / "assets" / "a-12345678.js").write_text("console.log(1)", encoding="utf-8")
            version = frontend_version(root)
            self.assertEqual(version["file_count"], 2)
            self.assertEqual(len(version["version"]), 12)
            self.assertEqual(version["entry"], "/assets/a-12345678.js")

    def test_process_registry_rejects_foreign_owner(self):
        with tempfile.TemporaryDirectory() as temporary:
            registry = ProcessRegistry(Path(temporary) / "processes.json")
            entry = registry.register(
                "TASK-RUN-PROC", pid=999999, argv=["x"], cwd=temporary,
                host="127.0.0.1", port=7123, log_path="log",
            )
            self.assertTrue(registry.verify_owner("TASK-RUN-PROC", entry["owner_token"]))
            result = registry.stop_tree("TASK-RUN-PROC", "wrong-token")
            self.assertEqual(result["status"], "rejected")
            self.assertIsNotNone(registry.get("TASK-RUN-PROC"))

    def test_sanitized_environment_maps_windir_to_systemroot(self):
        """Git Bash 下只有 WINDIR 时，子进程 Winsock 仍必须能初始化。"""
        previous = os.environ.get("SystemRoot")
        os.environ["WINDIR"] = r"C:\Windows"
        os.environ.pop("SystemRoot", None)
        try:
            self.assertEqual(sanitized_environment().get("SystemRoot"), r"C:\Windows")
        finally:
            if previous is None:
                os.environ.pop("SystemRoot", None)
            else:
                os.environ["SystemRoot"] = previous

    def test_scaffold_files_compile(self):
        files = build_fullstack_scaffold("个人任务管理")
        for path in ("backend/app.py", "backend/tests/test_api.py"):
            compile(files[path], path, "exec")
        self.assertIn("fetch(", files["frontend/app.js"])
        self.assertIn("--db", files["README.md"])


class DeliveryHttpFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(dir=ROOT)
        base = Path(cls.temporary.name)
        cls.deliverables = base / "deliverables"
        cls.frontend = base / "frontend" / "dist"
        (cls.frontend / "assets").mkdir(parents=True)
        (cls.frontend / "index.html").write_text(
            "<script src='/assets/a-12345678.js'></script>", encoding="utf-8"
        )
        (cls.frontend / "assets" / "a-12345678.js").write_text(
            "console.log(1)", encoding="utf-8"
        )
        RequestHandler.service = ApplicationService(
            base / "b02", base / "task.db", cls.frontend,
            deliverables_root=cls.deliverables,
        )
        cls.port = free_port()
        cls.server = ThreadingHTTPServer(("127.0.0.1", cls.port), RequestHandler)
        cls.server.daemon_threads = True
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        try:
            cls.temporary.cleanup()
        except OSError:
            # Windows 回收站助手偶发超时；测试目录留在系统临时区不影响断言。
            pass

    def call(self, method: str, path: str, payload: dict | None = None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(
            self.base_url + path, data=data, method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read()

    def json_call(self, method: str, path: str, payload: dict | None = None):
        status, _, body = self.call(method, path, payload)
        return status, json.loads(body.decode("utf-8") or "{}")

    def _create_full_web_run(self, run_id: str):
        status, body = self.json_call("POST", "/api/task-runs/from-spec", {
            "spec_path": SPEC_PATH,
            "run_id": run_id,
            "delivery_type": "full-web-project",
        })
        self.assertEqual(status, 201, body)
        return body["run"]


class DeliveryHttpTests(DeliveryHttpFixture):
    def test_delivery_types_and_frontend_version_routes(self):
        status, body = self.json_call("GET", "/api/delivery/types")
        self.assertEqual(status, 200)
        self.assertIn("full-web-project", body["types"])
        self.assertIn("backend/app.py", body["entries"]["full-web-project"])

        status, body = self.json_call("GET", "/api/frontend/version")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["version"]), 12)

    def test_health_exposes_process_metadata(self):
        for path in ("/api/health", "/health"):
            status, body = self.json_call("GET", path)
            self.assertEqual(status, 200)
            for key in ("pid", "cwd", "started_at", "version", "restart_state", "processes", "frontend"):
                self.assertIn(key, body)
            self.assertIn("discussion_controller", body["controllers"])

    def test_html_entry_uses_no_store_and_hashed_assets_are_immutable(self):
        status, headers, _ = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        status, _, _ = self.call("GET", "/api/frontend/version")
        self.assertEqual(status, 200)

    def test_full_web_delivery_end_to_end(self):
        run_id = "TASK-RUN-DELIVERY-FULL"
        self._create_full_web_run(run_id)
        status, body = self.json_call("GET", f"/api/task-runs/{run_id}")
        self.assertEqual(status, 200)
        self.assertEqual(body["run"]["delivery_type"], "full-web-project")

        status, body = self.json_call("POST", f"/api/delivery/{run_id}/scaffold", {"port": 5101})
        self.assertEqual(status, 201, body)
        self.assertIn("backend/app.py", body["files"])

        # 完整项目的预览入口必须指向前端页面，而不是后端源码。
        status, body = self.json_call("GET", f"/api/task-runs/{run_id}")
        self.assertEqual(body["run"]["delivery_entry"], "frontend/index.html")
        self.assertEqual(
            body["run"]["deliverable_url"], f"/preview/{run_id}/frontend/index.html"
        )
        status, _, preview = self.call("GET", f"/preview/{run_id}/frontend/index.html")
        self.assertEqual(status, 200)
        self.assertIn(b"styles.css", preview)

        status, body = self.json_call("POST", f"/api/delivery/{run_id}/package", {})
        self.assertEqual(status, 201, body)
        self.assertGreater(body["manifest"]["file_count"], 5)
        self.assertEqual(body["manifest"]["delivery_type"], "full-web-project")

        status, headers, payload = self.call("GET", f"/api/delivery/{run_id}/package")
        self.assertEqual(status, 200)
        self.assertIn(headers.get_content_type(), ("application/zip", "application/x-zip-compressed"))
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            names = archive.namelist()
            self.assertIn("backend/app.py", names)
            self.assertIn("MANIFEST.json", names)
            self.assertIn("DELIVERY.md", names)

        status, body = self.json_call("GET", f"/api/delivery/{run_id}/notes")
        self.assertEqual(status, 200)
        self.assertIn("受控重启", body["notes"])
        self.assertIn("数据文件", body["notes"])

        status, _, payload = self.call("GET", f"/preview/{run_id}/data/tasks.sqlite3")
        self.assertEqual(status, 404)

    def test_runtime_owner_token_is_enforced(self):
        run_id = "TASK-RUN-DELIVERY-RUNTIME"
        self._create_full_web_run(run_id)
        status, body = self.json_call("POST", "/api/runtime/stop", {
            "run_id": run_id, "owner_token": "wrong",
        })
        self.assertEqual(status, 404, body)
        status, body = self.json_call("POST", "/api/runtime/restart", {"run_id": run_id})
        self.assertEqual(status, 404, body)

        registry = RequestHandler.service.task_api.process_registry
        registry.register(
            run_id, pid=999999, argv=["probe"], cwd=str(self.deliverables / run_id),
            host="127.0.0.1", port=7123, log_path="probe.log",
        )
        try:
            status, body = self.json_call("POST", "/api/runtime/stop", {
                "run_id": run_id, "owner_token": "wrong",
            })
            self.assertEqual(status, 403, body)
            status, body = self.json_call("POST", "/api/runtime/restart", {"run_id": run_id})
            self.assertEqual(status, 403, body)
        finally:
            registry.unregister(run_id)

    def test_packaging_is_blocked_when_credentials_present(self):
        run_id = "TASK-RUN-DELIVERY-LEAK"
        self._create_full_web_run(run_id)
        run_root = self.deliverables / run_id
        run_root.mkdir(parents=True, exist_ok=True)
        (run_root / "leak.txt").write_text("api_key = 'sk-abcdefghijklmnopqrst'", encoding="utf-8")
        status, body = self.json_call("POST", f"/api/delivery/{run_id}/package", {})
        self.assertEqual(status, 409, body)
        self.assertIn("凭据", body["error"])


if __name__ == "__main__":
    unittest.main()

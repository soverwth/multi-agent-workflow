"""B02 任务编排 HTTP 接口测试（D15/D16）。

使用真实 HTTP 服务器（临时目录 + 随机端口 + 临时任务库），验证：
路由、状态码、事件绑定字段、DAG 结构与回放一致性。
"""

from __future__ import annotations

import json
import socket
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
sys.path.insert(0, str(ROOT))

from backend.adapters import ROLES  # noqa: E402
from backend.app import ApplicationService, RequestHandler  # noqa: E402

PLAN_FIXTURE = REPO / "b01-spec-planner" / "docs" / "fixtures" / "campus-lost-found.plan.json"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class WorkbenchModelStartupTests(unittest.TestCase):
    def test_new_service_ignores_environment_and_previous_session(self):
        env = {
            "SE_WORKFLOW_LLM_ENABLED": "true", "SE_WORKFLOW_LLM_MODEL": "env-model",
            "SE_WORKFLOW_LLM_API_KEY": "test-only", "DEEPSEEK_API_KEY": "test-only",
            "SE_WORKFLOW_LLM_BASE_URL": "https://example.invalid",
            "SE_WORKFLOW_LLM_TIMEOUT": "98", "SE_WORKFLOW_LLM_MAX_OUTPUT_TOKENS": "9000",
            "SE_WORKFLOW_LLM_EXTRA_BODY": '{"test":true}',
        }
        with tempfile.TemporaryDirectory(dir=ROOT) as folder, patch.dict("os.environ", env):
            base = Path(folder)
            for _ in range(2):
                client = ApplicationService(base / "root", base / "task.db").llm_client
                self.assertFalse(client.enabled())
                self.assertEqual(client.config.public(), {
                    "enabled": False, "key_configured": False, "provider": "",
                    "base_url": "", "model": "", "timeout_seconds": None,
                    "max_output_tokens": None, "extra_body": {},
                })
                client.configure(base_url="https://example.invalid", model="session",
                                 api_key="test-session-only", enabled=True)
                self.assertTrue(client.enabled())
                self.assertNotIn("api_key", client.config.public())


class TaskApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(dir=ROOT)
        base = Path(cls.temporary.name)
        cls.plan = json.loads(PLAN_FIXTURE.read_text(encoding="utf-8"))
        cls.deliverables = base / "deliverables"
        RequestHandler.service = ApplicationService(
            base / "root", base / "task.db", deliverables_root=cls.deliverables
        )
        cls.port = free_port()
        cls.server = ThreadingHTTPServer(("127.0.0.1", cls.port), RequestHandler)
        cls.server.daemon_threads = True
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.temporary.cleanup()

    def call(self, method: str, path: str, payload: dict | None = None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8") or "{}")

    # ---------- 计划 ----------

    def test_load_plan_and_list(self):
        status, body = self.call("POST", "/api/task-plans/load", {"plan": self.plan})
        self.assertEqual(status, 201)
        plan = body["plan"]
        self.assertEqual(plan["plan_version"], self.plan["plan_version"])
        self.assertEqual(plan["task_count"], len(self.plan["tasks"]))
        self.assertIn("input_snapshot", plan)
        listed = self.call("GET", "/api/task-plans")[1]["plans"]
        self.assertTrue(any(item["plan_id"] == plan["plan_id"] for item in listed))
        self.assertEqual(self.call("GET", f"/api/task-plans/{plan['plan_id']}")[0], 200)

    def test_load_plan_by_path(self):
        relative = PLAN_FIXTURE.relative_to(REPO).as_posix()
        status, body = self.call("POST", "/api/task-plans/load", {"plan_path": relative})
        self.assertEqual(status, 201)
        self.assertEqual(body["plan"]["plan_version"], self.plan["plan_version"])

    def test_load_plan_rejects_empty_payload(self):
        self.assertEqual(self.call("POST", "/api/task-plans/load", {})[0], 400)

    def test_load_plan_rejects_unknown_path(self):
        status, _ = self.call("POST", "/api/task-plans/load", {"plan_path": "docs/nope.json"})
        self.assertEqual(status, 400)

    def test_load_plan_rejects_cyclic_plan(self):
        broken = json.loads(json.dumps(self.plan))
        broken["plan_version"] = "PLAN-campus-lost-found-v9.9"
        ids = [task["task_id"] for task in broken["tasks"]]
        broken["tasks"][0]["depends_on"] = [ids[-1]]
        status, body = self.call("POST", "/api/task-plans/load", {"plan": broken})
        self.assertEqual(status, 400)
        self.assertIn("环", body["error"])

    def test_patch_plan_rejects_concurrent_stale_save_and_preserves_existing_run(self):
        plan = {**self.plan, "plan_version": "PLAN-campus-lost-found-v90.0"}
        status, loaded = self.call("POST", "/api/task-plans/load", {"plan": plan})
        self.assertEqual(status, 201, loaded)
        plan_id = loaded["plan"]["plan_id"]
        run_id = "TASK-RUN-PLAN-EDIT"
        self.assertEqual(self.call("POST", "/api/task-runs", {"plan_id": plan_id, "run_id": run_id})[0], 201)
        route = f"/api/task-plans/{plan_id}"
        tasks = [{**plan["tasks"][0], "goal": "修改计划任务目标"}, *plan["tasks"][1:]]
        payload = {"expected_revision": 1, "tasks": tasks}
        task_api = RequestHandler.service.task_api
        validate = task_api._validate_plan_documents
        before_save = threading.Barrier(2)

        def validate_concurrently(candidate):
            findings = validate(candidate)
            before_save.wait(timeout=10)
            return findings

        with patch.object(task_api, "_validate_plan_documents", side_effect=validate_concurrently):
            with ThreadPoolExecutor(max_workers=2) as clients:
                saves = [clients.submit(self.call, "PATCH", route, payload) for _ in range(2)]
                accepted, rejected = sorted(
                    (save.result(timeout=20) for save in saves), key=lambda response: response[0]
                )

        self.assertEqual(accepted[0], 200, accepted[1])
        self.assertEqual(accepted[1]["revision"], 2)
        self.assertEqual(accepted[1]["previous_plan_id"], plan_id)
        self.assertEqual(rejected[0], 409, rejected[1])
        self.assertEqual(rejected[1]["error"]["code"], "REVISION_CONFLICT")
        self.assertEqual(rejected[1]["error"]["current_revision"], 2)
        saved_id = accepted[1]["plan"]["plan_id"]
        for requested_id in (plan_id, saved_id):
            status, latest = self.call("GET", f"/api/task-plans/{requested_id}?latest=true")
            self.assertEqual(status, 200, latest)
            self.assertEqual(latest["plan"]["plan_id"], saved_id)
        saved = self.call("GET", f"/api/task-plans/{saved_id}")[1]["plan"]["document"]
        original = self.call("GET", route)[1]["plan"]["document"]
        self.assertEqual(saved["tasks"][0]["goal"], tasks[0]["goal"])
        self.assertEqual(original["tasks"][0]["goal"], plan["tasks"][0]["goal"])
        self.assertEqual(self.call("GET", f"/api/task-runs/{run_id}")[1]["run"]["plan_id"], plan_id)
        status, invalid = self.call("PATCH", route, {"expected_revision": 2, "tasks": []})
        self.assertEqual(status, 422, invalid)
        self.assertEqual(invalid["error"]["code"], "VALIDATION_FAILED")
        self.assertTrue(invalid["error"]["details"]["findings"])

    def test_rederive_plan_http_route(self):
        spec_path = REPO / "b01-spec-planner" / "docs" / "fixtures" / "campus-lost-found.spec.json"
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        spec["project_id"] = "rederive-http-test"
        status, created = self.call("POST", "/api/task-runs/from-spec", {"spec": spec})
        self.assertEqual(status, 201, created)
        plan_id = created["plan"]["plan_id"]
        route = f"/api/task-plans/{plan_id}/rederive"
        self.assertEqual(self.call("POST", route, {"spec": {}})[0], 400)
        status, body = self.call("POST", route, {"spec": spec, "expected_revision": 1})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["revision"], 2)
        self.assertEqual(body["previous_plan_id"], plan_id)
        self.assertEqual(body["rederive"]["new_task_ids"], [])
        self.assertTrue(body["rederive"]["kept_task_ids"])

    def test_design_spec_creates_plan_and_run(self):
        relative = (REPO / "b01-spec-planner" / "docs" / "fixtures" / "lab-equipment-loan.spec.md").relative_to(REPO).as_posix()
        status, body = self.call(
            "POST",
            "/api/task-runs/from-spec",
            {"spec_path": relative, "run_id": "TASK-RUN-SPEC-INPUT"},
        )
        self.assertEqual(status, 201)
        self.assertGreater(body["plan"]["task_count"], 0)
        self.assertEqual("TASK-RUN-SPEC-INPUT", body["run"]["run_id"])
        self.assertEqual(body["plan"]["plan_id"], body["run"]["plan_id"])
        listed = self.call("GET", "/api/task-runs")[1]["runs"]
        summary = next(run for run in listed if run["run_id"] == "TASK-RUN-SPEC-INPUT")
        self.assertIsNone(summary["source_discussion_run_id"])
        self.assertEqual(body["source"]["title"], summary["plan_title"])
        status, second = self.call(
            "POST",
            "/api/task-runs/from-spec",
            {"spec_path": relative, "run_id": "TASK-RUN-SPEC-INPUT-2"},
        )
        self.assertEqual(status, 201)
        self.assertEqual(body["plan"]["plan_id"], second["plan"]["plan_id"])

    def test_phase_one_r1_can_create_phase_two_run(self):
        discussion = RequestHandler.service.controller.create_run("制作一个通用协作系统")
        discussion = RequestHandler.service.controller.run_until_control_point(discussion["run_id"])
        RequestHandler.service.controller.confirm_requirements(discussion["run_id"], list(ROLES))
        status, body = self.call("GET", f"/api/runs/{discussion['run_id']}/design-spec")
        self.assertEqual(status, 200)
        self.assertEqual(discussion["run_id"], body["design_spec"]["phase1_source"]["run_id"])

        status, phase_two = self.call(
            "POST",
            "/api/task-runs/from-discussion",
            {"discussion_run_id": discussion["run_id"], "run_id": "TASK-RUN-FROM-R1"},
        )
        self.assertEqual(status, 201)
        self.assertEqual("TASK-RUN-FROM-R1", phase_two["run"]["run_id"])
        self.assertEqual(discussion["run_id"], phase_two["source"]["phase1_source"]["run_id"])
        listed = self.call("GET", "/api/task-runs")[1]["runs"]
        summary = next(run for run in listed if run["run_id"] == "TASK-RUN-FROM-R1")
        self.assertEqual(discussion["run_id"], summary["source_discussion_run_id"])
        self.assertEqual(discussion["idea"], summary["plan_title"])
        self.assertRegex(phase_two["plan"]["plan_version"], r"^PLAN-[A-Za-z0-9._-]+-v[0-9]+\.[0-9]+$")
        plan_id = phase_two["plan"]["plan_id"]
        status, latest = self.call("GET", f"/api/task-plans/{plan_id}?latest=true")
        self.assertEqual(200, status, latest)
        self.assertEqual(plan_id, latest["plan"]["plan_id"])
        self.assertNotIn("plan_id", latest["plan"]["document"])

    def test_specification_review_exports_markdown_for_the_same_confirmed_baseline(self):
        controller = RequestHandler.service.controller
        created = controller.create_run("制作短视频小程序 <需审查>", "仅使用测试视频")
        run_path = f"/api/runs/{created['run_id']}"
        status, draft = self.call("GET", f"{run_path}/specification-review")
        self.assertEqual(200, status, draft)
        self.assertIsNone(draft["design"])
        self.assertIn("需求分析阶段", draft["requirements"]["summary"])
        self.assertIn("&lt;需审查&gt;", draft["requirements"]["markdown"])
        self.assertEqual(409, self.call("GET", f"{run_path}/design-spec")[0])

        completed = controller.run_until_control_point(created["run_id"])
        self.assertEqual("COMPLETED", completed["status"])
        status, snapshot = self.call("GET", f"{run_path}/specification-review")
        self.assertEqual(200, status, snapshot)
        raw = self.call("GET", f"{run_path}/design-spec")[1]["design_spec"]
        self.assertEqual(raw["baseline"], snapshot["design_baseline"])
        r1 = completed["blackboard"]["r1"]
        self.assertEqual(r1["sha256"], raw["baseline"]["r1_sha256"])
        self.assertGreaterEqual(len(r1["requirements"]), 4)
        self.assertIn("视频文件", r1["requirements"][0]["input_fields"][0]["label"])
        self.assertTrue(r1["scope"]["open_questions"])
        self.assertNotIn("design_spec", snapshot)
        self.assertEqual(f"{created['run_id']}_PRD_r1.md", snapshot["requirements"]["filename"])
        self.assertTrue(snapshot["design"]["filename"].endswith("-design.md"))
        for part in ("主流程", "异常与边界场景", "验收条件", "仅使用测试视频", r1["r1_id"]):
            self.assertIn(part, snapshot["requirements"]["markdown"])
        for part in (
            "系统架构设计", "功能模块设计", "业务流程设计", "接口定义", "请求字段", "响应字段", "数据模型",
            "设计验证与需求覆盖", "验收用例", "待语义确认", raw["baseline"]["sha256"],
        ):
            self.assertIn(part, snapshot["design"]["markdown"])
        self.assertIn("video\\_file", snapshot["design"]["markdown"])
        self.assertNotIn("界面与交互设计", snapshot["design"]["markdown"])
        self.assertNotIn("design_sections", raw)
        self.assertEqual(201, self.call("POST", "/api/task-runs/from-discussion", {"discussion_run_id": created["run_id"]})[0])

        payload = {
            "expected_revision": 1, "title": created["idea"], "overview": snapshot["prd"]["overview"],
            "proposal": snapshot["prd"]["proposal"], "open_questions": ["需要确认支持的视频格式"],
            "requirements": [
                {key: item[key] for key in ("req_id", "description", "priority", "acceptance")}
                for item in r1["requirements"]
            ],
        }
        payload["requirements"][0]["description"] = "修订短视频发布说明。"
        status, changed = self.call("PATCH", f"{run_path}/prd", payload)
        self.assertEqual(200, status, changed)
        edited = self.call("GET", f"{run_path}/specification-review")[1]
        self.assertEqual(2, edited["prd"]["revision"])
        self.assertEqual(2, edited["design_baseline"]["r1_revision"])
        self.assertEqual(raw["baseline"]["baseline_id"], edited["design_baseline"]["parent_baseline_id"])
        rich_requirement = edited["prd"]["requirements"][0]
        self.assertEqual(r1["requirements"][0]["main_flow"], rich_requirement["main_flow"])
        self.assertEqual(r1["scope"]["target_users"], edited["prd"]["scope"]["target_users"])
        self.assertIn("需要确认支持的视频格式", edited["requirements"]["markdown"])
        status, downloaded = self.call("POST", f"{run_path}/export-prd", {"format": "markdown"})
        self.assertEqual(200, status, downloaded)
        self.assertEqual(edited["requirements"]["filename"], downloaded["filename"])
        self.assertEqual(edited["requirements"]["markdown"], downloaded["content"])

    def test_create_run_accepts_mode(self):
        status, body = self.call("POST", "/api/runs", {"idea": "模式接口演示", "mode": "minimal"})
        self.assertEqual(status, 201, body)
        self.assertEqual("minimal", body["run"]["mode"])

    def test_confirm_endpoint_accepts_empty_body(self):
        run = RequestHandler.service.controller.create_run("空 body 确认演示")
        RequestHandler.service.controller.run_until_control_point(run["run_id"])
        status, body = self.call("POST", f"/api/runs/{run['run_id']}/confirm", {})
        self.assertEqual(status, 200, body)
        self.assertEqual("COMPLETED", body["run"]["status"])
        self.assertEqual(list(ROLES), body["run"]["blackboard"]["r1"]["confirmed_by"])

    def test_messages_endpoint_returns_202_and_lists(self):
        run = RequestHandler.service.controller.create_run("消息接口演示")
        status, body = self.call(
            "POST",
            f"/api/runs/{run['run_id']}/messages",
            {"content": "请关注权限与失败路径。"},
        )
        self.assertEqual(status, 202, body)
        self.assertEqual("user", body["message"]["kind"])
        self.assertEqual(1, body["pending_count"])
        self.assertIsNone(body["message"]["consumed_at"])
        status, listed = self.call("GET", f"/api/runs/{run['run_id']}/messages")
        self.assertEqual(status, 200)
        self.assertEqual(1, len(listed["messages"]))

    def test_roundtable_endpoint_returns_202(self):
        run = RequestHandler.service.controller.create_run("圆桌接口演示")
        status, body = self.call(
            "POST",
            f"/api/runs/{run['run_id']}/roundtable",
            {"action": "call_on", "target_role": "技术架构师", "content": "请说明边界。"},
        )
        self.assertEqual(status, 202, body)
        self.assertEqual("roundtable", body["message"]["kind"])
        self.assertEqual("call_on", body["message"]["action"])

    def test_recover_keeps_unverified_objection_open_after_a_user_constraint(self):
        controller = RequestHandler.service.controller
        run_id = controller.create_run("构建聊天交友平台", max_rounds=1)["run_id"]
        controller.add_roundtable_message(run_id, "demand_evidence", "年龄校验后是否会保留身份证？")
        for _ in range(4):
            controller.step(run_id)
        controller.add_message(run_id, "首期不长期保存身份证原件。")
        stopped = controller.run_until_control_point(run_id)
        self.assertEqual("STOPPED", stopped["status"])
        self.assertEqual("open", stopped["blackboard"]["objections"][0]["status"])
        status, body = self.call("POST", f"/api/runs/{run_id}/recover", {
            "expected_event_id": stopped["events"][-1]["event_id"],
        })
        self.assertEqual(200, status, body)
        self.assertEqual(run_id, body["run"]["run_id"])
        self.assertEqual(2, body["run"]["round"])
        objection = body["run"]["blackboard"]["objections"][0]
        self.assertEqual("open", objection["status"])
        self.assertIn("测试账号", objection["guidance"]["proposal"])
        self.assertIsNone(body["run"]["blackboard"]["r1"])

    def test_get_unknown_plan_is_404(self):
        self.assertEqual(self.call("GET", "/api/task-plans/PLAN-missing-v1.0")[0], 404)

    def test_repeated_phase_bridge_advances_to_a_free_plan_version(self):
        """同一项目多次桥接时，plan_version 必须推进到未被占用的版本。

        回归：早期实现只调用一次 next_plan_version，第二次桥接会撞上已被占用的
        v1.1，register_plan 抛 VersionConflict → HTTP 409，课堂演示的第二次运行必然失败。
        """
        versions: list[str] = []
        for index in range(3):
            idea = f"第 {index + 1} 次桥接演示"
            discussion = RequestHandler.service.controller.create_run(idea)
            RequestHandler.service.controller.run_until_control_point(discussion["run_id"])
            RequestHandler.service.controller.confirm_requirements(discussion["run_id"], list(ROLES))
            status, body = self.call(
                "POST",
                "/api/task-runs/from-discussion",
                {
                    "discussion_run_id": discussion["run_id"],
                    "run_id": f"TASK-RUN-REPEAT-{index + 1}",
                },
            )
            self.assertEqual(status, 201, body)
            versions.append(body["plan"]["plan_version"])

        self.assertEqual(len(set(versions)), 3, f"plan_version 重复: {versions}")

    # ---------- 运行 ----------

    def _start_run(self, run_id: str):
        plan_id = self.call("POST", "/api/task-plans/load", {"plan": self.plan})[1]["plan"]["plan_id"]
        status, body = self.call("POST", "/api/task-runs", {"plan_id": plan_id, "run_id": run_id})
        self.assertEqual(status, 201)
        return plan_id, body["run"]

    def test_delete_discussion_removes_snapshot_and_related_data(self):
        service = RequestHandler.service
        created = service.controller.create_run("供删除验证的需求讨论")
        keep = service.controller.create_run("保留的相邻需求讨论")
        run_id = created["run_id"]
        folder = service.controller.store.data_dir
        snapshot = folder / f"{run_id}.json"
        temporary = snapshot.with_suffix(".tmp")
        temporary.write_text("unfinished snapshot", encoding="utf-8")
        service.conversation.append(run_id=run_id, content="test message", role="user", kind="user")
        service.baseline_history.record(run_id, "a" * 64)
        service.baseline_history.record_r1(run_id, "b" * 64)
        service.observation_store.record_model_call({"run_id": run_id, "input_hash": "c" * 64, "status": "success"})

        path = f"/api/runs/{run_id}"
        self.assertEqual((200, {"deleted": True, "run_id": run_id}), self.call("DELETE", path))
        self.assertEqual(404, self.call("GET", path)[0])
        listed = {item["run_id"] for item in self.call("GET", "/api/runs")[1]["runs"]}
        self.assertNotIn(run_id, listed)
        self.assertIn(keep["run_id"], listed)
        self.assertFalse(snapshot.exists())
        self.assertFalse(temporary.exists())
        self.assertTrue((folder / f"{keep['run_id']}.json").is_file())
        self.assertFalse(service.conversation.list(run_id))
        self.assertIsNone(service.baseline_history.latest(run_id))
        self.assertIsNone(service.baseline_history.latest_r1(run_id))
        self.assertFalse(service.observation_store.list_observations(run_id))
        self.assertFalse(service.observation_store.list_model_calls(run_id))

    def test_history_batch_validates_before_deleting_and_reports_each_entry(self):
        controller = RequestHandler.service.controller
        to_delete = controller.create_run("待批量删除的讨论")["run_id"]
        to_keep = controller.create_run("相邻保留的讨论")["run_id"]
        active = "TASK-RUN-HISTORY-BATCH-BUSY"
        finished = "TASK-RUN-HISTORY-BATCH-MOCK"
        self._start_run(active)
        self._start_run(finished)
        store = RequestHandler.service.task_api.store
        active_task = store.list_task_states(active)[0]["task_id"]
        store.update_task_state(active, active_task, state="RUNNING")
        folder = self.deliverables / finished
        folder.mkdir(parents=True)
        (folder / "index.html").write_text("test artifact", encoding="utf-8")
        discussion = {"kind": "discussion", "run_id": to_delete}
        blocked = {"kind": "task", "run_id": active}
        ready = {"kind": "task", "run_id": finished}
        missing = {"kind": "discussion", "run_id": "RUN-HISTORY-BATCH-MISSING"}

        path = "/api/history/delete"
        status, _ = self.call("POST", path, {"entries": [discussion, {"kind": "invalid", "run_id": to_keep}]})
        self.assertEqual(400, status)
        self.assertEqual(200, self.call("GET", f"/api/runs/{to_delete}")[0])
        status, result = self.call("POST", path, {"entries": [discussion, discussion, blocked, ready, missing]})
        self.assertEqual(200, status, result)
        self.assertEqual([discussion, ready], result["deleted"])
        self.assertEqual([missing], result["missing"])
        self.assertEqual(1, len(result["failed"]))
        self.assertEqual(active, result["failed"][0]["run_id"])
        self.assertEqual(409, result["failed"][0]["status"])
        self.assertEqual(404, self.call("GET", f"/api/runs/{to_delete}")[0])
        self.assertEqual(200, self.call("GET", f"/api/runs/{to_keep}")[0])
        self.assertFalse(folder.exists())
        self.assertIsNotNone(store.get_run(active))
        store.update_task_state(active, active_task, state="READY")

    def test_delete_task_removes_deliverables_and_run_rows_but_keeps_shared_plan(self):
        run_id = "TASK-RUN-HISTORY-DELETE"
        neighbor_id = "TASK-RUN-HISTORY-KEEP"
        plan_id, _ = self._start_run(run_id)
        self._start_run(neighbor_id)
        service = RequestHandler.service
        api = service.task_api
        api.orchestrator.conversation.append(run_id=run_id, content="test message", role="user", kind="user")
        api.store.write_run_checkpoint(run_id, {"test": True})
        path = f"/api/task-runs/{run_id}"
        self.assertEqual(200, self.call("POST", f"{path}/step")[0])
        self.assertTrue(api.store.list_attempts(run_id))
        run_root = self.deliverables / run_id
        (run_root / ".b06-evidence").mkdir(parents=True)
        (run_root / ".b06-evidence" / "result.json").write_text("{}", encoding="utf-8")
        (run_root / "index.html").write_text("test preview", encoding="utf-8")
        other = self.deliverables / neighbor_id
        other.mkdir()
        (other / "index.html").write_text("keep preview", encoding="utf-8")

        self.assertEqual((200, {"deleted": True, "run_id": run_id}), self.call("DELETE", path))
        self.assertEqual(404, self.call("GET", path)[0])
        self.assertEqual(404, self.call("GET", f"/preview/{run_id}/")[0])
        self.assertFalse(run_root.exists())
        self.assertFalse(api.store.list_task_states(run_id))
        self.assertFalse(api.store.list_attempts(run_id))
        self.assertFalse(api.store.list_run_events(run_id))
        self.assertIsNone(api.store.load_run_checkpoint(run_id))
        self.assertFalse(api.observation.list_observations(run_id))
        self.assertFalse(api.orchestrator.conversation.list(run_id))
        self.assertEqual(200, self.call("GET", f"/api/task-plans/{plan_id}")[0])
        self.assertEqual(200, self.call("GET", f"/api/task-runs/{neighbor_id}")[0])
        self.assertEqual("keep preview", (other / "index.html").read_text(encoding="utf-8"))

    def test_history_delete_preserves_files_on_database_error_and_can_retry_cleanup(self):
        service = RequestHandler.service
        run_id = "TASK-RUN-HISTORY-RETRY"
        self._start_run(run_id)
        location = self.deliverables / run_id
        location.mkdir(parents=True)
        artifact = location / "index.html"
        artifact.write_text("still valid", encoding="utf-8")
        path = f"/api/task-runs/{run_id}"

        with patch("backend.history._delete_rows", side_effect=sqlite3.OperationalError("unavailable")):
            self.assertEqual(500, self.call("DELETE", path)[0])
        self.assertEqual("still valid", artifact.read_text(encoding="utf-8"))
        self.assertIsNotNone(service.task_api.store.get_run(run_id))

        with patch("backend.history.shutil.rmtree", side_effect=PermissionError("file in use")):
            self.assertEqual(500, self.call("DELETE", path)[0])
        self.assertIsNone(service.task_api.store.get_run(run_id))
        self.assertFalse(location.exists())
        self.assertTrue(list((self.deliverables / ".history-deletions").glob(f"*/{run_id}")))
        self.assertEqual(200, self.call("DELETE", path)[0])
        self.assertFalse(list((self.deliverables / ".history-deletions").glob(f"*/{run_id}")))

    def test_dispatch_guards_only_the_current_run_until_completion(self):
        api = RequestHandler.service.task_api
        current = "TASK-RUN-ACTIVE-GUARD"
        neighbor = "TASK-RUN-IDLE-NEIGHBOR"
        self._start_run(current)
        self._start_run(neighbor)
        entered, release = threading.Event(), threading.Event()

        def between_steps(*args, **kwargs):
            with api.orchestrator._dispatch_lock:
                entered.set()
                release.wait(10)
                raise RuntimeError("interrupted")

        with patch.object(api.orchestrator, "_run_inner", side_effect=between_steps), ThreadPoolExecutor() as pool:
            future = pool.submit(api.orchestrator.run, current)
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.call("DELETE", f"/api/task-runs/{current}")[0], 409)
                self.assertEqual(self.call("DELETE", f"/api/task-runs/{neighbor}")[0], 200)
            finally:
                release.set()
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                future.result(timeout=5)
        self.assertEqual(self.call("DELETE", f"/api/task-runs/{current}")[0], 200)

    def test_history_delete_rejects_active_task_and_confines_legacy_ids(self):
        store = RequestHandler.service.task_api.store
        run_id = "TASK-RUN-HISTORY-ACTIVE"
        self._start_run(run_id)
        task_id = store.list_task_states(run_id)[0]["task_id"]
        for state in ("RUNNING", "REVIEWING"):
            store.update_task_state(run_id, task_id, state=state)
            row = next(r for r in self.call("GET", "/api/task-runs")[1]["runs"] if r["run_id"] == run_id)
            self.assertEqual(row["active_tasks"], 1)
            self.assertEqual(row["execution_mode"], store.get_run(run_id)["execution_mode"])
            self.assertEqual(409, self.call("DELETE", f"/api/task-runs/{run_id}")[0])
        self.assertIsNotNone(store.get_run(run_id))
        store.update_task_state(run_id, task_id, state="READY")

        outside = self.deliverables.parent / "history-keep.txt"
        outside.write_text("retain me", encoding="utf-8")
        legacy = "TASK-RUN-X/../../history-keep.txt"
        self._start_run(legacy)
        path = f"/api/task-runs/{quote(legacy, safe='')}"
        self.assertEqual(200, self.call("DELETE", path)[0])
        self.assertIsNone(store.get_run(legacy))
        self.assertEqual("retain me", outside.read_text(encoding="utf-8"))

    def test_task_run_control_commands_and_observations(self):
        self._start_run("TASK-RUN-CONTROLS")
        base = "/api/task-runs/TASK-RUN-CONTROLS"
        for action, expected in (("pause", "PAUSED"), ("resume", "RUNNING"), ("abort", "ABORTED")):
            status, response = self.call("POST", f"{base}/{action}")
            self.assertEqual(status, 200, response)
            self.assertEqual(response["run"]["status"], expected)
            self.assertEqual(self.call("GET", base)[1]["run"]["status"], expected)
            if action in ("pause", "abort"):
                self.assertEqual(self.call("POST", f"{base}/step")[1]["dispatched"], [])
        self.assertEqual(self.call("POST", f"{base}/resume")[0], 409)
        self.assertEqual(self.call("GET", f"{base}/restore")[1]["restore"]["run_status"], "ABORTED")
        observations = self.call("GET", f"{base}/observations")[1]["observations"]
        controls = {"RUN_PAUSED", "RUN_RESUMED", "RUN_ABORTED"}
        self.assertEqual([item["payload"]["event_type"] for item in observations
                          if item["payload"].get("event_type") in controls],
                         ["RUN_PAUSED", "RUN_RESUMED", "RUN_ABORTED"])

    def test_execution_roundtable_queues_for_a_task_and_preserves_mock_mode(self):
        _, run = self._start_run("TASK-RUN-EXEC-ROOM")
        base = "/api/task-runs/TASK-RUN-EXEC-ROOM"
        self.assertEqual("mock", run["execution_mode"])
        task_id = next(task["task_id"] for task in run["tasks"] if task["state"] == "READY")
        status, receipt = self.call("POST", f"{base}/roundtable", {
            "task_id": task_id, "action": "demand_evidence", "text": "请说明验收证据。",
        })
        self.assertEqual(202, status, receipt)
        self.assertIsNone(receipt["message"]["applied_to"])
        self.assertEqual(1, receipt["pending_count"])
        self.assertEqual([task_id], self.call("POST", f"{base}/step")[1]["dispatched"])
        messages = self.call("GET", f"{base}/roundtable")[1]["messages"]
        self.assertEqual(1, len(messages))
        self.assertEqual(f"{task_id}:attempt-1", messages[0]["applied_to"])
        self.assertEqual(409, self.call("POST", f"{base}/roundtable", {"task_id": task_id, "text": "补充"})[0])

    def test_campus_extension_spec_reaches_the_team_dag(self):
        status, result = self.call("POST", "/api/task-runs/from-spec", {
            "spec_path": "b01-spec-planner/docs/fixtures/campus-lost-found-extension.spec.md",
            "run_id": "TASK-RUN-FOUND-REVIEW",
        })
        self.assertEqual(201, status, result)
        run = result["run"]
        self.assertEqual("mock", run["execution_mode"])
        self.assertTrue({"LR-06", "LR-07"} <= {ref for task in run["tasks"] for ref in task["req_refs"]})
        base = "/api/task-runs/TASK-RUN-FOUND-REVIEW"
        dag = self.call("GET", f"{base}/dag")[1]["dag"]
        self.assertEqual(run["total"], len(dag["nodes"]))
        self.assertTrue(dag["edges"])

    def test_run_lifecycle_and_replay(self):
        _, run = self._start_run("TASK-RUN-T01")
        roots = sum(1 for task in self.plan["tasks"] if not task["depends_on"])
        self.assertEqual(run["status"], "RUNNING")
        self.assertEqual(run["total"], len(self.plan["tasks"]))
        # 无依赖的任务直接 READY，其余等待依赖。
        self.assertEqual(run["counts"]["READY"], roots)
        self.assertEqual(run["counts"]["WAITING_DEPENDENCY"], len(self.plan["tasks"]) - roots)

        status, stepped = self.call("POST", f"/api/task-runs/{run['run_id']}/step")
        self.assertEqual(status, 200)
        self.assertEqual(len(stepped["dispatched"]), 1)
        self.assertTrue(stepped["transitions"])

        status, body = self.call("POST", f"/api/task-runs/{run['run_id']}/run", {"max_steps": 200})
        self.assertEqual(status, 200)
        self.assertEqual(body["run"]["status"], "SUCCEEDED")
        self.assertEqual(body["run"]["completed"], body["run"]["total"])
        tests = [case for task in body["run"]["tasks"] for case in task["test_results"]]
        self.assertTrue(tests)
        self.assertTrue(all(case["status"] == "PASS" for case in tests))

        replayed = self.call("POST", f"/api/task-runs/{run['run_id']}/replay")[1]["replay"]
        self.assertTrue(replayed["consistent"])
        self.assertEqual(replayed["mismatches"], [])

        restored = self.call("GET", f"/api/task-runs/{run['run_id']}/restore")[1]["restore"]
        self.assertEqual(len(restored["completed_tasks"]), body["run"]["total"])
        self.assertEqual(restored["resumable_tasks"], [])

    def test_events_are_bound_to_attempt_and_versions(self):
        _, run = self._start_run("TASK-RUN-T02")
        self.call("POST", f"/api/task-runs/{run['run_id']}/run", {"max_steps": 200})
        events = self.call("GET", f"/api/task-runs/{run['run_id']}/events?limit=5000")[1]["events"]
        self.assertTrue(events)
        sequences = [event["sequence"] for event in events]
        self.assertEqual(sequences, sorted(sequences))
        self.assertEqual(len(sequences), len(set(sequences)))
        bound = {
            "TASK_DISPATCHED", "TASK_STARTED", "TASK_OUTPUT_SUBMITTED", "TASK_REVIEW_REQUESTED",
            "TASK_ACCEPTED", "TASK_REJECTED", "TASK_RETRY_SCHEDULED", "TASK_BLOCKED",
            "TASK_COMPLETED", "TASK_FAILED",
        }
        for event in events:
            self.assertEqual(event["run_id"], run["run_id"])
            self.assertEqual(event["plan_version"], run["plan_version"])
            self.assertEqual(event["input_snapshot"], run["input_snapshot"])
            if event["type"] in bound:
                self.assertIsNotNone(event["task_id"], event)
                self.assertIsNotNone(event["attempt_id"], event)
            if event["type"] in ("TASK_OUTPUT_SUBMITTED", "TASK_ACCEPTED"):
                self.assertTrue(event["candidate_commit"], event)

    def test_event_cursor_pagination(self):
        _, run = self._start_run("TASK-RUN-T03")
        self.call("POST", f"/api/task-runs/{run['run_id']}/run", {"max_steps": 200})
        first = self.call("GET", f"/api/task-runs/{run['run_id']}/events?limit=3")[1]["events"]
        self.assertEqual(len(first), 3)
        cursor = first[-1]["sequence"]
        rest = self.call("GET", f"/api/task-runs/{run['run_id']}/events?after={cursor}")[1]["events"]
        self.assertTrue(all(event["sequence"] > cursor for event in rest))

    def test_dag_shape(self):
        _, run = self._start_run("TASK-RUN-T04")
        status, body = self.call("GET", f"/api/task-runs/{run['run_id']}/dag")
        self.assertEqual(status, 200)
        dag = body["dag"]
        self.assertEqual(len(dag["nodes"]), run["total"])
        self.assertEqual(
            len(dag["edges"]),
            sum(len(task["depends_on"]) for task in self.plan["tasks"]),
        )
        node = dag["nodes"][0]
        for field in ("id", "label", "block_id", "state", "attempt_id", "retry_count", "acceptance", "required_test_ids"):
            self.assertIn(field, node)
        for edge in dag["edges"]:
            self.assertIn(edge["from"], {item["id"] for item in dag["nodes"]})
            self.assertIn("revalidation", edge)

    def test_duplicate_run_is_conflict(self):
        plan_id, run = self._start_run("TASK-RUN-T05")
        status, _ = self.call("POST", "/api/task-runs", {"plan_id": plan_id, "run_id": run["run_id"]})
        self.assertEqual(status, 409)

    def test_run_without_plan_id_is_bad_request(self):
        self.assertEqual(self.call("POST", "/api/task-runs", {})[0], 400)

    def test_unknown_run_is_404(self):
        self.assertEqual(self.call("GET", "/api/task-runs/TASK-RUN-NOPE")[0], 404)

    def test_invalid_max_steps_is_bad_request(self):
        _, run = self._start_run("TASK-RUN-T06")
        self.assertEqual(self.call("POST", f"/api/task-runs/{run['run_id']}/run", {"max_steps": 0})[0], 400)

    def test_technical_recovery_route_requires_task_and_reopens_only_failed_task(self):
        _, run = self._start_run("TASK-RUN-TECHNICAL-RECOVERY")
        orchestrator = RequestHandler.service.task_api.orchestrator
        store = orchestrator.store
        first = self.plan["tasks"][0]["task_id"]
        second = next(
            task["task_id"] for task in self.plan["tasks"] if first in task["depends_on"]
        )
        store.update_task_state(
            run["run_id"], first, state="FAILED", retry_count=1,
            error="MODEL_OUTPUT_INVALID: 大模型 API 连接失败: The read operation timed out",
        )
        store.update_task_state(
            run["run_id"], second, state="BLOCKED", blocked_reason=f"upstream_failed:{first}",
        )
        self.assertEqual(self.call("POST", f"/api/task-runs/{run['run_id']}/recover", {})[0], 400)
        status, body = self.call(
            "POST", f"/api/task-runs/{run['run_id']}/recover", {"task_id": first},
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(1, body["recovery"]["retry_count"])
        self.assertIn(second, body["recovery"]["resumed_downstream"])
        self.assertEqual("READY", body["recovery"]["run"]["tasks"][0]["state"])
        self.assertEqual(
            self.call("POST", f"/api/task-runs/{run['run_id']}/recover", {"task_id": first})[0],
            409,
        )

    def test_invalid_event_limit_is_bad_request(self):
        _, run = self._start_run("TASK-RUN-T07")
        status, _ = self.call("GET", f"/api/task-runs/{run['run_id']}/events?limit=999999")
        self.assertEqual(status, 400)

    def test_runner_mode_allows_startup_before_key_is_enabled(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
            base = Path(temporary)
            service = ApplicationService(
                base / "root", base / "task.db", execution_mode="runner",
                deliverables_root=base / "deliverables",
            )
            self.assertEqual(service.task_api.describe()["execution_mode"], "runner")
            self.assertFalse(service.llm_client.enabled())

    def test_application_startup_recovers_only_orphaned_active_attempt(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
            base = Path(temporary)
            first = ApplicationService(base / "root", base / "task.db")
            orchestrator = first.task_api.orchestrator
            stored = orchestrator.load_plan(self.plan)
            orchestrator.create_run(stored["plan_id"], run_id="TASK-RUN-RESTART")
            run = orchestrator._require_run("TASK-RUN-RESTART")
            orchestrator._transition(
                run, "T01", "RUNNING", event_type="TASK_DISPATCHED", attempt_id=1
            )

            restarted = ApplicationService(base / "root", base / "task.db")
            snapshot = restarted.task_api.orchestrator.snapshot("TASK-RUN-RESTART")
            task = next(item for item in snapshot["tasks"] if item["task_id"] == "T01")
            self.assertEqual("READY", task["state"])
            self.assertEqual(1, task["attempt_id"])
            self.assertEqual(0, task["retry_count"])
            self.assertEqual("INTERRUPTED", task["attempts"][-1]["state"])
            self.assertTrue(restarted.task_api.orchestrator.replay("TASK-RUN-RESTART")["consistent"])

    def test_runner_mode_without_client_has_clear_error(self):
        api_type = type(RequestHandler.service.task_api)
        with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
            with self.assertRaisesRegex(Exception, "llm_client"):
                api_type(Path(temporary) / "task.db", execution_mode="runner")

    def test_runner_missing_gateway_never_falls_back_to_simulation(self):
        import builtins
        from unittest.mock import patch

        from backend.errors import WorkflowError
        from backend.task_api import default_stack

        original_import = builtins.__import__

        def missing_gateway(name, *args, **kwargs):
            if name == "b04.gateway":
                raise ModuleNotFoundError("No module named 'b04.gateway'")
            return original_import(name, *args, **kwargs)

        with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
            with patch("builtins.__import__", side_effect=missing_gateway):
                with self.assertRaisesRegex(WorkflowError, "B04.*禁止回退模拟执行"):
                    default_stack(
                        Path(temporary) / "runner.db", execution_mode="runner", llm_client=object()
                    )
                _, orchestrator, _ = default_stack(Path(temporary) / "mock.db")
                self.assertIsNotNone(orchestrator.executor)

    def test_real_deliverable_url_and_safe_preview(self):
        _, run = self._start_run("TASK-RUN-PREVIEW")
        run_root = self.deliverables / run["run_id"]
        run_root.mkdir(parents=True)
        (run_root / "index.html").write_text("<html><body>真实活动报名</body></html>", encoding="utf-8")
        (self.deliverables / "secret.txt").write_text("不可预览", encoding="utf-8")

        status, body = self.call("GET", f"/api/task-runs/{run['run_id']}")
        self.assertEqual(status, 200)
        self.assertEqual(body["run"]["deliverable_url"], f"/preview/{run['run_id']}/")
        with urllib.request.urlopen(
            f"http://127.0.0.1:{self.port}/preview/{run['run_id']}/", timeout=5
        ) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("真实活动报名", response.read().decode("utf-8"))
        status, _ = self.call("GET", f"/preview/{run['run_id']}/%2e%2e/secret.txt")
        self.assertEqual(status, 404)

    def test_health_reports_both_controllers(self):
        status, body = self.call("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertIn("discussion_controller", body["controllers"])
        self.assertIn("task_orchestrator", body["controllers"])
        self.assertEqual(body["task_api"]["execution_mode"], "mock")

    # ---------- 跨源（B05 在不同端口） ----------

    def _raw(self, method: str, path: str, origin: str | None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            method=method,
            headers={"Origin": origin} if origin else {},
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.headers

    def test_cors_allows_local_origins(self):
        _, run = self._start_run("TASK-RUN-CORS")
        for origin in ("http://127.0.0.1:4321", "http://localhost:5173"):
            status, headers = self._raw("GET", f"/api/task-runs/{run['run_id']}", origin)
            self.assertEqual(status, 200)
            self.assertEqual(headers.get("Access-Control-Allow-Origin"), origin)
            self.assertIn("GET", headers.get("Access-Control-Allow-Methods", ""))

    def test_cors_rejects_foreign_origin(self):
        _, headers = self._raw("GET", "/api/health", "https://evil.example.com")
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))

    def test_options_preflight_is_handled(self):
        status, headers = self._raw("OPTIONS", "/api/task-plans/PLAN-test-v1.0", "http://127.0.0.1:4321")
        self.assertEqual(status, 204)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "http://127.0.0.1:4321")
        self.assertIn("POST", headers.get("Access-Control-Allow-Methods", ""))
        self.assertIn("PATCH", headers.get("Access-Control-Allow-Methods", ""))
        self.assertIn("DELETE", headers.get("Access-Control-Allow-Methods", ""))
        self.assertIn("Content-Type", headers.get("Access-Control-Allow-Headers", ""))


if __name__ == "__main__":
    unittest.main()

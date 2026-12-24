from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import socket
import sqlite3
import subprocess
from threading import RLock
import sys
import time
import urllib.error
import urllib.request
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .adapters import ROLES, LocalAgentGateway, RequirementGateway
from .archived_history import archived_member, list_archived_runs
from .controller import DiscussionController
from .delivery import (
    DELIVERY_ENTRIES,
    DELIVERY_TYPES,
    FULL_WEB,
    frontend_version,
    sanitized_environment,
    write_text_atomic,
)
from .delivery_review import DeliveryReview
from .errors import PlanValidationError, RevisionConflict, WorkflowError
from .exporter import export_run
from .phase_bridge import apply_semantic_review
from .specification_review import design_document, requirements_document
from .llm import LLMConfig, OpenAICompatibleClient
from .prd import build_prd_document, export_prd
from .prd_brief import brief_document
from .prd_standard import standard_document
from .store import BlackboardStore
from .task_api import TaskApi
from .websocket import WorkflowEventHub, WebSocketClient, serve_websocket, websocket_accept
from .workflow_definition import PSEUDOCODE, STAGES, TRANSITIONS

B03_ROOT = Path(__file__).resolve().parents[2] / "b03"
if str(B03_ROOT) not in sys.path:
    sys.path.insert(0, str(B03_ROOT))
from b03_implementation.conversation import ConversationStore  # noqa: E402


def workbench_data(root: Path) -> Path:
    """Keep archive imports intact when this checkout switches back to main."""
    data = root / "data"
    separate = data / "main"
    db = data / "task-state.db"
    if (separate / "task-state.db").is_file():
        return separate
    if db.is_file():
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            marker = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='imported_cases'"
            ).fetchone()
            if marker and conn.execute("SELECT 1 FROM imported_cases LIMIT 1").fetchone():
                return separate
    return data


class ApplicationService:
    def __init__(
        self,
        root: Path,
        task_root: Path | None = None,
        frontend_root: Path | None = None,
        *,
        execution_mode: str = "mock",
        deliverables_root: Path | None = None,
        llm_config: LLMConfig | None = None,
    ):
        self.root = root
        data = self.data_dir = workbench_data(root) if task_root is None else root / "data"
        if data != root / "data" and deliverables_root is None:
            deliverables_root = root.parent / "work" / "main" / "deliverables"
        # B02 is the single HTTP origin for the integrated demo.  The built
        # B05 bundle lives beside this package in ``frontend/dist`` and is
        # served by the same process, so the browser needs only port 7100.
        self.frontend_root = (frontend_root or root.parent / "frontend" / "dist").resolve()
        # DEL-03：进程可观测元数据。均可通过环境变量/参数覆盖，默认不改变旧启动行为。
        self.started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.process_id = os.getpid()
        self.cwd = str(Path.cwd())
        self.version = os.environ.get("B02_VERSION", "dev")
        self.restart_report: dict[str, Any] = {"recovered_runs": [], "stale_processes": []}
        self.events = WorkflowEventHub()
        # A new workbench must not inherit a developer's CLI credentials.
        self.llm_client = OpenAICompatibleClient(llm_config or LLMConfig(base_url="", model=""))
        self.conversation = ConversationStore(data / "conversation.db")
        from b03_implementation.baseline_history import BaselineHistory  # type: ignore[import-not-found]

        self.baseline_history = BaselineHistory(data / "baseline-history.db")
        # runner 与讨论共用同一个模型客户端；Key 仍可由页面在启动后启用。
        self.task_api = TaskApi(
            task_root or (data / "task-state.db"),
            execution_mode=execution_mode,
            llm_client=self.llm_client,
            deliverables_root=deliverables_root,
        )
        self.observation_store = self.task_api.observation
        self.llm_client.set_model_call_recorder(self.observation_store.record_model_call)
        self.llm_client.on_response_headers = lambda context: self.task_api.orchestrator.record_progress(
            {"run_id": context["run_id"], "task_id": context["node_id"], "attempt_id": context["attempt_id"]},
            "receive", {},
        )
        # 服务刚启动，旧进程留下的 RUNNING/REVIEWING 已没有执行者；只在此处
        # 回收，避免正常 step 把正在同步执行的任务误判为孤儿。
        for persisted_run in self.task_api.store.list_runs():
            recovered = self.task_api.orchestrator.recover_interrupted(persisted_run["run_id"])
            if recovered:
                self.restart_report["recovered_runs"].append(persisted_run["run_id"])
        # 旧登记无法证明当前 PID 的归属，绝不依据持久化的 PID 结束进程。
        self.runtime_lock = RLock()
        self.runtime_children: dict[str, subprocess.Popen] = {}
        for stale in self.task_api.process_registry.list():
            self.restart_report["stale_processes"].append({
                "run_id": stale["run_id"], "status": "ownership_unverified",
            })
            self.task_api.process_registry.unregister(stale["run_id"])

        # 复用 A 的 on_event 钩子：同一事件既推 WebSocket，也写观测投影。
        from .observation_bridge import make_discussion_observer

        discussion_observer = make_discussion_observer(self.observation_store)

        def _publish_and_observe(run: dict, event: dict) -> None:
            self.events.publish(run, event)
            discussion_observer(run, event)

        self.controller = DiscussionController(
            BlackboardStore(data),
            agents=LocalAgentGateway(self.llm_client),
            requirements=RequirementGateway(self.llm_client),
            on_event=_publish_and_observe,
            conversation=self.conversation,
            baseline_history=self.baseline_history,
            observation_store=self.observation_store,
        )

    def delete_history(self, entries: Any) -> dict:
        if not isinstance(entries, list) or not entries:
            raise WorkflowError("请选择要删除的历史记录。")
        removers = {"discussion": self.controller.delete_run, "task": self.task_api.delete_run}
        targets: set[tuple[str, str]] = set()
        ordered: list[tuple[str, str]] = []
        for index, entry in enumerate(entries, 1):
            if not isinstance(entry, dict):
                raise WorkflowError(f"第 {index} 项历史记录格式无效。")
            kind, run_id = entry.get("kind"), entry.get("run_id")
            if not isinstance(kind, str) or kind not in removers or not isinstance(run_id, str) or not run_id.strip():
                raise WorkflowError(f"第 {index} 项需要有效的记录类型和运行编号。")
            reference = (kind, run_id)
            if reference not in targets:
                targets.add(reference)
                ordered.append(reference)

        result: dict[str, list[dict]] = {"deleted": [], "missing": [], "failed": []}
        for kind, run_id in ordered:
            record = {"kind": kind, "run_id": run_id}
            try:
                removers[kind](run_id)
            except WorkflowError as error:
                if error.status == 404:
                    result["missing"].append(record)
                else:
                    result["failed"].append({**record, "status": error.status, "error": str(error)})
            except Exception as error:
                result["failed"].append({**record, "status": 500, "error": f"{type(error).__name__}: {error}"})
            else:
                result["deleted"].append(record)
        return result


class B02HTTPServer(ThreadingHTTPServer):
    # 静态资源、快照和增量事件可能同时建立连接，给并发打开的工作台留出排队空间。
    request_queue_size = 64
    # ``HTTPServer.allow_reuse_address = 1`` 在 Windows 上等于 ``SO_REUSEADDR``，
    # 允许多个进程同时绑定同一端口而不报错；旧进程会继续接走请求，
    # 导致"重启后代码未生效"的假象。这里显式关闭，端口被占时直接失败。
    allow_reuse_address = False

    def __init__(self, address, handler_class):
        self._requested_port = address[1]
        super().__init__(address, handler_class)

    def server_bind(self) -> None:
        try:
            super().server_bind()
        except OSError as error:
            raise SystemExit(
                f"端口 {self._requested_port} 已被占用，请先停止旧进程再启动: {error}"
            ) from error


class RequestHandler(BaseHTTPRequestHandler):
    service: ApplicationService

    # 保留本机跨源访问，方便可选的 Vite 热更新模式；正式运行时 B05
    # 与 B02 同源，不需要跨源请求。
    CORS_ALLOWED_ORIGIN_PATTERN = re.compile(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$")

    def _cors_origin(self) -> str | None:
        origin = self.headers.get("Origin", "")
        return origin if self.CORS_ALLOWED_ORIGIN_PATTERN.match(origin) else None

    def _local_request(self) -> bool:
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        return (self.client_address[0] in ("127.0.0.1", "::1")
                and bool(re.fullmatch(r"(localhost|127\.0\.0\.1)(:\d+)?", host))
                and self.headers.get("Sec-Fetch-Site", "same-origin") in ("same-origin", "none")
                and (not origin or urlparse(origin).netloc == host))

    def _send_cors_headers(self) -> None:
        origin = self._cors_origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept")
            self.send_header("Access-Control-Max-Age", "600")

    def _json(self, value: Any, status: int = 200) -> None:
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_cors_headers()
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            # The browser can cancel a pending read when switching histories.
            self.close_connection = True

    def do_OPTIONS(self) -> None:
        """预检请求：只回 CORS 头，不做任何业务处理。"""
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self._send_cors_headers()
        self.end_headers()

    def _payload(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 1_000_000:
            raise WorkflowError("请求内容过大。", 413)
        if not length:
            return {}
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except json.JSONDecodeError as error:
            raise WorkflowError("请求必须是合法 JSON。") from error
        if not isinstance(payload, dict):
            raise WorkflowError("请求体必须是 JSON 对象。")
        return payload

    def _query(self) -> dict:
        return parse_qs(urlparse(self.path).query)

    def _error(self, error: Exception) -> None:
        if isinstance(error, (RevisionConflict, PlanValidationError)):
            self._json({"error": error.error_body}, error.status)
        elif isinstance(error, WorkflowError):
            self._json({"error": str(error)}, error.status)
        elif hasattr(error, "http_status"):
            # B03 领域错误自带 HTTP 映射（VersionConflict=409、NotFound=404 等）。
            self._json({"error": str(error)}, int(getattr(error, "http_status")))
        elif error.__class__.__name__ in ("GatewayError",):
            # B04 执行契约不满足属于客户端请求错误。
            self._json({"error": str(error)}, 400)
        else:
            self._json({"error": f"{type(error).__name__}: {error}"}, 500)

    def _health_payload(self) -> dict[str, Any]:
        """旧字段原样保留；新增进程元数据供受控重启与交付说明使用。"""
        service = self.service
        return {
            "status": "ok",
            "block": "B02",
            "role": "WorkflowAgent",
            "controllers": ["discussion_controller", "task_orchestrator"],
            "websocket": "/ws/runs/{run_id}",
            "task_api": service.task_api.describe(),
            "llm": service.llm_client.config.public(),
            # DEL-03 增量字段
            "pid": service.process_id,
            "cwd": service.cwd,
            "started_at": service.started_at,
            "version": service.version,
            "log_path": getattr(service, "log_path", None),
            "restart_state": service.restart_report,
            "processes": service.task_api.process_registry.list(),
            "frontend": frontend_version(service.frontend_root),
        }

    def do_GET(self) -> None:
        try:
            path = urlparse(self.path).path
            query = self._query()
            service = self.service
            if path == "/api/repairs":
                if not self._local_request():
                    self._json({"error":"local only"},403)
                    return
                from .repair_job import ROOT, RepairState
                store = RepairState(ROOT)
                job_id = query.get("id", [""])[0]
                if job_id and not re.fullmatch("[a-f0-9]{32}", job_id):
                    self._json({"error": "无效的修复编号"}, 400)
                    return
                try:
                    jobs = [store.read(job_id)] if job_id else store.recent()
                except KeyError:
                    self._json({"error": "找不到修复记录"}, 404)
                    return
                for j in jobs:
                    if j["status"]=="APPROVAL" and time.time()>=j.get("expires",j["deadline"]):
                        j["decision"]="expired"
                        j["status"]="BLOCKED"
                self._json({"docker_at_start": os.environ.get("PREVIEW_DOCKER_VERSION"), "jobs":[{key:j.get(key) for key in ("id","status","round","max_rounds","project","deadline","events","operation","decision","expires","fault","binding")} for j in jobs]})
                return
            if path in ("/api/health", "/health"):
                self._json(self._health_payload())
                return
            if path == "/api/frontend/version":
                self._json(frontend_version(service.frontend_root))
                return
            if path == "/api/delivery/types":
                self._json({
                    "types": list(DELIVERY_TYPES),
                    "default": "exe",
                    "entries": {key: list(value) for key, value in DELIVERY_ENTRIES.items()},
                })
                return
            if path == "/api/runtime/processes":
                self._json({"processes": service.task_api.process_registry.list()})
                return
            if path == "/api/workflow":
                self._json({"stages": STAGES, "transitions": TRANSITIONS, "pseudocode": PSEUDOCODE, "roles": list(ROLES)})
                return
            if path == "/api/llm/config":
                self._json({"llm": service.llm_client.config.public()})
                return
            if path == "/api/runs":
                self._json({"runs": service.controller.store.list()})
                return
            if path == "/api/history/archives":
                self._json({"archives": list_archived_runs(service.root.parent)})
                return
            if path.startswith("/history-archives/"):
                self._archived_file(path)
                return
            if path.startswith("/preview/"):
                self._preview(path)
                return
            parts = path.strip("/").split("/")
            if len(parts) == 3 and parts[:2] == ["ws", "runs"]:
                self._websocket(parts[2])
                return
            if len(parts) == 3 and parts[:2] == ["api", "runs"]:
                self._json({"run": service.controller.get(parts[2]), "supports_resume_only": True})
                return
            if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "prd":
                self._json({"prd": build_prd_document(service.controller.get(parts[2]))})
                return
            if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] in ("design-spec", "specification-review"):
                run, spec = service.controller.design_snapshot(parts[2], require_spec=parts[3] == "design-spec")
                saved_review = run["blackboard"].get("semantic_review")
                if spec and saved_review:
                    spec = apply_semantic_review(spec, saved_review)
                if parts[3] == "design-spec":
                    self._json({"design_spec": spec, "source_run_id": parts[2]})
                else:
                    prd = build_prd_document(run)
                    brief = brief_document(prd, run["blackboard"])
                    self._json({
                        "run_id": run["run_id"],
                        "prd": prd,
                        "requirements": requirements_document(run, prd=prd),
                        "brief": brief,
                        "standard": standard_document(prd, run["blackboard"], brief),
                        "design": design_document(spec) if spec else None,
                        "design_baseline": spec["baseline"] if spec else None,
                        "completion_check": service.controller.completion_check(run["run_id"]),
                    })
                return
            if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "visualization":
                run = service.controller.get(parts[2])
                self._json({
                    "visual_history": run["blackboard"].get("visual_history", []),
                    "scorecard": run["blackboard"].get("scorecard", []),
                    "clarification_history": run["blackboard"].get("clarification_history", []),
                })
                return
            if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "replay":
                self._json({"replay": service.controller.replay(parts[2])})
                return
            if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "observations":
                self._json(service.task_api.task_observations(parts[2], query))
                return
            if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "messages":
                self._json({"messages": service.controller.list_messages(parts[2])})
                return
            if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "issues":
                self._json(service.controller.list_discussion_issues(unquote(parts[2])))
                return
            if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "readiness":
                self._json({"completion_check": service.controller.completion_check(unquote(parts[2]))})
                return
            if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "interventions":
                self._json(service.controller.intervention_log(unquote(parts[2])))
                return

            if len(parts) == 4 and parts[:2] == ["api", "delivery"] and re.fullmatch(r"[A-Z0-9-]+", parts[2]):
                run_id, action = parts[2], parts[3]
                api = service.task_api
                descriptor = api.delivery_descriptor(run_id)
                if action == "manifest":
                    manifest_path = descriptor["run_root"] / "_package" / "MANIFEST.json"
                    if not manifest_path.is_file():
                        self._json({"error": "尚未生成交付清单，请先打包。"}, 404)
                    else:
                        self._json(json.loads(manifest_path.read_text(encoding="utf-8")))
                    return
                if action == "notes":
                    self._json({"run_id": run_id, "notes": api.notes_document(run_id)})
                    return
                if action == "package":
                    package = descriptor["run_root"] / "_package" / "source.zip"
                    if not package.is_file():
                        self._json({"error": "尚未生成源码包，请先打包。"}, 404)
                    else:
                        self._send_file(package)
                    return
            if self._task_get(parts, query):
                return
            if path.startswith("/api/"):
                self._json({"error": "API endpoint not found"}, 404)
                return
            self._static(path)
        except Exception as error:
            self._error(error)

    def _task_get(self, parts: list[str], query: dict[str, list[str]]) -> bool:
        """任务编排只读接口；返回 True 表示已处理。"""
        api = self.service.task_api
        if len(parts) == 4 and parts[:2] == ["api", "task-runs"] and parts[3] == "project-records":
            if not self._local_request():
                raise WorkflowError("项目档案仅限本机工作台下载。", 403)
            from .project_records import project_records
            revision = query.get("revision", [""])[0]
            body = project_records(api, self.service.controller, parts[2], revision)
            self._send_file_bytes(f"{parts[2]}-{revision[:12]}.zip", body, attachment=True)
            return True
        if len(parts) == 4 and parts[:2] == ["api", "task-runs"] and parts[3] == "acceptance":
            self._json({"review": DeliveryReview(api).read(parts[2])})
            return True
        if parts[:2] == ["api", "task-plans"]:
            if len(parts) == 2:
                self._json(api.list_plans())
                return True
            if len(parts) == 3:
                self._json(api.get_plan(unquote(parts[2]), latest=query.get("latest") == ["true"]))
                return True
            return False
        if parts[:2] != ["api", "task-runs"]:
            return False
        if len(parts) == 2:
            self._json(api.list_runs())
            return True
        run_id = parts[2] if len(parts) > 2 else ""
        if len(parts) == 3:
            self._json(api.get_run(run_id))
            return True
        if len(parts) == 4:
            suffix = parts[3]
            if suffix == "download":
                filename, body = api.download_run_package(run_id)
                self._send_file_bytes(filename, body, attachment=True)
                return True
            if suffix == "roundtable":
                self._json(api.execution_messages(run_id))
                return True
            if suffix == "events":
                self._json(api.events(run_id, query))
                return True
            if suffix == "dag":
                self._json(api.dag(run_id))
                return True
            if suffix == "restore":
                self._json(api.restore(run_id))
                return True
            if suffix == "observations":
                self._json(api.task_observations(run_id, query))
                return True
            if suffix == "model-calls":
                self._json(api.model_calls(run_id, query))
                return True
        return False

    def _websocket(self, run_id: str) -> None:
        if self.headers.get("Upgrade", "").lower() != "websocket":
            raise WorkflowError("该地址需要 WebSocket Upgrade 连接。")
        client_key = self.headers.get("Sec-WebSocket-Key", "")
        if not client_key:
            raise WorkflowError("WebSocket 握手缺少 Sec-WebSocket-Key。")
        run = self.service.controller.get(run_id)
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", websocket_accept(client_key))
        self.end_headers()
        self.close_connection = True
        serve_websocket(WebSocketClient(self.connection, self.rfile), self.service.events, run)

    def do_POST(self) -> None:
        try:
            path = urlparse(self.path).path
            payload = self._payload()
            controller = self.service.controller
            if path == "/api/history/delete":
                self._json(self.service.delete_history(payload.get("entries")))
                return
            if path=="/api/repairs/decision":
                host=self.headers.get("Host","")
                if (self.client_address[0]!="127.0.0.1" or not re.fullmatch(r"(localhost|127\.0\.0\.1)(:\d+)?",host)
                        or self.headers.get("Origin")!="http://"+host):
                    self._json({"error":"local origin required"},403)
                    return
                from .repair_job import ROOT,RepairState,execute
                if (set(payload)!={"id","operation","token","choice"} or not all(isinstance(v,str) and v for v in payload.values())
                        or payload["choice"] not in ("approve","reject")):
                    self._json({"error":"invalid decision"},400)
                    return
                try:
                    job=RepairState(ROOT).read(payload["id"])
                    if job["status"]!="APPROVAL" or job["operation"]!=payload["operation"]:
                        raise PermissionError("stale")
                    result=execute(Path(job["config_path"]),resume=job["id"],**{payload["choice"]:payload["token"]})
                    self._json({"status":result["status"]})
                except (ValueError,KeyError,OSError,RuntimeError):
                    self._json({"error":"invalid, expired, rejected or busy"},409)
                return
            if path == "/api/runs":
                run = controller.create_run(
                    str(payload.get("idea") or ""),
                    str(payload.get("constraints") or ""),
                    str(payload.get("scenario") or "normal"),
                    int(payload.get("max_rounds") or 2),
                    str(payload.get("mode") or "full"),
                )
                self._json({"run": run}, 201)
                return
            if self._task_post(path, payload):
                return
            parts = path.strip("/").split("/")
            if len(parts) == 5 and parts[:2] == ["api", "runs"] and parts[3] == "issues" and parts[4] == "continue":
                run = controller.continue_with_issues(unquote(parts[2]), payload)
                self._json({"run": run})
                return
            if len(parts) == 5 and parts[:2] == ["api", "runs"] and parts[3] == "semantic-risks" and parts[4] == "accept":
                self._json(controller.accept_semantic_risks(unquote(parts[2]), payload))
                return
            if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "append":
                run = controller.append_discussion(unquote(parts[2]), payload)
                self._json({"run": run})
                return
            if len(parts) == 4 and parts[:2] == ["api", "runs"]:
                run_id, action = parts[2], parts[3]
                if action == "messages":
                    message = controller.add_message(run_id, str(payload.get("content") or ""))
                elif action == "roundtable":
                    message = controller.add_roundtable_message(
                        run_id,
                        str(payload.get("action") or ""),
                        str(payload.get("text") or payload.get("content") or ""),
                        payload.get("target_role"),
                        str(payload.get("role") or "产品经理"),
                        opponent_role=payload.get("opponent_role"),
                        ref_id=payload.get("ref_id"),
                    )
                else:
                    message = None
                if message is not None:
                    self._json({
                        "queued": True,
                        "message_id": message["message_id"],
                        "pending_count": self.service.conversation.pending_count(run_id),
                        "message": message,
                    }, 202)
                    return
                if action == "clarify":
                    run = controller.clarify(run_id, payload.get("answer"))
                    self._json({
                        "questions": run["blackboard"].get("open_questions", []),
                        "history": run["blackboard"].get("clarification_history", []),
                    })
                    return
                if action == "refine-design":
                    self._json({"design_spec": controller.refine_design(run_id)})
                    return
                if action == "semantic-review":
                    self._json({"design_spec": controller.semantic_review(run_id)})
                    return
                if action == "step":
                    run = controller.step(run_id, expected_event_id=payload.get("expected_event_id"), decision=payload.get("decision"))
                elif action == "until-control-point":
                    run = controller.run_until_control_point(run_id)
                elif action == "pause":
                    run = controller.pause(run_id)
                elif action == "resume":
                    run = controller.resume(run_id)
                elif action == "recover":
                    run = controller.recover(run_id, str(payload.get("expected_event_id") or ""), resume_only=payload.get("resume_only") is True)
                elif action == "human-decision":
                    run = controller.resolve_human_decision(run_id, str(payload.get("decision") or ""))
                elif action == "confirm":
                    roles = payload.get("roles")
                    run = controller.confirm_requirements(run_id, roles if roles else None)
                elif action == "export":
                    run = controller.get(run_id)
                    self._json(export_run(run, controller.replay(run_id), str(payload.get("format") or "json")))
                    return
                elif action == "export-discussion":
                    archive = controller.discussion_archive(run_id, payload.get("revision"))
                    self._json({"filename": f"{run_id}_r{archive['revision']}_discussion.json",
                                "mime": "application/json;charset=utf-8",
                                "content": json.dumps(archive, ensure_ascii=False, indent=2, sort_keys=True)})
                    return
                elif action == "export-prd":
                    self._json(export_prd(controller.get(run_id), str(payload.get("format") or "markdown")))
                    return
                else:
                    self._json({"error": "API endpoint not found"}, 404)
                    return
                self._json({"run": run})
                return
            self._json({"error": "API endpoint not found"}, 404)
        except Exception as error:
            self._error(error)

    def do_PATCH(self) -> None:
        try:
            parts = urlparse(self.path).path.strip("/").split("/")
            if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "prd":
                run = self.service.controller.update_prd(parts[2], self._payload())
                self._json({"run": run, "prd": build_prd_document(run)})
                return
            if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "max-rounds":
                payload = self._payload()
                run = self.service.controller.update_max_rounds(unquote(parts[2]), payload.get("max_rounds"))
                self._json({"run": run})
                return
            if len(parts) == 5 and parts[:2] == ["api", "runs"] and parts[3] == "design-decisions":
                updated = self.service.controller.override_design_decision(
                    unquote(parts[2]),
                    unquote(parts[4]),
                    self._payload(),
                )
                self._json({"design_spec": updated, "baseline": updated.get("baseline")})
                return
            if len(parts) == 3 and parts[:2] == ["api", "task-plans"]:
                self._json(self.service.task_api.edit_plan(unquote(parts[2]), self._payload()))
                return
            self._json({"error": "API endpoint not found"}, 404)
        except Exception as error:
            self._error(error)

    def do_DELETE(self) -> None:
        try:
            parts = urlparse(self.path).path.strip("/").split("/")
            if len(parts) == 3 and parts[:2] == ["api", "runs"]:
                self._json(self.service.controller.delete_run(unquote(parts[2])))
                return
            if len(parts) == 3 and parts[:2] == ["api", "task-runs"]:
                self._json(self.service.task_api.delete_run(unquote(parts[2])))
                return
            self._json({"error": "API endpoint not found"}, 404)
        except Exception as error:
            self._error(error)

    def _task_post(self, path: str, payload: dict) -> bool:
        """任务编排写接口；返回 True 表示已处理。"""
        api = self.service.task_api
        parts = path.strip("/").split("/")
        if path == "/api/llm/config":
            fields = ("base_url", "model", "api_key", "timeout_seconds", "enabled", "max_output_tokens", "extra_body")
            changes = {key: payload[key] for key in fields if key in payload}
            if "enabled" in changes:
                changes["enabled"] = bool(changes["enabled"])
            self.service.llm_client.configure(**changes)
            self._json({"llm": self.service.llm_client.config.public()})
            return True
        if path == "/api/task-plans/load":
            self._json(api.load_plan(payload), 201)
            return True
        if len(parts) == 4 and parts[:2] == ["api", "task-plans"] and parts[3] == "rederive":
            self._json(api.rederive(unquote(parts[2]), payload))
            return True
        if path == "/api/task-runs":
            self._json(api.create_run(payload), 201)
            return True
        if path == "/api/task-runs/from-spec":
            # 讨论来源只能由下方的确认流程签入，导入请求不接受外部归档指针。
            self._json(api.create_run_from_spec({**payload, "source_metadata": None}), 201)
            return True
        if path == "/api/task-runs/from-discussion":
            discussion_run_id = str(payload.get("discussion_run_id") or "")
            spec, source = self.service.controller.development_snapshot(discussion_run_id)
            self._json(api.create_run_from_spec({
                **payload,
                "spec": spec,
                "spec_path": None, "spec_text": None,
                "source_metadata": source,
            }), 201)
            return True
        if len(parts) == 4 and parts[:2] == ["api", "delivery"] and re.fullmatch(r"[A-Z0-9-]+", parts[2]):
            run_id, action = parts[2], parts[3]
            if action == "scaffold":
                try:
                    port = int(payload.get("port", 5000))
                except (TypeError, ValueError) as error:
                    raise WorkflowError("port 必须是整数。", 400) from error
                self._json(api.generate_scaffold(
                    run_id,
                    overwrite=bool(payload.get("overwrite", False)),
                    port=port,
                ), 201)
                return True
            if action == "package":
                self._json(api.package_delivery(run_id), 201)
                return True
        if path in {"/api/runtime/start", "/api/runtime/stop", "/api/runtime/restart"}:
            with self.service.runtime_lock:
                if path.endswith("/start"):
                    self._json(self._runtime_start(payload), 201)
                elif path.endswith("/stop"):
                    self._json(self._runtime_stop(payload))
                else:
                    self._json(self._runtime_restart(payload))
            return True
        if len(parts) == 3 and parts[:2] == ["api", "task-plans"]:
            return False
        if len(parts) == 4 and parts[:2] == ["api", "task-runs"]:
            run_id, action = unquote(parts[2]), parts[3]
            if action == "acceptance":
                self._json(DeliveryReview(api).change(run_id, payload))
                return True
            if action == "program-run":
                self._json(api.create_program_run(run_id), 200)
                return True
            if action == "roundtable":
                self._json(api.queue_execution_message(run_id, payload), 202)
                return True
            if action in ("pause", "resume", "abort"):
                self._json(api.control_run(run_id, action))
                return True
            if action == "step":
                self._json(api.step(run_id, payload))
                return True
            if action == "run":
                self._json(api.run(run_id, payload))
                return True
            if action == "replay":
                self._json(api.replay(run_id))
                return True
            if action == "recover":
                self._json(api.recover(run_id, payload))
                return True
        return False

    def _archived_file(self, path: str) -> None:
        parts = path.split("/", 3)
        if len(parts) != 4:
            raise WorkflowError("归档文件不存在。", 404)
        _, _, archive_name, member = parts
        body, content_type = archived_member(self.service.root.parent, unquote(archive_name), unquote(member))
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", (
            "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
            "style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'"
        ))
        self._send_cors_headers()
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            self.close_connection = True

    def _spawn_runtime(
        self,
        run_id: str,
        *,
        host: str,
        port: int,
        cwd: Path,
    ) -> dict[str, Any]:
        """按归属令牌启动生成项目后端，并在返回前完成健康检查。"""
        api = self.service.task_api
        registry = api.process_registry
        cwd = Path(cwd).resolve()
        if not cwd.is_dir():
            raise WorkflowError(f"项目目录不存在: {cwd}", 404)
        if host != "127.0.0.1" or not 1 <= port <= 65535:
            raise WorkflowError("本地预览仅使用 127.0.0.1 和有效端口。", 400)
        with socket.socket() as probe:
            try:
                probe.bind((host, port))
            except OSError as exc:
                raise WorkflowError(f"端口 {port} 已占用，请更换端口。", 409) from exc
        # 此预览环境中只允许启动随平台提供的标准库示例。隔离执行器接入前，
        # 禁止从项目目录导入模型生成的后端或依赖。
        from .fullstack_scaffold import build_fullstack_scaffold
        template = build_fullstack_scaffold("preview")["backend/app.py"]
        source = cwd / "backend" / "app.py"
        if not source.is_file() or source.read_text(encoding="utf-8") != template:
            raise WorkflowError("本地预览仅启动内置任务管理示例。自定义后端需在隔离环境中运行。", 409)
        argv = [
            sys.executable, "-I", "-S", "backend/app.py",
            "--host", host, "--port", str(port),
            "--db", str(cwd / "data" / "tasks.sqlite3"),
            "--frontend-dir", str(cwd / "frontend"),
        ]
        log_path = cwd / "data" / "runtime.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handle = log_path.open("ab", buffering=0)
        options: dict[str, Any] = {
            "cwd": str(cwd),
            "stdout": handle,
            "stderr": subprocess.STDOUT,
            "env": sanitized_environment(),
        }
        if sys.platform == "win32":
            options["creationflags"] = subprocess.CREATE_NO_WINDOW
        else:
            options["start_new_session"] = True
        try:
            process = subprocess.Popen(argv, **options)
        except OSError as error:
            handle.close()
            raise WorkflowError(f"生成项目后端启动失败: {error}", 500) from error
        handle.close()
        self.service.runtime_children[run_id] = process
        entry = registry.register(
            run_id,
            pid=process.pid,
            argv=argv,
            cwd=str(cwd),
            host=str(host),
            port=int(port),
            log_path=str(log_path),
        )
        health_url = f"http://{host}:{port}/api/health"
        deadline = time.time() + 20.0
        healthy = False
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(health_url, timeout=1) as response:
                    healthy = response.status == 200
            except (OSError, urllib.error.URLError, ValueError):
                healthy = False
            if healthy:
                break
            if process.poll() is not None:
                break
            time.sleep(0.3)
        if not healthy:
            exit_code = process.poll()
            stopped = self._stop_preview(run_id)
            raise WorkflowError(
                "生成项目后端健康检查未通过，已停止进程树。"
                f"退出码: {exit_code}；停止状态: {stopped['status']}；日志: {log_path}",
                500,
            )
        return {"process": entry, "health_url": health_url}

    def _runtime_start(self, payload: dict[str, Any]) -> dict[str, Any]:
        api = self.service.task_api
        run_id = str(payload.get("run_id") or "")
        descriptor = api.delivery_descriptor(run_id)
        if descriptor["delivery_type"] != FULL_WEB:
            raise WorkflowError("只有完整前后端项目可以启动受控后端。", 400)
        if descriptor["runtime"]:
            raise WorkflowError("该项目已有受管进程，请先停止或重启。", 409)
        host = str(payload.get("host") or "127.0.0.1")
        try:
            port = int(payload.get("port") or api.process_registry.allocate_port(host))
        except (TypeError, ValueError) as error:
            raise WorkflowError("port 必须是整数。", 400) from error
        return self._spawn_runtime(run_id, host=host, port=port, cwd=descriptor["run_root"])

    def _stop_preview(self, run_id: str) -> dict[str, Any]:
        child = self.service.runtime_children.get(run_id)
        entry = self.service.task_api.process_registry.get(run_id)
        if not child or not entry or child.pid != entry["pid"]:
            raise WorkflowError("无法确认进程归属，未执行停止。", 409)
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=10)
        self.service.runtime_children.pop(run_id, None)
        self.service.task_api.process_registry.unregister(run_id)
        return {"status": "confirmed", "run_id": run_id, "pid": child.pid}

    def _runtime_stop(self, payload: dict[str, Any]) -> dict[str, Any]:
        api = self.service.task_api
        run_id = str(payload.get("run_id") or "")
        token = str(payload.get("owner_token") or "")
        if not token:
            raise WorkflowError("停止受管进程必须提供 owner_token。", 400)
        if api.process_registry.get(run_id) is None:
            raise WorkflowError("该项目没有受管进程。", 404)
        if not api.process_registry.verify_owner(run_id, token):
            raise WorkflowError("owner_token 不匹配，拒绝停止该进程。", 403)
        return self._stop_preview(run_id)

    def _runtime_restart(self, payload: dict[str, Any]) -> dict[str, Any]:
        api = self.service.task_api
        run_id = str(payload.get("run_id") or "")
        token = str(payload.get("owner_token") or "")
        entry = api.process_registry.get(run_id)
        if entry is None:
            raise WorkflowError("该项目没有受管进程，请先启动。", 404)
        if not token or not api.process_registry.verify_owner(run_id, token):
            raise WorkflowError("owner_token 不匹配，拒绝重启该进程。", 403)
        stopped = self._stop_preview(run_id)
        if stopped["status"] != "confirmed":
            raise WorkflowError(f"旧进程未确认停止，取消重启: {stopped}", 409)
        return self._spawn_runtime(
            run_id,
            host=str(entry.get("host") or "127.0.0.1"),
            port=int(entry["port"]),
            cwd=Path(entry["cwd"]),
        )

    def _preview(self, path: str) -> None:
        """在同一端口提供真实 runner 产物；拒绝伪造 run_id 与目录穿越。"""
        decoded = unquote(path)
        parts = decoded.split("/", 3)
        run_id = parts[2] if len(parts) >= 3 else ""
        relative = parts[3] if len(parts) == 4 and parts[3] else "index.html"
        if not re.fullmatch(r"[A-Z0-9-]+", run_id):
            self._json({"error": "Resource not found"}, 404)
            return
        self.service.task_api.get_run(run_id)
        deliverables = self.service.task_api.deliverables_root
        run_root = (deliverables / run_id).resolve()
        try:
            run_root.relative_to(deliverables)
            file_path = (run_root / relative).resolve()
            inside_run = file_path.relative_to(run_root)
            private_parts = {".b06-evidence", ".runtime", "_package", "data"}
            if inside_run.parts and inside_run.parts[0].casefold() in private_parts:
                raise ValueError("private artifact")
            if file_path.name.rstrip(". ").casefold().endswith(".exe"):
                raise ValueError("executable downloads require acceptance")
        except ValueError:
            self._json({"error": "Resource not found"}, 404)
            return
        if not file_path.is_file():
            self._json({"error": "Resource not found"}, 404)
            return
        self._send_file(file_path)

    def _static(self, path: str) -> None:
        relative = "index.html" if path in ("", "/") else path.lstrip("/")
        file_path: Path | None = None

        # Prefer the production B05 bundle.  Resolve and constrain the path
        # before reading it so an URL cannot escape the build directory.
        frontend_root = self.service.frontend_root
        candidate = (frontend_root / relative).resolve()
        try:
            candidate.relative_to(frontend_root)
        except ValueError:
            candidate = frontend_root / "__invalid__"
        if candidate.is_file():
            file_path = candidate
        elif frontend_root.is_dir() and Path(relative).suffix == "":
            # SPA fallback for client-side routes.
            index = frontend_root / "index.html"
            if index.is_file():
                file_path = index

        # Keep the original B02 demo page available when the frontend has not
        # been built yet (for example, while running the backend unit tests).
        if file_path is None:
            legacy_relative = relative if relative in ("index.html", "styles.css", "app.js", "favicon.svg") else None
            if legacy_relative is not None:
                legacy = self.service.root / "static" / legacy_relative
                if legacy.is_file():
                    file_path = legacy
        if file_path is None:
            self._json({"error": "Resource not found"}, 404)
            return
        self._send_file(file_path)

    def _send_file(self, file_path: Path) -> None:
        self._send_file_bytes(file_path.name, file_path.read_bytes())

    def _send_file_bytes(self, filename: str, body: bytes, *, attachment: bool = False) -> None:
        self.send_response(200)
        content_type = "application/octet-stream" if attachment else mimetypes.guess_type(filename)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type == "application/javascript":
            content_type += "; charset=utf-8"
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        file_path = Path(filename)
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
        # DEL-02：HTML 入口与清单禁止缓存；带哈希资源可长缓存，其余需重新验证。
        elif file_path.suffix.lower() in (".html", ".htm", ".json") or file_path.name == "MANIFEST.json":
            self.send_header("Cache-Control", "no-store")
        elif re.search(r"-[A-Za-z0-9_-]{8,}\.(js|css)$", file_path.name):
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        else:
            self.send_header("Cache-Control", "no-cache")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format_string: str, *args) -> None:
        print(f"[HTTP] {self.address_string()} {format_string % args}")


def main() -> None:
    parser = argparse.ArgumentParser(description="B02 WorkflowAgent · discussion_controller + task_orchestrator")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=7100)
    parser.add_argument("--task-db", default=None, help="任务编排状态库路径，默认 <root>/data/task-state.db")
    parser.add_argument("--execution-mode", choices=("mock", "runner"), default="mock", help="任务执行模式，默认确定性 mock")
    parser.add_argument("--deliverables-root", default=None, help="runner 产物根目录，默认 <repo>/work/deliverables")
    parser.add_argument(
        "--frontend-dir",
        default=None,
        help="B05 构建产物目录，默认 <repo>/frontend/dist",
    )
    parser.add_argument("--pid-file", default=None, help="写入本进程 PID 与启动元数据")
    parser.add_argument("--log-file", default=None, help="启动与 HTTP 日志路径")
    parser.add_argument("--version", default=None, help="对外展示的交付/构建版本")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    task_db = Path(args.task_db) if args.task_db else None
    frontend_dir = Path(args.frontend_dir) if args.frontend_dir else None
    deliverables_root = Path(args.deliverables_root) if args.deliverables_root else None
    RequestHandler.service = ApplicationService(
        root,
        task_db,
        frontend_dir,
        execution_mode=args.execution_mode,
        deliverables_root=deliverables_root,
    )
    service = RequestHandler.service
    service.version = args.version or service.version
    log_path = Path(args.log_file) if args.log_file else service.data_dir / "b02.log"
    service.log_path = str(log_path.resolve())
    log_path.parent.mkdir(parents=True, exist_ok=True)

    def startup_log(message: str) -> None:
        line = f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {message}"
        print(line)
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    if args.pid_file:
        pid_path = Path(args.pid_file)
        write_text_atomic(pid_path, json.dumps({
            "pid": os.getpid(),
            "cwd": str(Path.cwd()),
            "host": args.host,
            "port": args.port,
            "version": service.version,
            "started_at": service.started_at,
            "log_path": service.log_path,
        }, ensure_ascii=False, indent=2))
    server = B02HTTPServer((args.host, args.port), RequestHandler)
    server.daemon_threads = True
    startup_log(f"B02 WorkflowAgent: http://{args.host}:{args.port}/")
    startup_log(f"Project root: {root}")
    startup_log(f"Task state db: {service.task_api.db_path}")
    startup_log(f"Version: {service.version}; pid: {os.getpid()}; log: {service.log_path}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for child in service.runtime_children.values():
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=10)
        server.server_close()


if __name__ == "__main__":
    main()

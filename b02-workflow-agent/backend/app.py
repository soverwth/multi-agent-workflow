from __future__ import annotations

import argparse
import json
import mimetypes
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .adapters import ROLES, LocalAgentGateway, RequirementGateway
from .archived_history import archived_member, list_archived_runs
from .controller import DiscussionController
from .errors import PlanValidationError, RevisionConflict, WorkflowError
from .exporter import export_run
from .phase_bridge import apply_semantic_review
from .specification_review import design_document, requirements_document
from .llm import OpenAICompatibleClient
from .prd import build_prd_document, export_prd
from .store import BlackboardStore
from .task_api import TaskApi
from .websocket import WorkflowEventHub, WebSocketClient, serve_websocket, websocket_accept
from .workflow_definition import PSEUDOCODE, STAGES, TRANSITIONS

B03_ROOT = Path(__file__).resolve().parents[2] / "b03"
if str(B03_ROOT) not in sys.path:
    sys.path.insert(0, str(B03_ROOT))
from b03_implementation.conversation import ConversationStore  # noqa: E402


class ApplicationService:
    def __init__(
        self,
        root: Path,
        task_root: Path | None = None,
        frontend_root: Path | None = None,
        *,
        execution_mode: str = "mock",
        deliverables_root: Path | None = None,
    ):
        self.root = root
        # B02 is the single HTTP origin for the integrated demo.  The built
        # B05 bundle lives beside this package in ``frontend/dist`` and is
        # served by the same process, so the browser needs only port 7100.
        self.frontend_root = (frontend_root or root.parent / "frontend" / "dist").resolve()
        self.events = WorkflowEventHub()
        self.llm_client = OpenAICompatibleClient()
        self.conversation = ConversationStore(root / "data" / "conversation.db")
        from b03_implementation.baseline_history import BaselineHistory  # type: ignore[import-not-found]

        self.baseline_history = BaselineHistory(root / "data" / "baseline-history.db")
        # runner 与讨论共用同一个模型客户端；Key 仍可由页面在启动后启用。
        self.task_api = TaskApi(
            task_root or (root / "data" / "task-state.db"),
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
            self.task_api.orchestrator.recover_interrupted(persisted_run["run_id"])

        # 复用 A 的 on_event 钩子：同一事件既推 WebSocket，也写观测投影。
        from .observation_bridge import make_discussion_observer

        discussion_observer = make_discussion_observer(self.observation_store)

        def _publish_and_observe(run: dict, event: dict) -> None:
            self.events.publish(run, event)
            discussion_observer(run, event)

        self.controller = DiscussionController(
            BlackboardStore(root / "data"),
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

    def do_GET(self) -> None:
        try:
            path = urlparse(self.path).path
            query = self._query()
            service = self.service
            if path == "/api/health":
                self._json({"status": "ok", "block": "B02", "role": "WorkflowAgent", "controllers": ["discussion_controller", "task_orchestrator"], "websocket": "/ws/runs/{run_id}", "task_api": service.task_api.describe(), "llm": service.llm_client.config.public()})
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
                    self._json({
                        "run_id": run["run_id"],
                        "prd": prd,
                        "requirements": requirements_document(run, prd=prd),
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
            self._json(api.create_run_from_spec(payload), 201)
            return True
        if path == "/api/task-runs/from-discussion":
            discussion_run_id = str(payload.get("discussion_run_id") or "")
            run = self.service.controller.get(discussion_run_id)
            completion = self.service.controller.completion_check(discussion_run_id)
            if not completion["ready"]:
                raise WorkflowError(
                    "需求讨论尚未满足进入开发的条件：" + "；".join(item.get("message", "") for item in completion["blockers"]),
                    409,
                )
            r1 = run["blackboard"].get("r1") or {}
            if r1.get("status") != "CONFIRMED":
                raise WorkflowError("需求尚未确认发布 R1，不能创建开发任务。", 409)
            binding = completion.get("binding") or {}
            if binding.get("r1_sha256") and binding.get("r1_sha256") != r1.get("sha256"):
                raise WorkflowError("需求确认版本已过期，请重新确认后再创建开发任务。", 409)
            _, spec = self.service.controller.design_snapshot(discussion_run_id)
            assert spec is not None
            self._json(api.create_run_from_spec({
                **payload,
                "spec": spec,
                "source_metadata": spec.get("phase1_source"),
            }), 201)
            return True
        if len(parts) == 3 and parts[:2] == ["api", "task-plans"]:
            return False
        if len(parts) == 4 and parts[:2] == ["api", "task-runs"]:
            run_id, action = unquote(parts[2]), parts[3]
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
            if inside_run.parts and inside_run.parts[0].casefold() == ".b06-evidence":
                raise ValueError("private evidence")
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
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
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
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    task_db = Path(args.task_db) if args.task_db else root / "data" / "task-state.db"
    frontend_dir = Path(args.frontend_dir) if args.frontend_dir else None
    deliverables_root = Path(args.deliverables_root) if args.deliverables_root else None
    RequestHandler.service = ApplicationService(
        root,
        task_db,
        frontend_dir,
        execution_mode=args.execution_mode,
        deliverables_root=deliverables_root,
    )
    server = B02HTTPServer((args.host, args.port), RequestHandler)
    server.daemon_threads = True
    print(f"B02 WorkflowAgent: http://{args.host}:{args.port}/")
    print(f"Project root: {root}")
    print(f"Task state db: {task_db}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

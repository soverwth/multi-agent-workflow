"""B02 任务编排 HTTP 接口（D15/D16）。

接口清单见 docs/TASK_ORCHESTRATION.md §3。本模块只做“HTTP ↔ 编排器”的参数适配：

- 校验请求体与查询参数；
- 把 `WorkflowError` 映射成合适的 HTTP 状态码；
- 不实现任何调度/状态规则（那属于 `task_orchestrator`）。

默认执行器与质量门由 `default_stack()` 延迟装配：
- 执行：B04 `b04.gateway.TaskExecutionGateway`（mock 模式，确定性）。
- 验收：B06 `multiagent_quality.task_gate.review_task`。
若这些工作块不可导入，则回退到编排器内置的显式占位实现（结果会标记 simulated）。
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import sys
from pathlib import Path
from threading import Lock
from typing import Any

from .delivery import (
    FULL_WEB,
    ProcessRegistry,
    build_delivery_notes,
    find_entry,
    normalize_delivery_type,
    package_project,
    write_text_atomic,
)
from .errors import PlanValidationError, RevisionConflict, WorkflowError
from .fullstack_scaffold import build_fullstack_scaffold, interface_summary, write_scaffold
from .task_orchestrator import TaskOrchestrationError, TaskOrchestrator

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from workflow_runtime.canonical import plan_input_hash  # noqa: E402


def _ensure_blocks_on_path() -> None:
    """允许在未安装包时从仓库根目录直接运行。"""
    for relative in ("b01-spec-planner/src", "b03", "b04-agent-integration/src", "b06-quality-consensus"):
        path = REPO_ROOT / relative
        if path.is_dir() and str(path) not in sys.path:
            sys.path.insert(0, str(path))


def default_stack(
    db_path: Path,
    *,
    execution_mode: str = "mock",
    scenario: dict[str, Any] | None = None,
    llm_client: Any | None = None,
    deliverables_root: Path | None = None,
):
    """装配 (store, orchestrator, observation)；runner 使用真实模型且不回退 mock。"""
    _ensure_blocks_on_path()
    try:
        from b03_implementation.task_state import TaskStateStore  # type: ignore[import-not-found]
        from b03_implementation.observation import ObservationStore  # type: ignore[import-not-found]
        from b03_implementation.conversation import ConversationStore  # type: ignore[import-not-found]
    except ModuleNotFoundError as error:
        raise WorkflowError(f"B03 任务状态库不可用: {error}", 500) from error
    store = TaskStateStore(db_path)
    delivery_path = Path(deliverables_root or (REPO_ROOT / "work" / "deliverables")).resolve()
    # E-2：观测表与任务状态共用同一 SQLite 文件，但表互相独立。
    observation = ObservationStore(db_path)
    executor = None
    runner_gateway = None
    reviewer = None
    try:
        from b04.gateway import TaskExecutionGateway  # type: ignore[import-not-found]

        mock_gateway = TaskExecutionGateway(mode="mock", scenario=scenario)
        if execution_mode == "runner" and llm_client is None:
            raise WorkflowError("runner 模式必须注入 llm_client；模型可通过 /api/llm/config 启用。", 500)
        if llm_client is not None:
            try:
                from b04.gateway_runner import ModelFileRunner  # type: ignore[import-not-found]
            except ModuleNotFoundError:
                if execution_mode == "runner":
                    raise
            else:
                runner_gateway = TaskExecutionGateway(
                    mode="runner", runner_callable=ModelFileRunner(
                        llm_client, deliverables_root=delivery_path,
                        on_progress=lambda *args: orchestrator.record_progress(*args),
                    ),
                )

        def executor(request):
            current_run = store.get_run(request["run_id"]) or {}
            mode = current_run.get("execution_mode") or execution_mode
            if mode == "runner":
                if runner_gateway is None:
                    raise WorkflowError("真实执行器不可用。", 503)
                from .repair_binding import dispatch_registered
                registered = dispatch_registered(request, llm_client, delivery_root=delivery_path)
                if registered is not None:
                    return registered
                from .acceptance_repair import add_source_context
                add_source_context(request, delivery_path)
                return runner_gateway(request)
            return mock_gateway(request)
    except ModuleNotFoundError as error:
        if execution_mode == "runner":
            raise WorkflowError(
                f"runner 模式的 B04 真实执行器不可用: {error}；禁止回退模拟执行。", 500
            ) from error
        executor = None
    try:
        from multiagent_quality.task_gate import review_task  # type: ignore[import-not-found]

        if runner_gateway is not None:
            from b04.evidence_bridge import make_evidence_verifier

            verifier = make_evidence_verifier(delivery_path)

            def reviewer(payload):
                return review_task(payload, evidence_verifier=verifier)
        else:
            reviewer = review_task
    except ModuleNotFoundError:
        reviewer = None
    orchestrator = TaskOrchestrator(
        store, executor=executor, reviewer=reviewer, on_observation=observation.record,
        execution_mode=execution_mode, conversation=ConversationStore(db_path),
    )
    return store, orchestrator, observation


class TaskApi:
    """把编排器包装成 HTTP 友好的方法集合。"""

    def __init__(
        self,
        db_path: Path,
        *,
        orchestrator: TaskOrchestrator | None = None,
        execution_mode: str = "mock",
        scenario: dict[str, Any] | None = None,
        llm_client: Any | None = None,
        deliverables_root: Path | None = None,
    ):
        self.deliverables_root = Path(
            deliverables_root or (REPO_ROOT / "work" / "deliverables")
        ).resolve()
        self._llm_client = llm_client if orchestrator is None else None
        if orchestrator is not None:
            self.orchestrator = orchestrator
            self.store = orchestrator.store
            self.execution_mode = execution_mode
            # 显式注入编排器时（测试用），观测库按同路径自建，保证查询接口可用。
            from b03_implementation.observation import ObservationStore  # type: ignore[import-not-found]
            self.observation = ObservationStore(db_path)
        else:
            self.store, self.orchestrator, self.observation = default_stack(
                db_path,
                execution_mode=execution_mode,
                scenario=scenario,
                llm_client=llm_client,
                deliverables_root=self.deliverables_root,
            )
            self.execution_mode = execution_mode
        self.db_path = Path(db_path)
        self._plan_revision_lock = Lock()
        self._program_run_lock = Lock()
        self._active_acceptance_repairs: set[str] = set()

    # ---------- DEL-01/DEL-03 成果交付 ----------

    def _runtime_root(self) -> Path:
        return self.deliverables_root / ".runtime"

    @property
    def process_registry(self) -> ProcessRegistry:
        """受控进程注册表；延迟创建，旧交付目录无需任何迁移。"""
        if not hasattr(self, "_process_registry"):
            self._process_registry = ProcessRegistry(self._runtime_root() / "processes.json")
        return self._process_registry

    def _meta_path(self, run_id: str) -> Path:
        return self._runtime_root() / f"{run_id}.json"

    def _delivery_meta(self, run_id: str) -> dict[str, Any]:
        try:
            data = json.loads(self._meta_path(run_id).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def _save_delivery_meta(self, run_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        meta = {**self._delivery_meta(run_id), **changes}
        write_text_atomic(self._meta_path(run_id), json.dumps(meta, ensure_ascii=False, indent=2))
        return meta

    def delivery_descriptor(self, run_id: str) -> dict[str, Any]:
        """统一交付视图；run 不存在时沿用编排器的 404 语义。"""
        run = self.orchestrator.snapshot(run_id)
        meta = self._delivery_meta(run_id)
        delivery_type = meta.get("delivery_type")
        if not delivery_type:
            plan = self.store.get_plan_document(run["plan_id"]) or {}
            delivery_type = self._plan_delivery_type(plan)
        delivery_type = normalize_delivery_type(delivery_type)
        run_root = (self.deliverables_root / run_id).resolve()
        entry = find_entry(run_root, delivery_type)
        package = run_root / "_package" / "source.zip"
        manifest = run_root / "_package" / "MANIFEST.json"
        notes = run_root / "DELIVERY.md"
        return {
            "run": run,
            "run_root": run_root,
            "meta": meta,
            "delivery_type": delivery_type,
            "entry": entry,
            "deliverable_url": (
                f"/preview/{run_id}/" if entry == "index.html"
                else f"/preview/{run_id}/{entry}" if entry else None
            ),
            "manifest_url": f"/api/delivery/{run_id}/manifest" if manifest.is_file() else None,
            "package_url": f"/api/delivery/{run_id}/package" if package.is_file() else None,
            "notes_url": f"/preview/{run_id}/DELIVERY.md" if notes.is_file() else None,
            "delivery_root": str(run_root),
            "package_path": str(package) if package.is_file() else None,
            "manifest_path": str(manifest) if manifest.is_file() else None,
            "notes_path": str(notes) if notes.is_file() else None,
            "runtime": self.process_registry.get(run_id),
        }

    def generate_scaffold(
        self,
        run_id: str,
        *,
        overwrite: bool = False,
        port: int = 5000,
    ) -> dict[str, Any]:
        """为完整 Web 项目交付写入确定性前后端脚手架。"""
        descriptor = self.delivery_descriptor(run_id)
        if descriptor["delivery_type"] != FULL_WEB:
            raise WorkflowError("只有 full-web-project 交付类型可以生成完整项目脚手架。", 400)
        if not 1 <= int(port) <= 65535:
            raise WorkflowError("port 必须在 1—65535 之间。", 400)
        if descriptor["run"].get("execution_mode") == "runner":
            raise WorkflowError("真实运行不能混入示例文件，请在独立的模拟运行中验证示例。", 409)
        meta = descriptor["meta"]
        files = build_fullstack_scaffold(
            str(meta.get("project_title") or run_id),
            port=int(port),
            operations=meta.get("interfaces") or [],
        )
        written = write_scaffold(descriptor["run_root"], files, overwrite=bool(overwrite))
        notes = self._render_notes(descriptor, port=int(port))
        write_text_atomic(descriptor["run_root"] / "DELIVERY.md", notes)
        self._save_delivery_meta(run_id, {
            "scaffold_generated": True,
            "scaffold_files": sorted(files),
            "app_port": int(port),
        })
        return {
            "written": written,
            "files": sorted(files),
            "delivery_type": FULL_WEB,
            "delivery_root": str(descriptor["run_root"]),
            "notes_path": str(descriptor["run_root"] / "DELIVERY.md"),
        }

    def _render_notes(self, descriptor: dict[str, Any], *, port: int = 5000) -> str:
        meta = descriptor["meta"]
        run_id = str(descriptor["run"].get("run_id") or "")
        return build_delivery_notes(
            run_id=run_id,
            title=str(meta.get("project_title") or run_id),
            delivery_type=descriptor["delivery_type"],
            version=str(meta.get("version") or ""),
            project_dir=str(descriptor["run_root"]),
            host="127.0.0.1",
            port=int(port),
            data_dir=str(descriptor["run_root"] / "data" / "tasks.sqlite3"),
            log_path=str(descriptor["run_root"] / "data" / "runtime.log"),
            test_command="py -3 -m unittest discover -s backend/tests -v",
            interfaces=list(meta.get("interfaces") or []),
        )

    def package_delivery(self, run_id: str) -> dict[str, Any]:
        """生成源码 ZIP + 清单；疑似凭据时拒绝打包。"""
        descriptor = self.delivery_descriptor(run_id)
        root: Path = descriptor["run_root"]
        notes_path = root / "DELIVERY.md"
        if not notes_path.is_file():
            write_text_atomic(notes_path, self._render_notes(descriptor))
        package_dir = root / "_package"
        try:
            manifest = package_project(
                root, package_dir / "source.zip",
                run_id=run_id,
                version=str(descriptor["meta"].get("version") or ""),
                delivery_type=descriptor["delivery_type"],
                notes=notes_path.read_text(encoding="utf-8"),
            )
        except ValueError as error:
            raise WorkflowError(str(error), 409) from error
        write_text_atomic(
            package_dir / "MANIFEST.json",
            json.dumps(manifest, ensure_ascii=False, indent=2),
        )
        self._save_delivery_meta(run_id, {"version": str(manifest.get("version") or "")})
        package_path = package_dir / "source.zip"
        manifest_path = package_dir / "MANIFEST.json"
        return {
            "manifest": manifest,
            "package_url": f"/api/delivery/{run_id}/package",
            "manifest_url": f"/api/delivery/{run_id}/manifest",
            "notes_url": f"/preview/{run_id}/DELIVERY.md",
            "package_path": str(package_path),
            "manifest_path": str(manifest_path),
            "notes_path": str(notes_path),
            "delivery_root": str(root),
            "file_count": int(manifest.get("file_count") or 0),
            "bytes": package_path.stat().st_size if package_path.is_file() else 0,
        }

    def notes_document(self, run_id: str) -> str:
        descriptor = self.delivery_descriptor(run_id)
        notes = descriptor["run_root"] / "DELIVERY.md"
        if notes.is_file():
            return notes.read_text(encoding="utf-8")
        return self._render_notes(descriptor)

    # ---------- 计划 ----------

    def load_plan(self, payload: dict[str, Any]) -> dict[str, Any]:
        plan = payload.get("plan")
        plan_path = payload.get("plan_path")
        if plan is None and plan_path:
            path = Path(str(plan_path))
            if not path.is_absolute():
                path = REPO_ROOT / path
            if not path.is_file():
                raise WorkflowError(f"计划文件不存在: {plan_path}", 400)
            try:
                plan = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as error:
                raise WorkflowError(f"计划文件不是合法 JSON: {error}", 400) from error
        if not isinstance(plan, dict):
            raise WorkflowError("请求必须包含 plan 对象或 plan_path。", 400)
        if isinstance(plan.get("phase1_source"), dict):
            plan = {**plan, "phase1_source": {k: v for k, v in plan["phase1_source"].items()
                                               if k not in ("archive_sha256", "prd_revision")}}
        stored = self.orchestrator.load_plan(plan)
        document = self.store.get_plan_document(stored["plan_id"]) or {}
        return {
            "plan": {
                **stored,
                "input_snapshot": document.get("input_snapshot"),
                "spec_version": document.get("spec_version", stored.get("spec_version")),
                "contract_version": document.get("contract_version", stored.get("contract_version")),
            }
        }

    def list_plans(self) -> dict[str, Any]:
        return {"plans": self.store.list_plans()}

    def get_plan(self, plan_id: str, *, latest: bool = False) -> dict[str, Any]:
        if latest:
            plan_id = self._latest_in_lineage(plan_id)["plan_id"]
        stored = self.store.get_plan(plan_id)
        if stored is None:
            raise WorkflowError(f"未知计划: {plan_id}", 404)
        document = self.store.get_plan_document(plan_id) or {}
        return {"plan": {**stored, "document": document}}

    def _latest_in_lineage(self, plan_id: str) -> dict[str, Any]:
        """同一计划谱系（base_plan_id）里 revision 最大的文档，供 CAS 比较。"""
        document = self.store.get_plan_document(plan_id)
        if document is None:
            raise WorkflowError(f"未知计划: {plan_id}", 404)
        base = document.get("base_plan_id") or plan_id
        latest = {**document, "plan_id": plan_id}
        for item in self.store.list_plans():
            other = self.store.get_plan_document(item["plan_id"])
            if other is None or (other.get("base_plan_id") or item["plan_id"]) != base:
                continue
            if other.get("revision", 1) > latest.get("revision", 1):
                latest = {**other, "plan_id": item["plan_id"]}
        return latest

    def _save_plan_revision(
        self, plan_id: str, expected_revision: int, candidate: dict[str, Any]
    ) -> dict[str, Any]:
        from b01.dynamic_planner import next_plan_version

        with self._plan_revision_lock:
            current = self._latest_in_lineage(plan_id).get("revision", 1)
            if current != expected_revision:
                raise RevisionConflict(f"计划已更新到 v{current}", current)
            version = candidate["plan_version"]
            while self.store.find_plan_by_version(version) is not None:
                version = next_plan_version(version, candidate["project_id"])
            candidate["plan_version"] = version
            if isinstance(candidate.get("traceability"), dict):
                candidate["traceability"] = {**candidate["traceability"], "plan_version": version}
            return self.orchestrator.load_plan(candidate)

    def edit_plan(self, plan_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """C-1b/C-2：整份提交 tasks，CAS 通过后生成新版本，旧计划与旧运行不变。"""
        document = self._latest_in_lineage(plan_id)
        latest_id = str(document.get("plan_id") or plan_id)

        expected = payload.get("expected_revision")
        current = document.get("revision", 1)
        if not isinstance(expected, int) or isinstance(expected, bool) or expected < 1:
            raise WorkflowError("expected_revision 必须是正整数。", 400)
        if expected != current:
            raise RevisionConflict(f"计划已更新到 v{current}", current)

        tasks = payload.get("tasks")
        if not isinstance(tasks, list) or not tasks:
            raise PlanValidationError("tasks 必须是非空数组", ["tasks must be a non-empty list"])

        _ensure_blocks_on_path()
        try:
            from b01.dynamic_planner import next_plan_version, topological_sort
        except ModuleNotFoundError as error:
            raise WorkflowError(f"B01 计划器不可用: {error}", 500) from error

        tasks = [
            {**task, "write_scope": [f"work/deliverables/{task.get('task_id', 'unknown')}/"]}
            if isinstance(task, dict) and task.get("node_type", "task") == "task" and not task.get("write_scope")
            else task
            for task in tasks
        ]
        try:
            order = topological_sort(tasks)
        except (ValueError, KeyError, TypeError) as error:
            raise PlanValidationError("任务依赖无效（环或引用不存在）", [f"依赖校验失败: {error}"]) from error

        revision = current + 1
        candidate = {
            **document,
            "tasks": tasks,
            "topological_order": order,
            "revision": revision,
            "plan_version": next_plan_version(document["plan_version"], document["project_id"]),
            "plan_id": f"{latest_id}-r{revision}",
            "base_plan_id": document.get("base_plan_id") or plan_id,
        }
        candidate["input_hash"] = plan_input_hash(candidate)

        findings = self._validate_plan_documents(candidate)
        if findings:
            raise PlanValidationError("计划未通过校验", findings)

        stored = self._save_plan_revision(plan_id, current, candidate)
        return {
            "plan": {**stored, "task_count": len(tasks), "revision": revision},
            "previous_plan_id": latest_id,
            "revision": revision,
        }

    @staticmethod
    def _validate_plan_documents(plan: dict[str, Any]) -> list[str]:
        """B01 完整校验 + B06 只读计划校验；模块缺失时只做最小校验。"""
        findings: list[str] = []
        _ensure_blocks_on_path()
        try:
            from b01.plan_validator import validate_plan
        except ModuleNotFoundError:
            validate_plan = None
        try:
            from multiagent_quality.task_gate import verify_plan
        except ModuleNotFoundError:
            verify_plan = None
        if validate_plan is not None:
            report = validate_plan(plan)
            if not report.ok:
                findings.extend(f"B01: {reason}" for reason in report.reasons)
        if verify_plan is not None:
            gate = verify_plan(plan)
            if not gate.get("accepted"):
                findings.extend(
                    f"B06: {item.get('code', 'ERROR')} {item.get('message', '')}"
                    for item in gate.get("findings", [])
                )
        return findings

    def rederive(self, plan_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """C-5：按 req_id 对比新旧基线，只重算受影响需求，未变任务保留编号。"""
        document = self._latest_in_lineage(plan_id)
        latest_id = str(document.get("plan_id") or plan_id)
        expected = payload.get("expected_revision")
        current = document.get("revision", 1)
        if expected is not None and expected != current:
            raise RevisionConflict(f"计划已更新到 v{current}", current)

        raw_spec = payload.get("spec")
        if not isinstance(raw_spec, dict):
            raise WorkflowError("请求必须包含 spec 对象。", 400)
        _ensure_blocks_on_path()
        try:
            from b01.decomposer import decompose
            from b01.dynamic_planner import build_traceability, next_plan_version, topological_sort, spec_input_snapshot
            from b01.spec_input import SpecError, normalize_spec
        except ModuleNotFoundError as error:
            raise WorkflowError(f"B01 规格规划器不可用: {error}", 500) from error

        try:
            spec = normalize_spec(raw_spec, source_format="json")
        except SpecError as error:
            raise WorkflowError(f"设计规格无效: {error}", 400) from error
        old_raw = document.get("source_spec")
        if isinstance(old_raw, dict):
            old_spec = normalize_spec(old_raw, source_format="json")
            old_requirements = {
                item["req_id"]: {"title": item.get("title"), "acceptance": item.get("acceptance") or []}
                for item in old_spec.requirements
            }
        else:
            old_requirements = {}
        new_requirements = {
            item["req_id"]: {"title": item.get("title"), "acceptance": item.get("acceptance") or []}
            for item in spec.requirements
        }
        old_ids = set(old_requirements) or set(document.get("required_requirements") or [])
        new_ids = set(new_requirements)
        added = [req for req in spec.requirement_ids() if req not in old_ids]
        removed = [req for req in old_ids if req not in new_ids]
        changed = [
            req for req in spec.requirement_ids()
            if req in old_ids and (not old_requirements or old_requirements[req] != new_requirements[req])
        ]

        fresh = decompose(spec, mode="base", delivery_type=self._plan_delivery_type(document)).tasks
        fresh_by_id = {task["task_id"]: task for task in fresh}
        fresh_by_req: dict[str, list[dict[str, Any]]] = {}
        for task in fresh:
            for req in task.get("req_refs") or []:
                fresh_by_req.setdefault(req, []).append(task)

        result_tasks: list[dict[str, Any]] = []
        kept: list[dict[str, Any]] = []
        affected = set(changed) | set(added) | set(removed)
        for task in document.get("tasks") or []:
            item = copy.deepcopy(task)
            task_reqs = set(item.get("req_refs") or [])
            if task_reqs & affected:
                item["removed"] = True
                item["outputs"] = [f"{output}-removed" for output in item.get("outputs") or []]
            else:
                kept.append(item)
            result_tasks.append(item)

        used_ids = {task["task_id"] for task in result_tasks}
        removed_ids = {task["task_id"] for task in result_tasks if task.get("removed")}
        live_ids = used_ids - removed_ids
        max_index = 0
        for task_id in used_ids:
            match = re.fullmatch(r"T(\d+)", task_id)
            if match:
                max_index = max(max_index, int(match.group(1)))
        fresh_to_new: dict[str, str] = {}

        def map_dependency(fresh_id: str) -> str | None:
            if fresh_id in fresh_to_new:
                return fresh_to_new[fresh_id]
            if fresh_id in live_ids:
                return fresh_id
            source = fresh_by_id.get(fresh_id)
            if source is None:
                return None
            reqs = set(source.get("req_refs") or [])
            for candidate in kept:
                if set(candidate.get("req_refs") or []) == reqs:
                    return candidate["task_id"]
            return None

        pending: list[dict[str, Any]] = []
        pending_ids: set[str] = set()
        for req in changed + added:
            for task in fresh_by_req.get(req) or []:
                if task["task_id"] not in pending_ids:
                    pending_ids.add(task["task_id"])
                    pending.append(task)
        pending.sort(key=lambda task: task["task_id"])
        for task in pending:
            max_index += 1
            item = copy.deepcopy(task)
            item["task_id"] = f"T{max_index:02d}"
            fresh_to_new[task["task_id"]] = item["task_id"]
            item["removed"] = False
            result_tasks.append(item)
        for item in result_tasks:
            if item.get("removed"):
                continue
            deps = []
            for dep in item.get("depends_on") or []:
                mapped = map_dependency(dep)
                if mapped and mapped != item["task_id"] and mapped not in deps:
                    deps.append(mapped)
            item["depends_on"] = deps

        revision = current + 1
        candidate = {
            **document,
            "tasks": result_tasks,
            "required_requirements": spec.requirement_ids(),
            "source_spec": spec.as_dict(),
            "revision": revision,
            "plan_version": next_plan_version(document["plan_version"], document["project_id"]),
            "plan_id": f"{latest_id}-r{revision}",
            "base_plan_id": document.get("base_plan_id") or plan_id,
        }
        # 上传新规格进行增量重算时，旧讨论和旧输入摘要不再代表本版。
        candidate["input_snapshot"] = spec_input_snapshot(spec)
        if candidate["source_spec"] != old_raw:
            candidate.pop("phase1_source", None)
        candidate["topological_order"] = topological_sort(result_tasks)
        candidate["traceability"] = build_traceability(candidate, spec)
        candidate["input_hash"] = plan_input_hash(candidate)

        findings = self._validate_plan_documents(candidate)
        if findings:
            raise PlanValidationError("增量重算后的计划未通过校验", findings)
        stored = self._save_plan_revision(plan_id, current, candidate)
        return {
            "plan": {**stored, "task_count": len(result_tasks), "revision": revision},
            "previous_plan_id": latest_id,
            "revision": revision,
            "rederive": {
                "added": added,
                "changed": changed,
                "removed": removed,
                "kept_task_ids": [task["task_id"] for task in kept],
                "new_task_ids": list(fresh_to_new.values()),
            },
        }

    # ---------- 运行 ----------

    def create_run(self, payload: dict[str, Any]) -> dict[str, Any]:
        plan_id = payload.get("plan_id")
        if not isinstance(plan_id, str) or not plan_id.strip():
            raise WorkflowError("请求必须包含 plan_id。", 400)
        run_id = payload.get("run_id")
        if run_id is not None and not isinstance(run_id, str):
            raise WorkflowError("run_id 必须是字符串。", 400)
        return {"run": self.orchestrator.create_run(plan_id, run_id=run_id)}

    @staticmethod
    def _plan_delivery_type(plan: dict[str, Any]) -> str:
        if plan.get("delivery_type"):
            return normalize_delivery_type(plan["delivery_type"])
        return "exe" if any("application.exe" in (t.get("write_scope") or [])
                            for t in plan.get("tasks", [])) else "single-page"

    def _inherit_delivery_meta(self, source_id, target_id, plan):
        """只补齐同一计划的交付信息，旧包版本、进程和路径不跨运行复制。"""
        if source_id == target_id:
            return
        source, target = self._delivery_meta(source_id), self._delivery_meta(target_id)
        defaults = {"delivery_type": self._plan_delivery_type(plan),
                    "project_title": source.get("project_title") or plan.get("title"),
                    "interfaces": source.get("interfaces") or []}
        missing = {k: v for k, v in defaults.items() if k not in target}
        if missing:
            self._save_delivery_meta(target_id, missing)

    def create_program_run(self, run_id: str) -> dict[str, Any]:
        """从同一版计划建立独立的真实运行，由工作台使用正常执行接口推进。"""
        source = self.store.get_run(run_id)
        if source is None:
            raise WorkflowError("找不到该项目运行。", 404)
        plan_id = source["plan_id"]
        plan = self.store.get_plan_document(plan_id)
        delivery_type = self._plan_delivery_type(plan or {})
        entries = {"exe": {"index.html", "application.exe"}, "single-page": {"index.html"},
                   FULL_WEB: {"backend/**", "frontend/**", "README.md"}}[delivery_type]
        if not plan or not any(
            not task.get("removed") and task.get("node_type", "task") == "task"
            and entries <= set(task.get("write_scope") or [])
            for task in plan["tasks"]
        ):
            raise WorkflowError("此计划没有对应类型的交付任务。请从设计规格生成新版计划。", 409)

        with self._program_run_lock:
            current = self.store.get_run(run_id)
            from .delivery_review import EVENT
            def is_rework(identifier):
                events = self.store.list_run_events(identifier, event_type=EVENT, limit=1)
                return bool(events and events[0]["payload"].get("action") == "fork")
            if is_rework(run_id) and current["execution_mode"] != "runner":
                raise WorkflowError("模拟返工请从编排与执行运行，不能复用模拟结果生成真实交付。", 409)
            if current and current["execution_mode"] == "runner" and current["status"] in {"FAILED", "BLOCKED"}:
                self._check_program_build_available(delivery_type)
                return {"run": self.orchestrator.recover_program_failures(run_id)}
            if is_rework(run_id):
                self._check_program_build_available(delivery_type)
                return {"run": current}
            failed_run_id = None
            for listed in self.store.list_runs():
                if listed["plan_id"] != plan_id or listed["status"] == "ABORTED" or is_rework(listed["run_id"]):
                    continue
                selected = self.store.get_run(listed["run_id"])
                if not selected or selected.get("execution_mode") != "runner":
                    continue
                if selected["status"] in {"FAILED", "BLOCKED"}:
                    failed_run_id = failed_run_id or selected["run_id"]
                    continue
                if selected["status"] == "SUCCEEDED" and not (
                    self._accepted_package(self.orchestrator.snapshot(selected["run_id"]))
                    if delivery_type == "exe" else self.delivery_descriptor(selected["run_id"])["entry"]
                ):
                    continue
                if selected["status"] not in {"PAUSED", "SUCCEEDED"}:
                    self._check_program_build_available(delivery_type)
                self._inherit_delivery_meta(run_id, selected["run_id"], plan)
                return {"run": selected}

            self._check_program_build_available(delivery_type)
            if failed_run_id:
                self._inherit_delivery_meta(run_id, failed_run_id, plan)
                return {"run": self.orchestrator.recover_program_failures(failed_run_id)}
            run = self.orchestrator.create_run(plan_id, execution_mode="runner")
            self._inherit_delivery_meta(run_id, run["run_id"], plan)
            return {"run": run}

    def _check_program_build_available(self, delivery_type: str) -> None:
        if self._llm_client is None or not self._llm_client.enabled():
            raise WorkflowError("请先在项目总览的「自定义模型设置」保存并启用模型。", 409)
        try:
            from b04.gateway import TaskExecutionGateway  # noqa: F401
            from b04.gateway_runner import ModelFileRunner  # noqa: F401
            from b04.windows_package import windows_compiler
            from multiagent_quality.task_gate import review_task  # noqa: F401
        except ModuleNotFoundError as error:
            raise WorkflowError("工作台缺少真实执行器或质量门。", 503) from error
        try:
            if delivery_type == "exe":
                windows_compiler()
        except RuntimeError as error:
            raise WorkflowError(str(error), 409) from error

    def create_run_from_spec(self, payload: dict[str, Any]) -> dict[str, Any]:
        """设计规格 → B01 计划 → B02 运行，作为阶段二统一入口。"""
        _ensure_blocks_on_path()
        try:
            from b01.spec_input import load_spec, load_spec_from_text, normalize_spec  # type: ignore[import-not-found]
            from b01.dynamic_planner import build_plan_from_spec, next_plan_version  # type: ignore[import-not-found]
        except ModuleNotFoundError as error:
            raise WorkflowError(f"B01 规格规划器不可用: {error}", 500) from error

        spec_path = payload.get("spec_path")
        spec_text = payload.get("spec_text")
        raw_spec = payload.get("spec")
        try:
            if spec_path:
                path = Path(str(spec_path))
                if not path.is_absolute():
                    path = REPO_ROOT / path
                if not path.is_file():
                    raise WorkflowError(f"设计规格文件不存在: {spec_path}", 400)
                spec = load_spec(path)
            elif isinstance(spec_text, str) and spec_text.strip():
                spec = load_spec_from_text(spec_text)
            elif isinstance(raw_spec, dict):
                spec = normalize_spec(raw_spec, source_format="json")
            else:
                raise WorkflowError("请求必须包含 spec_path、spec_text 或 spec。", 400)
        except WorkflowError:
            raise
        except (TypeError, ValueError) as error:
            raise WorkflowError(f"设计规格无效: {error}", 400) from error

        mode = payload.get("decomposition_mode", "base")
        if mode not in ("base", "enhanced", "hybrid"):
            raise WorkflowError("decomposition_mode 必须是 base / enhanced / hybrid。", 400)
        try:
            delivery_type = normalize_delivery_type(payload.get("delivery_type") or "exe")
        except ValueError as error:
            raise WorkflowError(str(error), 400) from error
        plan = build_plan_from_spec(
            spec, decomposition_mode=mode, delivery_type=delivery_type
        )
        # 保存归一化规格，供 C-5 增量重算按 req_id 做差异比对。
        plan["source_spec"] = spec.as_dict()
        if isinstance(payload.get("source_metadata"), dict):
            plan["phase1_source"] = dict(payload["source_metadata"])
        # 同一规格重复点击“从设计规格启动”时复用已有版本；规格真的变化时递增版本。
        existing = self.store.find_plan_by_version(plan["plan_version"])
        # 非 base 分解产出不同任务集合，不能复用同版本下已有的 base 计划。
        if mode != "base":
            plan["plan_version"] = next_plan_version(plan["plan_version"], spec.project_id)
            existing = None
        if existing is not None:
            existing_document = self.store.get_plan_document(existing["plan_id"])
            existing_snapshot = (existing_document or {}).get("input_snapshot") or {}
            if (
                existing_snapshot.get("spec_sha256") == plan["input_snapshot"].get("spec_sha256")
                and (existing_document or {}).get("input_hash") == plan_input_hash(plan)
                and (existing_document or {}).get("phase1_source") == plan.get("phase1_source")
                and (existing_document or {}).get("delivery_type", "single-page") == delivery_type
            ):
                plan = existing_document or plan
                stored = existing
            else:
                # 只递增一档不够：同一项目第三次、第四次桥接时，v1.1 可能已被占用。
                # 必须推进到第一个尚未登记的版本，否则 register_plan 会抛 409。
                candidate = next_plan_version(plan["plan_version"], spec.project_id)
                while self.store.find_plan_by_version(candidate) is not None:
                    candidate = next_plan_version(candidate, spec.project_id)
                plan["plan_version"] = candidate
                stored = self.orchestrator.load_plan(plan)
        else:
            stored = self.orchestrator.load_plan(plan)
        run = self.orchestrator.create_run(stored["plan_id"], run_id=payload.get("run_id"))
        self._save_delivery_meta(run["run_id"], {
            "delivery_type": delivery_type,
            "project_title": spec.title,
            "interfaces": interface_summary(spec.as_dict()),
        })
        if payload.get("auto_run"):
            raw_steps = payload.get("max_steps", len(plan["tasks"]) * 3 + 20)
            try:
                max_steps = int(raw_steps)
            except (TypeError, ValueError) as error:
                raise WorkflowError("max_steps 必须是整数。", 400) from error
            run = self.orchestrator.run(run["run_id"], max_steps=max_steps)
        source_document = spec.as_dict()
        if isinstance(payload.get("source_metadata"), dict):
            source_document["phase1_source"] = dict(payload["source_metadata"])
        run["delivery_type"] = delivery_type
        response = {
            "plan": {**stored, "task_count": len(plan["tasks"])},
            "run": run,
            "source": source_document,
        }
        if mode != "base":
            response["decomposition_meta"] = plan.get("decomposition_meta", {})
        return response

    def list_runs(self) -> dict[str, Any]:
        runs = self.store.list_runs()
        plans = {
            plan_id: self.store.get_plan_document(plan_id) or {}
            for plan_id in {run["plan_id"] for run in runs}
        }
        for run in runs:
            plan = plans[run["plan_id"]]
            phase1 = plan.get("phase1_source")
            source = phase1.get("run_id") if isinstance(phase1, dict) else None
            title = plan.get("title")
            run["source_discussion_run_id"] = source if isinstance(source, str) else None
            run["plan_title"] = title if isinstance(title, str) else None
        return {"runs": runs}

    def delete_run(self, run_id: str) -> dict[str, Any]:
        return self.orchestrator.delete_run(run_id, self.deliverables_root, self.observation)

    def get_run(self, run_id: str) -> dict[str, Any]:
        descriptor = self.delivery_descriptor(run_id)
        run = dict(descriptor["run"])
        # 历史单页行为逐字保留；新类型使用自己的入口路径。
        if descriptor["entry"]:
            run["deliverable_url"] = descriptor["deliverable_url"]
            run["delivery_entry"] = descriptor["entry"]
        run["delivery_type"] = descriptor["delivery_type"]
        for key in (
            "manifest_url", "package_url", "notes_url", "runtime",
            "delivery_root", "package_path", "manifest_path", "notes_path",
        ):
            if descriptor.get(key):
                run[key] = descriptor[key]
        package = self._accepted_package(run)
        if package:
            artifact, _, signed = package
            run["delivery_package"] = {
                "filename": f"{run_id}.exe",
                "url": f"/api/task-runs/{run_id}/download",
                "sha256": artifact["sha256"],
                "bytes": artifact["bytes"],
                "verification": "signed" if signed else "local",
            }
        return {"run": run}

    def _accepted_package(self, run: dict[str, Any]) -> tuple[dict[str, Any], Path, bool] | None:
        if run["status"] != "SUCCEEDED" or run["execution_mode"] != "runner":
            return None
        run_id = run["run_id"]
        if not re.fullmatch(r"[A-Z0-9-]+", run_id):
            return None
        from b04.windows_package import WINDOWS_EXECUTABLE, WINDOWS_EXECUTABLE_KIND

        expected = self.deliverables_root / run_id / WINDOWS_EXECUTABLE
        for task in run["tasks"]:
            if task["state"] != "SUCCEEDED" or WINDOWS_EXECUTABLE not in task["write_scope"]:
                continue
            for artifact in task["artifacts"]:
                if artifact.get("path") != WINDOWS_EXECUTABLE or artifact.get("kind") != WINDOWS_EXECUTABLE_KIND:
                    continue
                if not re.fullmatch(r"[0-9a-f]{64}", str(artifact.get("sha256", ""))):
                    continue
                try:
                    if expected.resolve() == expected and expected.is_file() and expected.stat().st_size == artifact.get("bytes"):
                        findings = (task.get("review") or {}).get("findings") or []
                        signed = any(finding.get("code") == "EVIDENCE_VERIFIED" for finding in findings)
                        return artifact, expected, signed
                except OSError:
                    return None
        return None

    def download_run_package(self, run_id: str) -> tuple[str, bytes]:
        package = self._accepted_package(self.orchestrator.snapshot(run_id))
        if not package:
            raise WorkflowError("该运行没有可下载的已验收 Windows EXE。", 404)
        artifact, path, _ = package
        try:
            body = path.read_bytes()
        except OSError as error:
            raise WorkflowError("交付包文件暂不可用。", 404) from error
        if not body.startswith(b"MZ") or hashlib.sha256(body).hexdigest() != artifact["sha256"]:
            raise WorkflowError("交付包文件与已验收版本不一致。", 409)
        return f"{run_id}.exe", body

    def step(self, run_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self.orchestrator.step(run_id)

    def execution_messages(self, run_id: str) -> dict[str, Any]:
        return {"messages": self.orchestrator.execution_messages(run_id)}

    def queue_execution_message(self, run_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self.orchestrator.queue_execution_message(run_id, payload)

    def control_run(self, run_id: str, action: str) -> dict[str, Any]:
        return {"run": self.orchestrator.control_run(run_id, action)}

    def run(self, run_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload.get("max_steps", 200)
        try:
            max_steps = int(raw)
        except (TypeError, ValueError) as error:
            raise WorkflowError("max_steps 必须是整数。", 400) from error
        if max_steps < 1:
            raise WorkflowError("max_steps 必须大于 0。", 400)
        return self.orchestrator.run(run_id, max_steps=max_steps, max_parallel=payload.get("max_parallel", 2))

    def events(self, run_id: str, query: dict[str, list[str]]) -> dict[str, Any]:
        after_raw = (query.get("after") or [None])[0]
        after: int | None = None
        if after_raw is not None:
            try:
                after = int(after_raw)
            except ValueError as error:
                raise WorkflowError("after 必须是整数序号。", 400) from error
        limit_raw = (query.get("limit") or ["500"])[0]
        try:
            limit = int(limit_raw)
        except ValueError as error:
            raise WorkflowError("limit 必须是整数。", 400) from error
        if not 1 <= limit <= 5000:
            raise WorkflowError("limit 必须在 1—5000 之间。", 400)
        return self.orchestrator.events(run_id, after=after, limit=limit)

    def dag(self, run_id: str) -> dict[str, Any]:
        return {"dag": self.orchestrator.dag(run_id)}

    def replay(self, run_id: str) -> dict[str, Any]:
        return {"replay": self.orchestrator.replay(run_id)}

    def recover(self, run_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        task_id = payload.get("task_id")
        if not isinstance(task_id, str) or not task_id.strip():
            raise WorkflowError("技术故障恢复必须指定 task_id。", 400)
        verify = None
        if "confirmed_timeout_attempt" in payload:
            attempt = payload["confirmed_timeout_attempt"]
            if type(attempt) is not int or attempt < 1:
                raise WorkflowError("请核对并确认当前超时尝试编号。", 400)

            def verify(request, record):
                return self._verify_timeout(request, record, attempt)

        return {"recovery": self.orchestrator.recover_technical_failure(
            run_id, task_id, reconcile_timeout=verify)}

    def _verify_timeout(self, request, record, attempt):
        """Called under the dispatch lock. No dispatch or file writes here."""
        from b04.gateway_runner import assert_in_scope

        run_id, task_id = request["run_id"], request["task_id"]
        if record["attempt_id"] != attempt:
            raise TaskOrchestrationError("尝试编号已变化，请刷新后重新核对。", 409)
        steps = record["result"]["progress"]
        count = sum(step["phase"] == "model" for step in steps)
        calls = [c for c in self.observation.list_model_calls(run_id, limit=-1)
                 if c["node_id"] == task_id and c["attempt_id"] == attempt]
        if (not calls or len(calls) != count or calls[-1]["status"] != "failed" or calls[-1]["output_hash"]
                or any(c["input_snapshot"] != request["input_snapshot"] for c in calls)
                or any(c["status"] != "success" or not c["output_hash"] for c in calls[:-1])):
            raise TaskOrchestrationError("模型调用记录缺失或已有响应，不能确认本次超时。", 409)

        root = (self.deliverables_root / run_id).resolve()
        if not root.is_relative_to(self.deliverables_root) or not request["write_scope"]:
            raise TaskOrchestrationError("无法核对交付范围。", 409)
        for path in root.rglob("*"):
            if (path.is_file() or path.is_symlink()) and assert_in_scope(
                    path.relative_to(root).as_posix(), request["write_scope"]):
                raise TaskOrchestrationError("该节点的写入范围已有文件，请先核对产物以免覆盖。", 409)
        hashes = {a["path"]: a.get("sha256") for row in self.store.list_task_states(run_id)
                  if row["state"] == "SUCCEEDED" for a in row["artifacts"]}
        for relative in request["input_artifact_paths"]:
            path = (root / relative).resolve()
            if (not path.is_relative_to(root) or not path.is_file()
                    or hashlib.sha256(path.read_bytes()).hexdigest() != hashes.get(relative)):
                raise TaskOrchestrationError("上游文件已变化或缺失，请先核对产物。", 409)
        return calls[-1]["call_id"]

    def restore(self, run_id: str) -> dict[str, Any]:
        return {"restore": self.store.restore_run(run_id)}

    # ---------- E-2 观测查询 ----------

    @staticmethod
    def _positive_int(raw: Any, name: str, default: int, maximum: int = 5000) -> int:
        if raw is None:
            return default
        try:
            value = int(raw)
        except (TypeError, ValueError) as error:
            raise WorkflowError(f"{name} 必须是整数。", 400) from error
        if value < 0 or value > maximum:
            raise WorkflowError(f"{name} 必须在 0—{maximum} 之间。", 400)
        return value

    def task_observations(self, run_id: str, query: dict[str, list[str]]) -> dict[str, Any]:
        """GET /api/task-runs/{id}/observations。"""
        subject = (query.get("subject") or [None])[0]
        after = self._positive_int((query.get("after") or [None])[0], "after", 0)
        limit = self._positive_int((query.get("limit") or [None])[0], "limit", 200)
        return {"observations": self.observation.list_observations(
            run_id, subject_type=subject, after=after, limit=limit
        )}

    def model_calls(self, run_id: str, query: dict[str, list[str]]) -> dict[str, Any]:
        """GET /api/task-runs/{id}/model-calls。"""
        after = self._positive_int((query.get("after") or [None])[0], "after", 0)
        limit = self._positive_int((query.get("limit") or [None])[0], "limit", 200)
        output_hash = (query.get("output_hash") or [None])[0]
        search = (query.get("q") or [""])[0].strip()
        if len(search) > 160:
            raise WorkflowError("模型调用检索词不能超过 160 个字符。", 400)
        return {"model_calls": self.observation.list_model_calls(
            run_id, after=after, limit=limit, output_hash=output_hash, search=search
        )}

    def describe(self) -> dict[str, Any]:
        return {
            "block": "B02",
            "controller": "task_orchestrator",
            "execution_mode": self.execution_mode,
            "db": str(self.db_path),
            "contract": "docs/TASK_ORCHESTRATION.md#3",
        }

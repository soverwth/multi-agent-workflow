"""C-7 设计规格任务分解模块。

统一入口 `decompose(spec, mode=...)`：
- base：直接返回现有 `build_tasks_from_spec` 的结果，逐字节不变（回归底线）；
- enhanced：在 base 上应用三条确定性拆分规则；
- hybrid：在 enhanced 骨架上让模型只补充 estimate/依赖边，失败则回落 enhanced。

模块自身不做 IO，不产生时间戳，保证同一输入两次输出 JSON 相等。
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from typing import Any, Protocol

from .dynamic_planner import (
    build_tasks_from_spec,
    canonical_hash,
    goal_with_design,
    topological_sort,
)


class LlmClient(Protocol):
    def complete_json(self, prompt: str) -> dict[str, Any]:
        ...


@dataclass
class DecompositionResult:
    tasks: list[dict[str, Any]]
    traceability: dict[str, dict[str, list[str]]]
    assumptions: list[dict[str, str]] = field(default_factory=list)
    decomposition_meta: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "tasks": self.tasks,
            "traceability": self.traceability,
            "assumptions": self.assumptions,
            "decomposition_meta": self.decomposition_meta,
        }


def _operation_names(spec: Any) -> list[str]:
    return [str(op.get("name", "")) for op in (spec.contract.get("operations") or [])]


def _build_traceability(spec: Any, tasks: list[dict[str, Any]]) -> dict[str, dict[str, list[str]]]:
    design: dict[str, list[str]] = {}
    requirement: dict[str, list[str]] = {}
    operation: dict[str, list[str]] = {}
    known_ops = _operation_names(spec)
    for task in tasks:
        for design_id in task.get("design_refs") or []:
            design.setdefault(design_id, []).append(task["task_id"])
        for req_id in task.get("req_refs") or []:
            requirement.setdefault(req_id, []).append(task["task_id"])
        for op in known_ops:
            if f"契约操作 {op}" in str(task.get("goal", "")):
                operation.setdefault(op, []).append(task["task_id"])
    return {"design_id": design, "req_id": requirement, "op_id": operation}


def _meta(spec: Any, mode: str, rules: list[str]) -> dict[str, Any]:
    baseline = getattr(spec, "baseline", None) or {}
    return {
        "mode": mode,
        "spec_sha256": canonical_hash(spec.as_dict()),
        "baseline_revision": baseline.get("revision", 0) if isinstance(baseline, dict) else 0,
        "applied_rules": rules,
    }


def _split_api_impl(spec: Any, tasks: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """规则①：引用 ≥2 个契约操作的设计任务拆成契约任务 + 实现任务。"""
    operations = set(_operation_names(spec))
    refined: list[dict[str, Any]] = []
    changed = False
    for task in tasks:
        design_refs = task.get("design_refs") or []
        if not task.get("goal", "").startswith("实现 ") or task.get("goal", "").startswith("实现契约操作"):
            refined.append(task)
            continue
        matches = [entry for entry in spec.design_entries if entry["design_id"] in design_refs]
        refs = {ref for entry in matches for ref in entry.get("contract_refs") or []} & operations
        if len(refs) < 2:
            refined.append(task)
            continue
        changed = True
        design_id = design_refs[0]
        old_id = task["task_id"]
        api_id = f"{design_id}-api"
        impl_id = f"{design_id}-impl"
        api = copy.deepcopy(task)
        api.update({
            "task_id": api_id,
            "goal": f"定义 {design_id} 的契约接口：{', '.join(sorted(refs))}",
            "outputs": [f"artifact-{design_id}-api"],
            "write_scope": [f"src/api/{design_id}.*"],
            "acceptance": [f"契约操作 {op} 的请求/响应字段已声明" for op in sorted(refs)],
            "required_test_ids": [f"TC-C-{op.upper().replace('-', '_')}" for op in sorted(refs)],
        })
        impl = copy.deepcopy(task)
        impl.update({
            "task_id": impl_id,
            "goal": goal_with_design(f"实现 {design_id} 的业务逻辑", spec, design_id),
            "depends_on": [api_id],
            "outputs": [f"artifact-{design_id}"],
            "write_scope": [f"{_module_for(spec, design_id)}/**"],
        })
        refined.extend([api, impl])
    if changed:
        ids = {task["task_id"] for task in refined}
        for task in refined:
            task["depends_on"] = [
                impl_id if dep == old_id else dep
                for dep in task.get("depends_on") or []
                if dep in ids or dep.endswith("-impl")
            ]
    return refined, changed


def _module_for(spec: Any, design_id: str) -> str:
    for entry in spec.design_entries:
        if entry["design_id"] == design_id:
            return str(entry.get("module") or "work/deliverables")
    return "work/deliverables"


def _redirect_dependencies(tasks: list[dict[str, Any]], old_id: str, new_ids: list[str]) -> None:
    for task in tasks:
        deps = task.get("depends_on") or []
        if old_id in deps:
            task["depends_on"] = [dep for dep in deps if dep != old_id] + [
                dep for dep in new_ids if dep not in deps
            ]


def _split_acceptance(tasks: list[dict[str, Any]]) -> bool:
    """规则②：验收条件 ≥3 条的需求验收任务拆成 .a/.b/... 子任务。"""
    changed = False
    for task in list(tasks):
        acceptance = task.get("acceptance") or []
        if not task.get("goal", "").startswith("验收需求") or len(acceptance) < 3:
            continue
        changed = True
        old_id = task["task_id"]
        subtasks: list[dict[str, Any]] = []
        for index, item in enumerate(acceptance):
            child = copy.deepcopy(task)
            suffix = chr(ord("a") + index)
            child.update({
                "task_id": f"{old_id}.{suffix}",
                "goal": f"{task['goal']} · 验收项 {suffix}",
                "acceptance": [item],
                "outputs": [f"{old_id.lower()}-evidence-{suffix}"],
                "required_test_ids": [
                    task["required_test_ids"][index]
                    if index < len(task.get("required_test_ids") or [])
                    else f"TC-{old_id.upper()}-{suffix.upper()}"
                ],
            })
            subtasks.append(child)
        tasks.remove(task)
        position = min(len(tasks), len(tasks))
        tasks[position:position] = subtasks
        _redirect_dependencies(tasks, old_id, [item["task_id"] for item in subtasks])
    return changed


def _infer_write_scope(spec: Any, tasks: list[dict[str, Any]]) -> bool:
    """规则③：实现任务写入范围按模块推断，契约/验收/集成任务保持保守默认。"""
    changed = False
    for task in tasks:
        goal = task.get("goal", "")
        if (task.get("task_id", "").endswith("-api") or goal.startswith("验收需求")
                or goal.startswith("执行联调") or goal.startswith("汇总交付")):
            continue
        design_refs = task.get("design_refs") or []
        if not design_refs:
            continue
        module = _module_for(spec, design_refs[0])
        task["write_scope"] = [f"{module}/**"]
        changed = True
    return changed


def _validate_supplement(result: DecompositionResult, supplement: dict[str, Any]) -> list[dict[str, Any]]:
    """模型补充只在骨架上生效：estimate 必须数字，依赖边必须指向存在的任务且无环。"""
    ids = {task["task_id"] for task in result.tasks}
    estimates = supplement.get("estimates") if isinstance(supplement, dict) else None
    extras = supplement.get("extra_dependencies") if isinstance(supplement, dict) else None
    if not isinstance(estimates, dict) or not isinstance(extras, dict):
        raise ValueError("模型补充缺少 estimates 或 extra_dependencies 对象")
    if any(key not in ids or not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0
           for key, value in estimates.items()):
        raise ValueError("模型 estimate 非法")
    if any(key not in ids or not isinstance(value, list) or any(dep not in ids for dep in value)
           for key, value in extras.items()):
        raise ValueError("模型依赖边引用未知任务")
    original = {task["task_id"]: list(task.get("depends_on") or []) for task in result.tasks}
    for task in result.tasks:
        task["estimate"] = estimates.get(task["task_id"])
        task["depends_on"] = original[task["task_id"]] + list(extras.get(task["task_id"]) or [])
    topological_sort(result.tasks)
    return [{"id": "A-MODEL", "text": "模型补充了 estimate 与依赖建议", "source": "model",
             "affected_task_ids": sorted(estimates)}]


def decompose(
    spec: Any,
    *,
    mode: str = "base",
    llm_client: LlmClient | None = None,
    delivery_type: str = "single-page",
) -> DecompositionResult:
    """把设计规格分解为任务；mode ∈ base / enhanced / hybrid。"""
    if mode not in ("base", "enhanced", "hybrid"):
        raise ValueError(f"未知分解模式: {mode}")
    base_tasks = build_tasks_from_spec(spec, delivery_type=delivery_type)
    applied: list[str] = []
    assumptions: list[dict[str, str]] = []
    tasks = copy.deepcopy(base_tasks)

    if mode in ("enhanced", "hybrid"):
        tasks, split = _split_api_impl(spec, tasks)
        if split:
            applied.append("split_api_impl")
        if _split_acceptance(tasks):
            applied.append("split_acceptance")
        if _infer_write_scope(spec, tasks):
            applied.append("infer_write_scope")

    result = DecompositionResult(
        tasks=tasks,
        traceability=_build_traceability(spec, tasks),
        assumptions=assumptions,
        decomposition_meta=_meta(spec, mode, applied),
    )

    if mode == "hybrid" and llm_client is not None:
        prompt = json.dumps({
            "tasks": [{"task_id": task["task_id"], "goal": task["goal"]} for task in tasks],
            "allowed": "只补充 estimates 与 extra_dependencies",
        }, ensure_ascii=False)
        snapshot = copy.deepcopy(result.tasks)
        try:
            supplement = llm_client.complete_json(prompt)
            result.assumptions.extend(_validate_supplement(result, supplement))
            result.decomposition_meta["model"] = getattr(llm_client, "model", "unknown")
        except Exception as error:  # 模型失败不得阻断分解
            result.tasks = snapshot
            result.assumptions.append({
                "id": "A-FALLBACK", "text": f"模型补充不可用，回落 enhanced: {error}",
                "source": "rule", "affected_task_ids": [],
            })
    elif mode == "hybrid":
        result.assumptions.append({
            "id": "A-NO-MODEL", "text": "未提供 llm_client，hybrid 回落 enhanced",
            "source": "rule", "affected_task_ids": [],
        })
    return result

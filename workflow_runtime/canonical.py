"""跨工作块共用的规范化 JSON 哈希。

同一内容必须得到同一 hash：键排序、无多余空白、UTF-8、不编码中文。
计划 input_hash 只覆盖 tasks / spec_version / contract_version，
不含 plan_id 与时间戳，便于判断“规格内容是否真的变了”。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_hash(value: Any) -> str:
    """键排序、无空白、UTF-8 的 JSON SHA-256；不得混入时间戳。"""
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def plan_input_hash(plan: dict[str, Any]) -> str:
    """计算计划的内容哈希；缺字段时按空值处理，保持确定性。"""
    return canonical_hash({
        "tasks": plan.get("tasks") or [],
        "spec_version": plan.get("spec_version") or "",
        "contract_version": plan.get("contract_version") or "",
    })


def decision_override_payload(overrides: Any) -> dict[str, Any]:
    """规范化人工覆盖，排除时间戳等易变字段，保证同一逻辑覆盖得到同一哈希。"""
    if not isinstance(overrides, dict):
        return {}
    normalized: dict[str, Any] = {}
    for decision_id, item in overrides.items():
        if not isinstance(item, dict):
            continue
        normalized[str(decision_id)] = {
            "value": item.get("value"),
            "reason": item.get("reason") or "",
            "resolution": item.get("resolution") or "",
            "decided_by": item.get("decided_by") or "user",
        }
    return normalized


def design_review_hash(
    requirements: Any,
    design_entries: Any,
    contract: Any,
    overrides: Any = None,
    design_sections: Any = None,
) -> str:
    """语义评审内容哈希；有覆盖或设计章节时纳入，缺省时保持旧哈希不变。"""
    payload: dict[str, Any] = {
        "requirements": requirements,
        "design_entries": design_entries,
        "contract": contract,
    }
    if design_sections:
        payload["design_sections"] = design_sections
    normalized = decision_override_payload(overrides)
    if normalized:
        payload["design_decision_overrides"] = normalized
    return canonical_hash(payload)

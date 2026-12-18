"""R1 发布前的零 token 规格质量门。

这里只判断结构上可核对的事实：需求字段、范围边界、异议是否闭环、
附条件签核是否留下风险记录。它不评价业务方案好坏，也不调用模型。
"""

from __future__ import annotations

from typing import Any

SPEC_QUALITY_VERSION = "b02.spec-quality.v1"
VERIFICATION_KINDS = ("acceptance", "test", "contract", "manual")
CLOSED_OBJECTION_STATES = ("resolved", "accepted_risk", "deferred", "rejected")


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _texts(value: Any) -> list[str]:
    values = value.splitlines() if isinstance(value, str) else value if isinstance(value, (list, tuple)) else []
    return list(dict.fromkeys(item.strip() for item in values if isinstance(item, str) and item.strip()))


def objection_is_closed(objection: dict[str, Any]) -> bool:
    resolution = objection.get("resolution")
    status = resolution.get("status") if isinstance(resolution, dict) else ""
    return objection.get("status") in CLOSED_OBJECTION_STATES or status in CLOSED_OBJECTION_STATES


def accepted_risks_from_objections(objections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    risks: list[dict[str, Any]] = []
    for item in objections:
        resolution = item.get("resolution")
        if not isinstance(resolution, dict):
            continue
        status = _text(resolution.get("status"))
        if status not in ("accepted_risk", "deferred"):
            continue
        objection_id = _text(item.get("objection_id"))
        risks.append({
            "risk_id": f"RISK-{objection_id or len(risks) + 1}",
            "source": "objection",
            "ref": objection_id,
            "summary": _text(item.get("content")),
            "rationale": _text(resolution.get("rationale")) or _text(item.get("response")),
            "verification": _text(resolution.get("verification")),
            "affected_req_ids": _texts(resolution.get("affected_req_ids")),
            "status": "accepted" if status == "accepted_risk" else "deferred",
        })
    return risks


def accepted_risks_from_signoffs(signoffs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    risks: list[dict[str, Any]] = []
    for item in signoffs:
        if _text(item.get("stance")) != "Conditional":
            continue
        role = _text(item.get("role"))
        risks.append({
            "risk_id": f"RISK-SIGNOFF-{role or len(risks) + 1}",
            "source": "conditional_signoff",
            "ref": role,
            "summary": _text(item.get("reason")),
            "rationale": "角色附条件同意，条件随 R1 保留。",
            "verification": _text(item.get("verification")) or "由 R1 验收条件与后续任务复核",
            "affected_req_ids": _texts(item.get("affected_req_ids")),
            "status": "accepted",
        })
    return risks


def merge_accepted_risks(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for group in groups:
        for item in group or []:
            if not isinstance(item, dict):
                continue
            key = (_text(item.get("source")), _text(item.get("ref")))
            merged[key] = {
                "risk_id": _text(item.get("risk_id")) or f"RISK-{len(merged) + 1}",
                "source": key[0],
                "ref": key[1],
                "summary": _text(item.get("summary")),
                "rationale": _text(item.get("rationale")),
                "verification": _text(item.get("verification")),
                "affected_req_ids": _texts(item.get("affected_req_ids")),
                "status": _text(item.get("status")) or "accepted",
            }
    return list(merged.values())


def evaluate_spec_quality(
    *,
    requirements: list[dict[str, Any]],
    scope: dict[str, Any] | None,
    open_questions: list[Any] | None,
    objections: list[dict[str, Any]] | None,
    signoffs: list[dict[str, Any]] | None,
    accepted_risks: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    failed: list[str] = []
    scope = scope if isinstance(scope, dict) else {}
    requirements = [item for item in requirements or [] if isinstance(item, dict)]
    objections = [item for item in objections or [] if isinstance(item, dict)]
    signoffs = [item for item in signoffs or [] if isinstance(item, dict)]
    accepted_risks = [item for item in accepted_risks or [] if isinstance(item, dict)]

    def add(check_id: str, passed: bool, detail: str, refs: list[str] | None = None) -> None:
        checks.append({
            "check_id": check_id,
            "status": "PASS" if passed else "FAIL",
            "detail": detail,
            "refs": refs or [],
        })
        if not passed:
            failed.append(check_id)

    missing_core = [
        _text(item.get("req_id")) or f"#{index}"
        for index, item in enumerate(requirements, 1)
        if not _text(item.get("req_id")) or not _text(item.get("description")) or not _texts(item.get("acceptance"))
    ]
    add(
        "REQUIREMENT_ACCEPTANCE",
        bool(requirements) and not missing_core,
        "每条需求必须有编号、描述和至少一条验收条件。" if not missing_core else f"{len(missing_core)} 条需求缺少编号、描述或验收条件。",
        missing_core,
    )

    missing_actor = [_text(item.get("req_id")) or f"#{index}" for index, item in enumerate(requirements, 1) if not _text(item.get("actor"))]
    add(
        "REQUIREMENT_ACTOR",
        not missing_actor,
        "每条需求必须声明 actor。" if not missing_actor else f"{len(missing_actor)} 条需求缺少 actor。",
        missing_actor,
    )

    invalid_verification = [
        _text(item.get("req_id")) or f"#{index}"
        for index, item in enumerate(requirements, 1)
        if _text(item.get("verification")) not in VERIFICATION_KINDS
    ]
    add(
        "REQUIREMENT_VERIFICATION",
        not invalid_verification,
        "每条需求必须声明 acceptance/test/contract/manual 之一作为验证方式。"
        if not invalid_verification else f"{len(invalid_verification)} 条需求的验证方式缺失或非法。",
        invalid_verification,
    )

    goals = _texts(scope.get("goals"))
    add("SCOPE_GOALS", bool(goals), "scope.goals 必须非空。", [] if goals else ["scope.goals"])

    target_users = _texts(scope.get("target_users"))
    add("SCOPE_TARGET_USERS", bool(target_users), "scope.target_users 必须非空。", [] if target_users else ["scope.target_users"])

    out_of_scope = _texts(scope.get("out_of_scope"))
    add("SCOPE_OUT_OF_SCOPE", bool(out_of_scope), "scope.out_of_scope 必须显式声明首期不做的范围。", [] if out_of_scope else ["scope.out_of_scope"])

    blocking = [
        str(item.get("id") or item.get("question") or item)
        for item in open_questions or []
        if (isinstance(item, dict) and (item.get("blocking") is True or _text(item.get("severity")) == "blocking"))
    ]
    add(
        "BLOCKING_OPEN_QUESTIONS",
        not blocking,
        "发布 R1 前不能保留 blocking 级开放问题。" if not blocking else f"仍有 {len(blocking)} 条 blocking 问题。",
        blocking,
    )

    unclosed_high = [
        _text(item.get("objection_id")) or f"#{index}"
        for index, item in enumerate(objections, 1)
        if _text(item.get("severity")) == "high" and not objection_is_closed(item)
    ]
    add(
        "HIGH_OBJECTION_CLOSURE",
        not unclosed_high,
        "所有高影响异议必须有 resolved/accepted_risk/deferred/rejected 的处置结果。"
        if not unclosed_high else f"{len(unclosed_high)} 条高影响异议仍未闭环。",
        unclosed_high,
    )

    risk_keys = {(_text(item.get("source")), _text(item.get("ref"))) for item in accepted_risks}
    missing_condition = [
        _text(item.get("role"))
        for item in signoffs
        if _text(item.get("stance")) == "Conditional"
        and ("conditional_signoff", _text(item.get("role"))) not in risk_keys
    ]
    add(
        "CONDITIONAL_SIGNOFF_RISK",
        not missing_condition,
        "每个 Conditional 签核必须对应一条 accepted_risks 记录。"
        if not missing_condition else f"{len(missing_condition)} 个附条件签核没有风险记录。",
        missing_condition,
    )

    return {
        "schema_version": SPEC_QUALITY_VERSION,
        "passed": not failed,
        "failed_checks": failed,
        "checks": checks,
    }

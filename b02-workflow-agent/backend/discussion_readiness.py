"""需求讨论结束条件与进入开发门槛的统一检查。

讨论页、PRD/规格页、设计规格生成与创建任务都读取同一份结果，避免前端自行判断。
"""

from __future__ import annotations

from typing import Any

from workflow_runtime.canonical import canonical_hash

from .spec_quality import (
    accepted_risks_from_objections,
    accepted_risks_from_signoffs,
    evaluate_spec_quality,
    merge_accepted_risks,
)

ACTIVE_ISSUE_STATUSES = ("pending", "in_review", "pending_review")


def normalize_issue_status(status: Any) -> str:
    return {
        "open": "pending",
        "pending": "pending",
        "responded": "deferred",
        "in_review": "in_review",
        "pending_review": "pending_review",
        "resolved": "resolved",
        "rejected": "resolved",
        "deferred": "deferred",
        "accepted_risk": "accepted_risk",
    }.get(str(status or ""), "pending")


def evaluate_completion(run: dict[str, Any]) -> dict[str, Any]:
    board = run.get("blackboard") or {}
    r1 = board.get("r1") or {}
    draft = board.get("requirements_draft") or {}
    requirements = list(draft.get("requirements") or r1.get("requirements") or [])
    scope = dict(draft.get("scope") or r1.get("scope") or {})
    issues = [item for item in board.get("discussion_issues") or [] if isinstance(item, dict)]
    objections = [item for item in board.get("objections") or [] if isinstance(item, dict)]
    signoffs = [item for item in board.get("signoffs") or [] if isinstance(item, dict)]

    objections_by_id = {
        str(item.get("objection_id")): item for item in objections if item.get("objection_id")
    }
    blockers: list[dict[str, Any]] = []
    pending_issues: list[dict[str, Any]] = []
    accepted_items: list[dict[str, Any]] = []
    deferred_items: list[dict[str, Any]] = []
    for issue in issues:
        status = normalize_issue_status(issue.get("status"))
        objection = objections_by_id.get(str(issue.get("objection_id") or ""))
        if objection is not None and status in ACTIVE_ISSUE_STATUSES:
            objection_status = normalize_issue_status(objection.get("status"))
            if objection_status in ("resolved", "deferred", "accepted_risk"):
                status = objection_status
        summary = {
            "issue_id": issue.get("issue_id"),
            "objection_id": issue.get("objection_id"),
            "severity": issue.get("severity"),
            "content": issue.get("content"),
            "resolution": issue.get("resolution") or "",
            "verification": issue.get("verification") or "",
            "blocking": bool(issue.get("blocking")),
        }
        if status in ACTIVE_ISSUE_STATUSES:
            pending_issues.append({**summary, "status": status})
            blockers.append({
                "type": "issue",
                "code": "ISSUE_UNRESOLVED",
                "issue_id": issue.get("issue_id"),
                "message": f"问题 {issue.get('issue_id')} 仍未处理（{status}）：{issue.get('content')}",
            })
        elif status == "deferred" and issue.get("blocking"):
            pending_issues.append({**summary, "status": status})
            blockers.append({
                "type": "issue",
                "code": "ISSUE_BLOCKING_DEFERRED",
                "issue_id": issue.get("issue_id"),
                "message": f"问题 {issue.get('issue_id')} 标记为暂不处理但阻断本期：{issue.get('content')}",
            })
        elif status == "accepted_risk":
            accepted_items.append({**summary, "status": status})
        elif status == "deferred":
            deferred_items.append({**summary, "status": status})

    open_objections = [
        item for item in objections
        if str(item.get("status") or "") in ("open", "pending_review")
    ]
    for objection in open_objections:
        blockers.append({
            "type": "objection",
            "code": "OBJECTION_OPEN",
            "objection_id": objection.get("objection_id"),
            "severity": objection.get("severity"),
            "message": f"异议 {objection.get('objection_id')} 仍未关闭：{objection.get('content')}",
        })

    accepted_risks = merge_accepted_risks(
        list(r1.get("accepted_risks") or []),
        accepted_risks_from_objections(objections),
        accepted_risks_from_signoffs(signoffs),
    )
    if requirements:
        quality = evaluate_spec_quality(
            requirements=requirements,
            scope=scope,
            open_questions=board.get("open_questions") or [],
            objections=objections,
            signoffs=signoffs,
            accepted_risks=accepted_risks,
        )
    else:
        quality = {
            "schema_version": "b02.spec-quality.v1",
            "passed": False,
            "failed_checks": ["NO_REQUIREMENTS"],
            "checks": [],
        }
    if not quality["passed"]:
        blockers.append({
            "type": "spec_quality",
            "code": "SPEC_QUALITY_FAILED",
            "message": "规格质量门未通过：" + ", ".join(quality.get("failed_checks") or []),
        })

    if r1:
        binding = {
            "prd_revision": board.get("prd_revision"),
            "r1_id": r1.get("r1_id"),
            "r1_sha256": r1.get("sha256"),
            "r1_status": r1.get("status"),
        }
    else:
        binding = {
            "prd_revision": board.get("prd_revision"),
            "draft_sha256": canonical_hash({
                "requirements": requirements,
                "scope": scope,
                "decision_refs": draft.get("decision_refs") or [],
            }),
            "r1_status": None,
        }
    return {
        "schema_version": "b02.discussion-completion.v1",
        "ready": bool(requirements) and not blockers,
        "requirements_count": len(requirements),
        "blockers": blockers,
        "spec_quality": quality,
        "accepted_risks": accepted_risks,
        "accepted_items": accepted_items,
        "deferred_items": deferred_items,
        "pending_issues": pending_issues,
        "binding": binding,
    }

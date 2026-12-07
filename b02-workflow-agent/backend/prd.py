from __future__ import annotations

import ast
import copy
import json
import re
from typing import Any

from .adapters import specification_texts
from workflow_runtime.canonical import canonical_hash
from .errors import WorkflowError


_PROPOSAL_LABELS = {
    "title": "方案名称",
    "background": "背景",
    "summary": "方案说明",
    "objectives": "产品目标",
    "mvp": "MVP 范围",
    "scope_in": "首期包含",
    "scope_out": "首期不做",
    "key_flows": "核心流程",
    "privacy_and_security": "隐私与安全",
    "architecture": "技术方案",
    "risks": "风险与应对",
    "risk": "风险",
    "level": "等级",
    "mitigation": "应对措施",
    "validation_plan": "验证计划",
    "hypotheses": "待验证假设",
    "experiments": "验证方式",
    "success_metrics": "成功指标",
    "exit_criteria": "调整条件",
    "open_questions": "开放问题",
}


def parse_proposal(raw: Any) -> dict[str, Any]:
    """把历史运行中的 JSON、Python 字典字符串或 Markdown 统一为可读结构。"""
    if isinstance(raw, dict):
        return copy.deepcopy(raw)
    text = str(raw or "").strip()
    text = re.sub(r"\n?<!--\s*generation_source:[^>]+-->\s*$", "", text).strip()
    if not text:
        return {}
    parsers = (json.loads, ast.literal_eval) if len(text) <= 16000 else (json.loads,)
    for parser in parsers:
        try:
            parsed = parser(text)
        except (ValueError, SyntaxError, RecursionError):
            continue
        if isinstance(parsed, dict):
            return parsed
        if parsed is not None:
            return {"summary": str(parsed)}
    return {"summary": text}


def _coalesce_text_list(value: Any) -> list[str]:
    """把历史上被误拆成单个字符的约束/验收列表重新拼回整句。

    这类数据源于早期需求归一化把字符串按字符迭代；只影响展示与导出，
    不会改写原始运行、也不影响已记录的 R1 哈希。
    """
    if not isinstance(value, list):
        return value
    items = [str(item).strip() for item in value if str(item).strip()]
    if len(items) >= 2 and all(len(item) == 1 for item in items):
        return ["".join(items)]
    return items


def current_prd_revision(run: dict[str, Any]) -> int:
    board = run.get("blackboard") or {}
    r1 = board.get("r1") or {}
    r1_revision = r1.get("revision")
    return max(int(board.get("prd_revision") or 0), int(r1_revision if r1_revision is not None else (1 if r1 else 0)))


def prd_content_hash(snapshot: dict) -> str:
    return canonical_hash({
        "overview": snapshot["overview"], "proposal": snapshot["proposal"],
        "requirements": [{key: value for key, value in item.items() if key != "status"}
                         for item in snapshot["requirements"]],
        "scope": snapshot["scope"], "open_questions": snapshot["open_questions"],
    })


def require_confirmed_prd(run: dict) -> dict:
    snapshot = prd_snapshot(run)
    if snapshot["confirmation_status"] != "CONFIRMED":
        raise WorkflowError("当前 PRD 版本尚未由用户确认，请先在需求与方案页面确认需求。", 409)
    return snapshot["user_confirmation"]


def prd_snapshot(run: dict[str, Any], *, note: str = "", edited_at: str = "") -> dict[str, Any]:
    board = run.get("blackboard") or {}
    r1 = board.get("r1") or {}
    draft = board.get("requirements_draft") or {}
    requirements = r1.get("requirements") if r1 else draft.get("requirements")
    scope = copy.deepcopy((r1 or draft).get("scope") or {})
    source = str(r1.get("generation_source") or draft.get("generation_source") or "local-heuristic")
    requirements = copy.deepcopy(list(requirements or []))
    for item in requirements:
        if isinstance(item, dict):
            for field in ("acceptance", "constraints"):
                if isinstance(item.get(field), list):
                    item[field] = _coalesce_text_list(item[field])
    snapshot = {
        "revision": current_prd_revision(run),
        "r1_id": r1.get("r1_id"),
        "parent_r1_id": r1.get("parent_r1_id"),
        "sha256": r1.get("sha256"),
        "status": str(r1.get("status") or draft.get("status") or "DRAFT"),
        "generation_source": source,
        "confirmed_by": list(r1.get("confirmed_by") or []),
        "edited_at": edited_at or str(r1.get("edited_at") or run.get("updated_at") or ""),
        "note": note or ("用户修订版本" if source == "user-edit" else "讨论产出"),
        "overview": {
            "idea": str(run.get("idea") or ""),
            "constraints": str(run.get("constraints") or ""),
            "problem": str(board.get("problem") or ""),
            "assumptions": list(board.get("assumptions") or []),
        },
        "proposal": parse_proposal(board.get("proposal_draft")),
        "requirements": requirements,
        "scope": scope,
        "open_questions": specification_texts([
            *specification_texts(scope.get("open_questions")),
            *specification_texts(draft.get("open_questions")),
            *specification_texts(board.get("open_questions")),
        ]),
    }
    snapshot["content_sha256"] = prd_content_hash(snapshot)
    confirmation = copy.deepcopy((board.get("prd_confirmations") or {}).get(str(snapshot["revision"])))
    valid = bool(confirmation and confirmation.get("status") == "CONFIRMED"
                 and confirmation.get("content_sha256") == snapshot["content_sha256"])
    snapshot["confirmation_status"] = "CONFIRMED" if valid else "UNCONFIRMED"
    snapshot["user_confirmation"] = confirmation if valid else None
    return snapshot


def build_prd_document(run: dict[str, Any]) -> dict[str, Any]:
    """页面、编辑接口与导出共用的 PRD 读模型，不包含流程事件或控制伪代码。"""
    board = run.get("blackboard") or {}
    current = prd_snapshot(run)
    versions = copy.deepcopy(board.get("prd_versions") or [])
    if not any(
        int(item.get("revision") or 0) == current["revision"] and item.get("r1_id") == current["r1_id"]
        for item in versions
    ):
        versions.append(copy.deepcopy(current))
    versions.sort(key=lambda item: int(item.get("revision") or 0), reverse=True)
    return {
        "schema_version": "prd.v1",
        "run_id": run["run_id"],
        "title": str(run.get("idea") or "未命名项目"),
        "updated_at": run.get("updated_at"),
        **current,
        "versions": versions,
    }


def proposal_label(key: Any) -> str:
    return _PROPOSAL_LABELS.get(str(key), str(key).replace("_", " "))


def export_prd(run: dict[str, Any], format: str) -> dict[str, str]:
    document = build_prd_document(run)
    revision = int(document.get("revision") or 0)
    if format == "json":
        return {
            "filename": f"{run['run_id']}_PRD_r{revision}.json",
            "mime": "application/json;charset=utf-8",
            "content": json.dumps(document, ensure_ascii=False, indent=2),
        }
    if format != "markdown":
        raise ValueError("PRD 仅支持 JSON 或 Markdown 导出。")
    from .specification_review import requirements_document

    review = requirements_document(run, prd=document)
    return {"filename": review["filename"], "mime": "text/markdown;charset=utf-8", "content": review["markdown"]}

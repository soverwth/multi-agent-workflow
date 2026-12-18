"""阶段一到阶段二的产物桥接。

以已确认的 R1 生成需求、设计条目及契约，并登记通过结构校验的设计细化。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from workflow_runtime.canonical import canonical_hash, decision_override_payload, design_review_hash
from workflow_runtime.design_sections import normalize_design_sections, reviewable_design

from .adapters import ROLES, r1_content_hash, specification_texts
from .errors import WorkflowError
from .requirement_disambiguation import disambiguate


_HTTP_METHOD_KEYWORDS = (
    ("DELETE", ("删除", "取消", "delete", "remove", "cancel")),
    ("PUT", ("修改", "更新", "update", "edit")),
    ("GET", ("浏览", "查看", "列表", "查询", "搜索", "list", "view", "browse", "search")),
    ("POST", ("创建", "登记", "提交", "发布", "新增", "create", "register", "submit", "publish")),
)
_FIELD_NAMES = {
    "标题": "title",
    "名称": "name",
    "描述": "description",
    "内容": "content",
    "图片": "images",
    "附件": "attachments",
    "标签": "tags",
    "人数": "participants",
    "title": "title",
    "name": "name",
    "description": "description",
    "content": "content",
    "image": "images",
    "attachment": "attachments",
}


def _slug(value: str) -> str:
    """生成符合 B01 计划版本契约的 ASCII 项目标识。"""
    source = value.strip().lower()
    ascii_part = "".join(ch if (ch.isascii() and ch.isalnum()) else "-" for ch in source)
    slug = re.sub(r"-+", "-", ascii_part).strip("-")
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:8]
    return f"{slug}-{digest}" if slug else f"project-{digest}"


# B01 只接受 must|should|may。阶段一的优先级有两套来源：
# - 本地兜底规则产出 Must/Should（大小写不同）；
# - 真实模型产出的可能是 P0/P1/P2 或 高/中/低。
# 桥接层必须把它们归一化，否则真实模型一旦返回 P0 就必然被 B01 拒绝（HTTP 400）。
_PRIORITY_ALIASES = {
    "must": "must",
    "should": "should",
    "may": "may",
    "p0": "must",
    "p1": "should",
    "p2": "may",
    "高": "must",
    "中": "should",
    "低": "may",
    "high": "must",
    "medium": "should",
    "low": "may",
}


def normalize_priority(value: Any) -> str:
    """把阶段一的各种优先级写法归一化为 B01 契约取值 must|should|may。"""
    raw = str(value or "").strip().lower()
    if not raw:
        return "must"
    if raw in _PRIORITY_ALIASES:
        return _PRIORITY_ALIASES[raw]
    # 形如 "P01"、"p-0" 的写法按首字母数字归一。
    match = re.fullmatch(r"p[-\s]?([0-9])", raw)
    if match:
        return _PRIORITY_ALIASES.get(f"p{match.group(1)}", "must")
    # 含 must/should/may 的自然语言（例如 "must-have"）。
    for key in ("must", "should", "may"):
        if key in raw:
            return key
    return "must"


def _camel(value: str) -> str:
    parts = [part for part in re.split(r"[^0-9A-Za-z]+", value) if part]
    if not parts:
        return "operation"
    return parts[0].lower() + "".join(part[:1].upper() + part[1:] for part in parts[1:])


def _pascal(value: str) -> str:
    name = _camel(value)
    return name[:1].upper() + name[1:]


def _constant_name(value: str) -> str:
    snake = re.sub(r"(?<!^)(?=[A-Z])", "_", value).upper()
    return re.sub(r"[^A-Z0-9]+", "_", snake).strip("_") or "OPERATION"


def _method_for(title: str) -> str:
    normalized = title.lower()
    for method, keywords in _HTTP_METHOD_KEYWORDS:
        if any(keyword in normalized for keyword in keywords):
            return method
    return "POST"


def _field_name(context: str) -> str:
    lowered = context.lower()
    for keyword, name in _FIELD_NAMES.items():
        if keyword.lower() in lowered:
            return name
    return "value"


def _bounds_for_requirement(requirement: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """只抽取验收条件中明确出现的边界，其余使用可识别的保守默认。"""
    if requirement.get("input_fields"):
        return {
            field["name"]: {
                **(field.get("bounds") or {}), "label": field["label"], "type": field["type"],
                "required": field.get("required"), "source": "requirement",
            }
            for field in requirement["input_fields"]
        }
    acceptance = "；".join(str(value) for value in requirement.get("acceptance", []))
    required = "必填" in acceptance or "不能为空" in acceptance
    bounds: dict[str, dict[str, Any]] = {}
    pattern = re.compile(r"([0-9A-Za-z_\u4e00-\u9fff]{0,24}?)(?:不超过|不能超过|至多|最多)\s*(\d+)\s*(字|个|天)")
    for match in pattern.finditer(acceptance):
        name = _field_name(match.group(1))
        limit = int(match.group(2))
        unit = match.group(3)
        if unit == "字":
            bound = {"type": "string", "min_length": 0, "max_length": limit}
        elif unit == "个":
            bound = {"type": "array", "max_items": limit}
        else:
            bound = {"type": "integer", "minimum": 0, "max_days": limit}
        bound.update({"required": required, "source": "acceptance"})
        bounds[name] = bound
    if not bounds:
        bounds["payload"] = {
            "type": "string", "min_length": 1, "max_length": 255,
            "required": required, "source": "default",
        }
    return bounds


def _request_fields(bounds: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    fields = []
    for name, bound in bounds.items():
        constraint = {key: value for key, value in bound.items() if key not in {"label", "type", "required", "source"}}
        fields.append({
            "name": name,
            "type": bound["type"],
            "required": bound["required"],
            "bounds": constraint,
            "source": bound["source"],
            **({"label": bound["label"]} if bound.get("label") else {}),
        })
    return fields


def _derive_contract(project_id: str, requirements: list[dict[str, Any]], constraints: Any, *, scope: dict | None = None) -> dict[str, Any]:
    """按固定规则把 R1 转为设计级契约；不得在这里调用模型。"""
    del project_id  # 路径只由需求内容决定，项目标识不参与隐含推断。
    operations: list[dict[str, Any]] = []
    errors: dict[str, int] = {}
    field_bounds: dict[str, dict[str, Any]] = {}
    data_model: list[dict[str, Any]] = []
    entity_by_req: dict[str, str] = {}

    for index, requirement in enumerate(requirements):
        req_id = str(requirement["req_id"])
        title = str(requirement["title"])
        op_id = f"OP-{req_id}"
        name = _camel(_slug(title))
        method = _method_for(title)
        if requirement.get("main_flow") and title.startswith(("播放", "下架")):
            method = "GET" if title.startswith("播放") else "PUT"
        op_name = _constant_name(name)
        local_bounds = _bounds_for_requirement(requirement)
        normalized_bounds: dict[str, dict[str, Any]] = {}
        for field_name, bound in local_bounds.items():
            unique_name = field_name
            if unique_name in field_bounds and field_bounds[unique_name] != bound:
                unique_name = f"{_camel(req_id)}{field_name[:1].upper()}{field_name[1:]}"
            field_bounds[unique_name] = bound
            normalized_bounds[unique_name] = bound
        request_fields = _request_fields(normalized_bounds)

        operation = {
            "op_id": op_id,
            "name": name,
            "method": method,
            "path": f"/api/{_slug(title)}/{op_id.lower()}",
            "authenticated": True,
            "req_refs": [req_id],
            "request_fields": request_fields,
            "response_fields": requirement.get("output_fields") or [{"name": "id", "type": "string"}],
            "required": [field["name"] for field in request_fields if field["required"]],
            "status": 201 if method == "POST" else 200,
            "data": "object|null",
        }
        operations.append(operation)
        errors[f"{op_name}_NOT_FOUND"] = 404
        errors[f"{op_name}_INVALID"] = 400
        acceptance = "；".join(str(value) for value in requirement.get("acceptance", []))
        if "必填" in acceptance or "不能为空" in acceptance:
            errors[f"{op_name}_REQUIRED"] = 400
        if requirement.get("main_flow"):
            operation["description"] = requirement["description"]
            operation["error_codes"] = [code for code in errors if code.startswith(f"{op_name}_")]

        entity = _pascal(_slug(title))
        entity_by_req[req_id] = entity
        fields = [{"name": "id", "type": "string", "pk": True}]
        fields.extend({"name": field["name"], "type": field["type"], "pk": False} for field in operation["request_fields"] if field["name"] != "id")
        relations = []
        if index and any(keyword in f"{title}；{acceptance}" for keyword in ("属于", "关联")):
            previous = entity_by_req[str(requirements[index - 1]["req_id"])]
            relations.append(f"{entity}.id -> {previous}.id")
        data_model.append({"entity": entity, "req_refs": [req_id], "fields": fields, "relations": relations, "indexes": ["id"]})

    if isinstance(constraints, str):
        inherited = [constraints.strip()] if constraints.strip() else []
    else:
        inherited = [str(value).strip() for value in (constraints or []) if str(value).strip()]
    if scope is None:
        nonfunctional = inherited + ["响应时间 p95 < 500ms", "所有写接口需鉴权"]
    else:
        nonfunctional = specification_texts([*inherited, *specification_texts(scope.get("nonfunctional")), "所有写接口需鉴权"])
    return {
        "operations": operations,
        "errors": errors,
        "field_bounds": field_bounds,
        "response_envelope": {
            "data": "object|null",
            "error": {"code": "string", "message": "string"},
            "meta": "object",
        },
        "data_model": data_model,
        "nonfunctional": nonfunctional,
    }


def _review_design_contract(
    requirements: list[dict[str, Any]],
    design_entries: list[dict[str, Any]],
    contract: dict[str, Any],
) -> dict[str, Any]:
    """机器结构审查；明确不冒充 agent 的语义设计评审。"""
    req_ids = {str(item["req_id"]) for item in requirements}
    operations = list(contract.get("operations") or [])
    operation_ids = {str(item.get("op_id")) for item in operations}
    operation_req_ids = {
        str(ref) for operation in operations for ref in (operation.get("req_refs") or [])
    }
    entry_req_ids = {
        str(ref) for entry in design_entries for ref in (entry.get("req_refs") or [])
    }
    model_req_ids = {
        str(ref) for model in (contract.get("data_model") or []) for ref in (model.get("req_refs") or [])
    }
    envelope = contract.get("response_envelope") or {}
    checks = [
        {
            "check_id": "REQUIREMENT_OPERATION_COVERAGE",
            "status": "PASS" if req_ids and req_ids == operation_req_ids else "FAIL",
            "detail": "每条需求至少对应一个接口操作，且不存在无需求来源的操作。",
        },
        {
            "check_id": "DESIGN_CONTRACT_REFERENCES",
            "status": "PASS" if req_ids == entry_req_ids and all(
                entry.get("contract_refs")
                and set(entry["contract_refs"]) <= operation_ids
                for entry in design_entries
            ) else "FAIL",
            "detail": "设计条目覆盖全部需求，并引用已登记的接口操作。",
        },
        {
            "check_id": "ERROR_RESPONSE_CONTRACT",
            "status": "PASS" if contract.get("errors") and {"data", "error", "meta"} <= set(envelope) else "FAIL",
            "detail": "错误码表和统一响应信封均已定义。",
        },
        {
            "check_id": "FIELD_BOUNDS",
            "status": "PASS" if contract.get("field_bounds") else "FAIL",
            "detail": "请求字段具有类型、必填性与边界；默认边界单列为假设。",
        },
        {
            "check_id": "DATA_MODEL_COVERAGE",
            "status": "PASS" if req_ids == model_req_ids else "FAIL",
            "detail": "数据模型实体能追溯到全部需求。",
        },
        {
            "check_id": "NONFUNCTIONAL_CONSTRAINTS",
            "status": "PASS" if contract.get("nonfunctional") else "FAIL",
            "detail": "性能、安全或用户提供的非功能约束已显式记录。",
        },
    ]
    assumptions = [
        {
            "field": name,
            "source": "default",
            "detail": "验收条件未给出精确边界；当前值仅为保守默认，需后续设计评审确认。",
        }
        for name, bound in sorted((contract.get("field_bounds") or {}).items())
        if isinstance(bound, dict) and bound.get("source") == "default"
    ]
    failed = [item["check_id"] for item in checks if item["status"] == "FAIL"]
    return {
        "structural_status": "FAILED" if failed else "PASSED",
        "semantic_status": "PENDING_AGENT_REVIEW",
        "checks": checks,
        "failed_checks": failed,
        "assumptions": assumptions,
        "summary": (
            f"结构审查发现 {len(failed)} 项失败；语义设计仍需 agent 评审，"
            "本结果不代表业务合理性已经通过。"
        ),
    }


def apply_semantic_review(design_spec: dict[str, Any], review: dict[str, Any]) -> dict[str, Any]:
    """只在真实 agent 语义评审结果完整时允许把 semantic_status 改为 PASSED。"""
    result = json.loads(json.dumps(design_spec, ensure_ascii=False))
    review_copy = json.loads(json.dumps(review, ensure_ascii=False))
    semantic = str(review_copy.get("semantic_status") or review_copy.get("status") or "PENDING_AGENT_REVIEW")
    if semantic == "PASSED":
        signoffs = review_copy.get("signoffs") or []
        roles = {item.get("role") for item in signoffs if isinstance(item, dict)}
        design_content = reviewable_design(result)
        expected_sha256 = design_review_hash(
            design_content["requirements"],
            design_content["design_entries"],
            design_content["contract"],
            (result.get("disambiguation") or {}).get("overrides"),
            design_content.get("design_sections"),
        )
        valid = (
            isinstance(signoffs, list)
            and len(signoffs) == len(ROLES)
            and roles == set(ROLES)
            and all(
                isinstance(item, dict)
                and item.get("stance") in ("Agree", "Conditional")
                and bool(str(item.get("reason") or "").strip())
                for item in signoffs
            )
            and review_copy.get("review_source") == "llm"
            and result.get("design_review", {}).get("structural_status") == "PASSED"
            and review_copy.get("reviewed_sha256") == expected_sha256
        )
        if not valid:
            semantic = "PENDING_AGENT_REVIEW"
            review_copy["summary"] = (
                "语义评审签核、模型来源、结构状态或被评审内容哈希不匹配；不能标记为通过。"
            )
    result["design_review"]["semantic_status"] = semantic
    result["design_review"]["semantic_review"] = review_copy
    return result


def _apply_decision_overrides(
    decisions: list[dict[str, Any]],
    overrides: dict[str, Any],
) -> list[dict[str, Any]]:
    """把人工覆盖应用到确定性裁决；保留默认值以便追溯和恢复。"""
    applied: list[dict[str, Any]] = []
    for decision in decisions:
        item = json.loads(json.dumps(decision, ensure_ascii=False))
        override = overrides.get(item.get("decision_id"))
        if isinstance(override, dict) and "value" in override:
            item["original_value"] = item.get("value")
            item["original_source"] = item.get("source")
            item["original_confidence"] = item.get("confidence")
            item["value"] = override.get("value")
            resolution = str(override.get("resolution") or "").strip()
            if resolution:
                item["resolution"] = resolution
            item["source"] = "user:override"
            item["confidence"] = "confirmed"
            item["decided_by"] = str(override.get("decided_by") or "user")
            item["override_reason"] = str(override.get("reason") or "")
            item["overridden_at"] = override.get("decided_at")
            item["overridden"] = True
        applied.append(item)
    return applied


def r1_to_design_spec(run: dict[str, Any], baseline_history: Any = None) -> dict[str, Any]:
    """把已确认 R1 转为设计基线；仅采用与当前 R1 哈希绑定的已校验细化。"""
    board = run.get("blackboard") or {}
    r1 = board.get("r1") or {}
    if run.get("status") != "COMPLETED" or r1.get("status") != "CONFIRMED":
        raise WorkflowError("只有已完成并发布 R1 的阶段一运行才能进入设计规格阶段。", 409)
    raw_requirements = r1.get("requirements") or []
    if not raw_requirements:
        raise WorkflowError("R1 没有可转换的需求。", 400)
    stored_completion = board.get("completion_check")
    if isinstance(stored_completion, dict) and stored_completion:
        if not stored_completion.get("ready"):
            raise WorkflowError("需求完成检查未通过，不能生成设计规格。", 409)
        binding = stored_completion.get("binding") or {}
        if binding.get("r1_sha256") and binding.get("r1_sha256") != r1.get("sha256"):
            raise WorkflowError("需求确认已过期：PRD/R1 内容已变化，请重新确认后再生成设计规格。", 409)

    project_id = _slug(str(run.get("idea") or "project"))
    spec_version = f"S1-{run['run_id']}-v1.0"
    contract_version = f"C1-{run['run_id']}-v1.0"
    requirements: list[dict[str, Any]] = []
    for item in raw_requirements:
        req_id = str(item.get("req_id") or "").strip()
        title = str(item.get("title") or item.get("description") or req_id).strip()
        if not req_id or not title or not item.get("acceptance"):
            raise WorkflowError(f"R1 需求 {req_id or '<unknown>'} 缺少标题或验收条件。", 400)
        acceptance = item["acceptance"]
        if isinstance(acceptance, str):
            acceptance = [acceptance]
        constraints = ["来源于阶段一已确认 R1"]
        if str(run.get("constraints") or "").strip():
            constraints.append(str(run["constraints"]).strip())
        r1_constraints = item.get("constraints") or []
        if isinstance(r1_constraints, str):
            r1_constraints = [r1_constraints]
        if isinstance(r1_constraints, list):
            constraints.extend(value for value in r1_constraints if isinstance(value, str) and value.strip())
        requirement = {
            "req_id": req_id,
            "title": title,
            "description": str(item.get("description") or title).strip(),
            "priority": normalize_priority(item.get("priority")),
            "acceptance": list(acceptance),
            "constraints": list(dict.fromkeys(constraints)),
        }
        for key in ("actor", "verification", "preconditions", "main_flow", "exception_flows", "input_fields", "output_fields"):
            if item.get(key):
                requirement[key] = item[key]
        requirements.append(requirement)

    overrides = board.get("design_decision_overrides")
    if not isinstance(overrides, dict):
        overrides = {}
    disambiguation = disambiguate(requirements, str(run.get("constraints") or ""))
    decisions = _apply_decision_overrides(disambiguation["decisions"], overrides)
    disambiguation_summary = {
        **disambiguation["summary"],
        "overrides": len(overrides),
        "overridden_decisions": sorted(overrides),
    }
    r1_sha256 = r1_content_hash(r1)
    refinement = board.get("design_refinement") or {}
    refinement_used = (
        refinement.get("generation_source") in ("llm", "rules")
        and refinement.get("r1_sha256") == r1_sha256
        and isinstance(refinement.get("contract"), dict)
    )
    if refinement_used:
        # 深拷贝，防止后续调用方修改黑板中的已冻结细化内容。
        contract = json.loads(json.dumps(refinement["contract"], ensure_ascii=False))
        contract.pop("contract_version", None)
    else:
        contract = _derive_contract(project_id, requirements, run.get("constraints"), scope=r1.get("scope"))
    design_entries: list[dict[str, Any]] = []
    for requirement in requirements:
        req_id = requirement["req_id"]
        title = requirement["title"]
        refs = [operation["op_id"] for operation in contract["operations"] if req_id in operation["req_refs"]]
        rule = f"实现并验证 {title}；接口行为引用 {', '.join(refs)}，边界与错误响应以 contract 为准。"
        if requirement.get("main_flow"):
            rule = " ".join([*requirement["main_flow"], *requirement.get("exception_flows", [])])
        design_entries.append({
            "design_id": f"DS-{req_id}",
            "module": f"mvp/{_slug(title)}",
            "req_refs": [req_id],
            "contract_refs": refs,
            "test_refs": [f"TC-{req_id}-ACCEPTANCE"],
            "rule": rule,
        })

    design_review = _review_design_contract(requirements, design_entries, contract)
    if refinement_used:
        fields = [
            field
            for operation in contract.get("operations") or []
            for key in ("request_fields", "response_fields")
            for field in operation.get(key) or []
        ]
        concrete = bool(fields) and all(
            isinstance(field, dict)
            and str(field.get("name") or "").strip()
            and str(field.get("type") or "").strip()
            and str(field.get("name")) not in {"payload", "value"}
            and field.get("source") != "default"
            for field in fields
        ) and all(
            isinstance(field, dict) and field.get("required") is not None
            and isinstance(field.get("bounds"), dict) and field.get("source")
            for operation in contract.get("operations") or []
            for field in operation.get("request_fields") or []
        )
        design_review["checks"].append({
            "check_id": "REFINED_FIELD_CONCRETENESS",
            "status": "PASS" if concrete else "FAIL",
            "detail": "已细化的契约使用具体业务字段、明确边界与来源。",
        })
        if not concrete:
            design_review["failed_checks"].append("REFINED_FIELD_CONCRETENESS")
            design_review["structural_status"] = "FAILED"
            design_review["summary"] = "契约细化仍含泛化字段或不完整边界，已拒绝登记为新基线。"

    design_sections = {}
    if refinement_used:
        try:
            design_sections = normalize_design_sections(
                refinement.get("design_sections"), (item["design_id"] for item in design_entries)
            )
        except ValueError as error:
            raise WorkflowError(str(error), 400) from error
    content = {
        "r1_sha256": r1_sha256,
        "requirements": requirements,
        "design_entries": design_entries,
        "contract": contract,
        "design_review": design_review,
    }
    if design_sections:
        design_review["checks"].append({
            "check_id": "DESIGN_SECTION_REFERENCES",
            "status": "PASS",
            "detail": "新增设计章节使用有效的设计条目引用。",
        })
        content["design_sections"] = design_sections
    normalized_overrides = decision_override_payload(overrides)
    if normalized_overrides:
        content["design_decision_overrides"] = normalized_overrides
    content_hash = canonical_hash(content)
    history = baseline_history.record(run["run_id"], content_hash) if baseline_history is not None else {
        "revision": 1, "baseline_id": f"BL-{run['run_id']}", "parent_baseline_id": None,
    }
    r1_history = baseline_history.record_r1(run["run_id"], r1_sha256) if baseline_history is not None else {
        "revision": int(r1.get("revision") or 1),
        "r1_id": f"R1-{r1_sha256[:12]}",
        "parent_r1_id": r1.get("parent_r1_id"),
    }
    source = str(r1.get("generation_source") or "unknown")
    baseline = {
        "baseline_id": history["baseline_id"],
        "project_id": project_id,
        "revision": history["revision"],
        "parent_baseline_id": history["parent_baseline_id"],
        "r1_version": r1.get("version", "R1"),
        "r1_id": r1_history["r1_id"],
        "r1_revision": r1_history["revision"],
        "parent_r1_id": r1_history["parent_r1_id"],
        "r1_sha256": r1_sha256,
        "sha256": content_hash,
        "confirmed_by": list(r1.get("confirmed_by") or []),
        "generation_source": "rules" if source == "local-heuristic" else source,
        "scope": json.loads(json.dumps(r1.get("scope") or {}, ensure_ascii=False)),
        "decision_refs": list(r1.get("decision_refs") or []),
        "accepted_risks": list(r1.get("accepted_risks") or []),
        "open_questions": list((r1.get("scope") or {}).get("open_questions") or r1.get("open_questions") or []),
        "spec_quality": json.loads(json.dumps(r1.get("spec_quality") or {}, ensure_ascii=False)),
        "completion_check": json.loads(json.dumps(board.get("completion_check") or {}, ensure_ascii=False)),
    }
    return {
        "schema_version": "b01.spec.v1",
        "generation_source": source,
        "spec_version": spec_version,
        "contract_version": contract_version,
        "project_id": project_id,
        "title": str(run.get("idea") or project_id),
        "requirements": requirements,
        "design_entries": design_entries,
        "contract": {**contract, "contract_version": contract_version},
        "design_decisions": decisions,
        "disambiguation": {
            "unresolved": disambiguation["unresolved"],
            "summary": disambiguation_summary,
            "overrides": overrides,
        },
        **({"design_sections": design_sections} if design_sections else {}),
        "design_review": design_review,
        "design_refinement": {
            "generation_source": refinement["generation_source"],
            "summary": str(refinement.get("summary") or ""),
            "r1_sha256": r1_sha256,
        } if refinement_used else None,
        "completion_check": json.loads(json.dumps(board.get("completion_check") or {}, ensure_ascii=False)),
        "baseline": baseline,
        # 兼容一个版本：旧消费方仍可读 phase1_source，新消费方应使用 baseline。
        "phase1_source": {"run_id": run["run_id"], **baseline},
        # DEL-01：交付类型是非哈希元数据，不参与 baseline / 语义评审签名；
        # 真正取值由启动运行时的显式参数决定，这里只声明默认值。
        "delivery_type": "single-page",
    }

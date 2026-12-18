"""Build the browser review and its Markdown download from one specification snapshot."""
from __future__ import annotations

import ast
import html
import re
from typing import Any

from .adapters import specification_texts
from .phase_bridge import normalize_priority
from .prd import build_prd_document, proposal_label


_NAMES = {
    "llm": "Agent 生成", "local-heuristic": "本地规则初版", "rules": "本地规则",
    "user-edit": "用户修订", "user": "用户",
    "requirement": "需求", "acceptance": "验收条件", "design": "设计", "default": "默认假设",
    "PASSED": "已通过", "FAILED": "未通过", "PASS": "通过", "FAIL": "未通过",
    "PENDING_AGENT_REVIEW": "待语义确认", "planned_not_run": "待执行验证", "measured": "已有测量记录",
    "Agree": "赞同", "Conditional": "有条件赞同", "Disagree": "反对", "Pending": "待表态",
}

_FIELD_LABELS = {
    "min_length": "最短长度", "max_length": "最长长度", "minimum": "最小值", "maximum": "最大值",
    "min": "下限", "max": "上限", "enum": "允许值", "max_items": "最多项数", "min_items": "最少项数",
    "pattern": "格式规则", "format": "格式", "default": "默认值", "nullable": "允许空值", "ref": "引用",
    "description": "说明", "label": "业务含义", "pk": "主键", "unique": "唯一", "unit": "单位",
    "bound_ref": "边界引用", "location": "位置",
}


def _readable(value: Any) -> str:
    if value is None or value == "":
        return "未记录"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, dict):
        return "、".join(f"{_FIELD_LABELS.get(key, key)}（{_readable(item)}）" for key, item in value.items()) or "未指定成员"
    if isinstance(value, (list, tuple)):
        return "、".join(_readable(item) for item in value) or "无"
    return str(value)


def _label(value: Any) -> str:
    return _NAMES.get(str(value), _readable(value))


def _paragraph(text: str) -> dict:
    return {"kind": "paragraph", "text": text}


def _list(title: str, items, *, ordered: bool = False, empty: str = "暂无记录") -> dict:
    return {"kind": "list", "title": title, "items": [_readable(item) for item in items] or [empty], "ordered": ordered}


def _table(title: str, columns: tuple, rows) -> dict:
    return {"kind": "table", "title": title, "columns": columns, "rows": [tuple(map(_readable, row)) for row in rows]}


def _facts(title: str, rows) -> dict:
    return _table(title, ("项目", "说明"), rows)


def _section(title: str, *blocks: dict, children=()) -> dict:
    return {"title": title, "blocks": blocks, "sections": list(children)}


def _markdown_text(value: str) -> str:
    text = re.sub(r"\s*\r?\n\s*", " ", value).strip()
    text = re.sub(r"([\\`*_{}\[\]#~|])", r"\\\1", html.escape(text, quote=False))
    return re.sub(r"^(?:[-+](?=\s)|\d+[.)](?=\s))", lambda match: match[0][:-1] + "\\" + match[0][-1], text)


def _markdown_section(section: dict, level: int, lines: list[str]) -> None:
    lines.extend((f"{'#' * level} {_markdown_text(section['title'])}", ""))
    for block in section["blocks"]:
        if block.get("title"):
            lines.extend((f"**{_markdown_text(block['title'])}**", ""))
        if block["kind"] == "paragraph":
            lines.append(_markdown_text(block["text"]))
        elif block["kind"] == "list":
            for index, item in enumerate(block["items"], 1):
                marker = f"{index}." if block["ordered"] else "-"
                lines.append(f"{marker} {_markdown_text(item)}")
        elif block["rows"]:
            lines.append("| " + " | ".join(map(_markdown_text, block["columns"])) + " |")
            lines.append("| " + " | ".join("---" for _ in block["columns"]) + " |")
            lines.extend("| " + " | ".join(map(_markdown_text, row)) + " |" for row in block["rows"])
        else:
            lines.append("暂无记录。")
        lines.append("")
    for child in section["sections"]:
        _markdown_section(child, level + 1, lines)


def _document(title: str, summary: str, filename: str, sections: list[dict]) -> dict:
    lines = [f"# {_markdown_text(title)}", "", _markdown_text(summary), ""]
    for section in sections:
        _markdown_section(section, 2, lines)
    return {
        "title": title, "summary": summary, "filename": filename, "sections": sections,
        "markdown": "\n".join(lines).rstrip() + "\n",
    }


def _fields(title: str, fields, *, required=(), default_source: str | None = None) -> dict:
    rows = []
    for field in fields:
        if isinstance(field, str):
            field = {"name": field}
        if not isinstance(field, dict):
            continue
        name = field.get("name")
        raw_limits = field.get("bounds")
        limits = dict(raw_limits) if isinstance(raw_limits, dict) else {"边界": raw_limits} if raw_limits else {}
        limits.update({key: field[key] for key in _FIELD_LABELS if key in field and key not in ("label", "description")})
        rows.append((
            name, field.get("label") or field.get("description"), field.get("type"),
            field.get("required", True if name in required else None),
            _readable(limits) if limits else "未指定", _label(field.get("source") or default_source),
        ))
    return _table(title, ("字段", "业务含义", "类型", "必填", "边界与属性", "来源"), rows)


def _requirement_section(item: dict) -> dict:
    priority = {"must": "必须", "should": "应做", "may": "可选"}[normalize_priority(item.get("priority"))]
    blocks = [
        _paragraph(_readable(item.get("description"))),
        _facts("优先级", [("参与者", item.get("actor")), ("优先级", priority)]),
        _list("前置条件", specification_texts(item.get("preconditions")), empty="前置条件待补充"),
        _list("主流程", specification_texts(item.get("main_flow")), ordered=True, empty="主流程待补充"),
        _list("异常与边界场景", specification_texts(item.get("exception_flows")), empty="异常场景待补充"),
        _list("验收条件", specification_texts(item.get("acceptance")), ordered=True),
    ]
    if item.get("constraints"):
        blocks.append(_list("该项需求的约束", specification_texts(item["constraints"])))
    for key, title in (("input_fields", "已明确的业务输入"), ("output_fields", "已明确的业务输出")):
        if item.get(key):
            blocks.append(_fields(title, item[key], default_source="requirement"))
    return {"requirement_id": item["req_id"], **_section(f"{item['req_id']} · {item.get('title') or item.get('description')}", *blocks)}


def requirements_document(run: dict, *, prd: dict | None = None) -> dict:
    board = run["blackboard"]
    published = board.get("r1") or {}
    draft = board.get("requirements_draft") or {}
    prd = prd or build_prd_document(run)
    requirements = prd["requirements"]
    scope = prd["scope"]
    confirmed = published.get("status") == "CONFIRMED"
    status = "R1 已确认" if confirmed else "需求草案" if requirements else "需求分析阶段"
    state = {"STOPPED": "讨论已停止", "BLOCKED": "讨论执行出错"}.get(run["status"])
    identity = [("讨论记录", run["run_id"]), ("规格状态", status), ("生成方式", _label((published or draft).get("generation_source")))]
    if state:
        identity.append(("讨论状态", state))
    if confirmed:
        identity.extend([
            ("需求基线", prd.get("r1_id")),
            ("需求文档版次", prd["revision"]),
            ("R1 版次", published.get("revision")),
            ("父版本", prd.get("parent_r1_id") or "首版"),
            ("内容哈希", prd.get("sha256")),
            ("确认角色", [_label(role) for role in prd["confirmed_by"]]),
        ])
    constraints = specification_texts([
        *specification_texts(run.get("constraints")), *specification_texts(draft.get("constraints")),
        *specification_texts(scope.get("nonfunctional")),
    ])
    decisions = board.get("decisions") or []
    entered_constraints = [item["content"] for item in decisions if str(item.get("decided_by", "")).startswith("user:") and item.get("content")]
    sections = [
        _section("项目背景与范围", _facts("版本信息", identity),
                 _paragraph(board.get("problem") or run["idea"]),
                 _list("目标", specification_texts(scope.get("goals")) or [run["idea"]]),
                 _list("目标用户", specification_texts(scope.get("target_users")), empty="目标用户待确认"),
                 _list("首期范围", [item.get("title") or item.get("description") for item in requirements], empty="讨论尚未形成需求条目"),
                 _list("范围外事项", specification_texts(scope.get("out_of_scope")), empty="范围外事项尚未明确")),
        _section("约束与假设",
                 _list("已记录的项目约束", specification_texts([*constraints, *entered_constraints])),
                 _list("待验证的假设", specification_texts(board.get("assumptions")))),
        _section("产品方案", _facts("方案内容", ((proposal_label(key), value) for key, value in prd["proposal"].items()))),
        _section("功能需求", *([] if requirements else [_paragraph("讨论尚未生成需求草案。")]),
                 children=(_requirement_section(item) for item in requirements)),
        _section("待确认问题与异议", _list("待确认问题", prd["open_questions"]), _table("尚待处理的异议", ("编号", "角色", "问题", "建议或核实项"), (
            (item.get("objection_id"), item.get("raised_by"), item.get("content"), (item.get("guidance") or {}).get("check"))
            for item in board.get("objections", []) if item.get("status") in ("open", "responded")
        ))),
        _section("讨论决定与角色确认", _table("决定记录", ("编号", "提出者", "决定"), (
            (item.get("decision_id"), item.get("decided_by"), item.get("content")) for item in decisions
        )), _table("历史角色签核" if "user" in prd["confirmed_by"] else "角色签核",
                   ("角色", "立场", "理由"), _signoffs(board.get("signoffs") or []))),
        _section("版本记录", _table("已保存版本", ("版本", "来源", "时间", "说明"), (
            (f"r{item['revision']}", _label(item.get("generation_source")), item.get("edited_at"), item.get("note"))
            for item in prd["versions"]
        ))),
    ]
    number = run["run_id"]
    edition = prd["revision"]
    return _document(f"{run['idea']} · 产品需求文档", f"{status} · {number} · {len(requirements)} 项需求", f"{number}_PRD_r{edition}.md", sections)


def _signoffs(items):
    return ((item.get("role"), _label(item.get("stance")), item.get("reason")) for item in items)


def _operation_section(operation: dict) -> dict:
    op_id = operation.get("op_id") or operation["name"]
    route = f"{operation['method']} {operation['path']}"
    return _section(
        f"{op_id} · {route}",
        _facts("操作契约", [
            ("操作名称", operation.get("name")), ("用途", operation.get("description")),
            ("需要鉴权", operation.get("authenticated")), ("来源需求", operation.get("req_refs")),
            ("成功状态", operation.get("status")), ("返回数据", operation.get("data")),
            ("行为与权限细则", operation.get("semantics")),
            ("登记的错误码", operation.get("error_codes") or operation.get("errors")),
        ]),
        _fields("请求字段", operation.get("request_fields") or [], required=operation.get("required") or []),
        _fields("响应字段", operation.get("response_fields") or []),
    )


def _entity_section(model: dict) -> dict:
    blocks = [
        _facts("实体定义", [("需求引用", model.get("req_refs")), ("关系", model.get("relations")),
                              ("索引", model.get("indexes")), ("约束", model.get("constraints")), ("说明", model.get("notes"))]),
        _fields("实体字段", model.get("fields") or [], default_source="数据模型"),
    ]
    states = model.get("state_machine")
    if isinstance(states, dict):
        blocks.append(_facts("状态规则", ((key, value) for key, value in states.items() if key != "transitions")))
        blocks.append(_table("状态转换", ("原状态", "目标状态", "触发条件", "系统动作"), (
            (item.get("from"), item.get("to"), item.get("trigger"), item.get("side_effect"))
            for item in states.get("transitions") or [] if isinstance(item, dict)
        )))
    elif states:
        blocks.append(_facts("状态转换", [("规则", states)]))
    return _section(model["entity"], *blocks)


def _verification_record(value: Any) -> dict | None:
    if isinstance(value, dict):
        return value
    # v1 persisted some structured entries as Python literal strings in the baseline.
    if isinstance(value, str) and len(value) <= 16000 and value.lstrip().startswith("{"):
        try:
            parsed = ast.literal_eval(value.strip())
        except (ValueError, SyntaxError, RecursionError):
            return None
        if isinstance(parsed, dict) and all(isinstance(key, str) for key in parsed):
            return parsed
    return None


def _design_notes(notes: list[dict]) -> list[dict]:
    sections = []
    for note in notes:
        blocks = []
        if note["design_refs"]:
            blocks.append(_facts("设计引用", [("设计条目", note["design_refs"])]))
        blocks.append(_list("", note["details"]))
        sections.append(_section(note["title"], *blocks))
    return sections


def _flow_section(requirement: dict) -> dict | None:
    blocks = []
    for key, title, ordered in (
        ("preconditions", "前置条件", False),
        ("main_flow", "主流程", True),
        ("exception_flows", "异常处理", False),
    ):
        items = specification_texts(requirement.get(key))
        if items:
            blocks.append(_list(title, items, ordered=ordered))
    if not blocks:
        return None
    actor = requirement.get("actor")
    if actor:
        blocks.insert(0, _facts("参与者", [("业务角色", actor)]))
    return _section(f"{requirement['req_id']} · {requirement['title']}", *blocks)


def design_document(spec: dict) -> dict:
    baseline = spec["baseline"]
    contract = spec["contract"]
    review = spec["design_review"]
    semantic = review.get("semantic_review") or {}
    refinement = spec.get("design_refinement") or {}
    source = {"llm": "Agent 细化", "rules": "确定性规则合成"}.get(refinement.get("generation_source"), "基于 R1 的规则初版")
    requirements = {item["req_id"]: item for item in spec["requirements"]}
    entries = spec["design_entries"]
    operations = contract.get("operations") or []
    models = contract.get("data_model") or []
    operations_by_id = {op.get("op_id") or op["name"]: op for op in operations}
    notes = spec.get("design_sections") or {}
    modules = []
    for entry in entries:
        linked = [requirements[ref] for ref in entry["req_refs"] if ref in requirements]
        apis = [operations_by_id[ref] for ref in entry["contract_refs"] if ref in operations_by_id]
        req_refs = set(entry["req_refs"])
        entities = [model["entity"] for model in models if req_refs.intersection(model.get("req_refs") or [])]
        blocks = [_facts("模块边界", [
            ("模块", entry["module"]), ("需求", entry["req_refs"]),
            ("数据实体", entities),
        ])]
        if apis:
            blocks.append(_table("模块输入与输出", ("操作", "输入字段", "输出字段或返回数据"), (
                (op.get("op_id") or op["name"],
                 [field["name"] for field in op.get("request_fields") or [] if isinstance(field, dict) and field.get("name")],
                 [field["name"] for field in op.get("response_fields") or [] if isinstance(field, dict) and field.get("name")]
                 or op.get("data"))
                for op in apis
            )))
        if not any(item.get("main_flow") for item in linked):
            blocks.append(_paragraph(entry["rule"]))
        modules.append(_section(
            f"{entry['design_id']} · {'、'.join(item['title'] for item in linked) or entry['module']}",
            *blocks,
        ))
    flows = [section for requirement in requirements.values() if (section := _flow_section(requirement))]
    flows.extend(_design_notes(notes.get("flows", [])))
    model_sections = [_entity_section(model) for model in models]
    technology = _design_notes(notes.get("technology", []))
    selection = _section("技术选型", children=technology) if technology else _section(
        "技术选型", _paragraph("具体技术选型待细化。")
    )
    nonfunctional_rules = []
    evidence = []
    for value in contract.get("nonfunctional") or []:
        item = _verification_record(value)
        if not item:
            nonfunctional_rules.append(value)
            continue
        evidence.append(_section(str(item.get("id") or item.get("nf_id") or item.get("description") or "验证项"), _facts("验证要求与证据", [
            ("要求", item.get("description") or item.get("statement")), ("适用需求", item.get("req_refs")),
            ("测量方法", item.get("measurement_method") or item.get("measure_method") or item.get("measurement")),
            ("负载", item.get("load") or item.get("load_profile")), ("阈值", item.get("threshold")), ("阈值来源", item.get("threshold_source")),
            ("证据状态", _label(item.get("evidence_status") or item.get("status"))),
            ("待提交证据", item.get("evidence_pending") or item.get("pending_evidence")),
            ("已有证据", item.get("evidence")),
        ])))
    sections = [
        _section("版本与评审状态", _facts("基线信息", [
            ("讨论记录", spec["phase1_source"]["run_id"]), ("设计基线", baseline["baseline_id"]), ("版次", baseline["revision"]),
            ("父版本", baseline.get("parent_baseline_id") or "首版"), ("来源 R1", baseline.get("r1_id")), ("R1 内容哈希", baseline.get("r1_sha256")),
            ("设计内容哈希", baseline.get("sha256")), ("规格版本", spec["spec_version"]), ("契约版本", spec["contract_version"]),
            ("生成方式", source),
            ("结构审查", _label(review.get("structural_status"))), ("语义评审", _label(review.get("semantic_status"))),
        ]), _paragraph(refinement.get("summary") or "规则初版列出需求与接口、数据和验收的对应关系。默认边界与未决项在文末列明。")),
        _section("模块与需求追溯", _table("追溯关系", ("需求", "设计条目", "接口操作", "验收用例"), (
            (item["req_refs"], item["design_id"], item["contract_refs"], item["test_refs"]) for item in entries
        ))),
        _section("系统架构设计", _table("逻辑组成", ("组成", "职责", "对应定义"), (
            ("业务模块", "承载已确认需求的业务规则", [item["design_id"] for item in entries]),
            ("服务接口", "定义模块对外输入、输出与失败响应", list(operations_by_id)),
            ("数据模型", "定义业务数据及状态边界", [item["entity"] for item in models]),
        )), children=[*_design_notes(notes.get("architecture", [])), selection]),
        _section("功能模块设计", children=[*modules, *_design_notes(notes.get("modules", []))]),
    ]
    if flows:
        sections.append(_section("业务流程设计", children=flows))
    if notes.get("ui"):
        sections.append(_section("界面与交互设计", children=_design_notes(notes["ui"])))
    sections.extend([
        _section("接口定义", _table("接口目录", ("操作编号", "接口", "来源需求", "成功状态"), (
            (op.get("op_id") or op["name"], f"{op['method']} {op['path']}", op.get("req_refs"), op.get("status")) for op in operations
        )), children=(_operation_section(item) for item in operations)),
        _section("错误码和统一响应", _table("错误码", ("业务错误码", "HTTP 状态"), (contract.get("errors") or {}).items()),
                 _facts("统一响应字段", (contract.get("response_envelope") or {}).items())),
        _section("字段边界", _table("已登记的请求字段", ("字段或操作引用", "类型", "必填", "边界", "来源"), (
            (name, field.get("type"), field.get("required"),
             {k: v for k, v in field.items() if k not in ("type", "required", "source", "operation_ref", "label")}, _label(field.get("source")))
            for name, field in (contract.get("field_bounds") or {}).items()
        ))),
        _section("数据模型", _list("实体目录", [item["entity"] for item in models]), children=model_sections),
    ])
    auth_operations = [op for op in operations if op.get("authenticated") is not None]
    if auth_operations or notes.get("security"):
        sections.append(_section("安全设计",
            _table("接口鉴权", ("操作", "需要鉴权", "来源需求"), (
                (op.get("op_id") or op["name"], op["authenticated"], op.get("req_refs"))
                for op in auth_operations
            )), children=_design_notes(notes.get("security", []))))
    sections.append(_section("非功能要求与验证",
        _list("约束与目标", nonfunctional_rules, empty="详细要求见下方验证项" if evidence else "待补充"),
        children=evidence))
    if notes.get("deployment"):
        sections.append(_section("工程与部署设计", children=_design_notes(notes["deployment"])))
    sections.extend([
        _section("设计验证与需求覆盖", _table("计划验收映射", ("需求", "设计条目", "验收用例", "验收条件"), (
            (req_id, [entry["design_id"] for entry in entries if req_id in entry["req_refs"]],
             [test for entry in entries if req_id in entry["req_refs"] for test in entry["test_refs"]],
             specification_texts(requirement.get("acceptance")))
            for req_id, requirement in requirements.items()
        ))),
        _section("评审发现与待确认项", _paragraph(semantic.get("summary") or review.get("summary") or "待评审"),
                 _table("结构检查", ("检查项", "结果", "说明"), (
                     (item["check_id"], _label(item["status"]), item["detail"]) for item in review.get("checks") or []
                 )), _table("待确认的默认边界", ("字段", "说明"), (
                     (item.get("field"), item.get("detail")) for item in review.get("assumptions") or []
                 )), _list("语义风险", semantic.get("risks") or []),
                 _facts("语义评审记录", [
                     ("来源", _label(semantic.get("review_source"))), ("时间", semantic.get("reviewed_at")),
                     ("被评审内容哈希", semantic.get("reviewed_sha256")),
                 ] if semantic else []),
                 _table("语义评审签核", ("角色", "立场", "理由"), _signoffs(semantic.get("signoffs") or [])),
                 children=_design_notes(notes.get("decisions", []))),
    ])
    edition = baseline["baseline_id"]
    return _document(f"设计规格 · {spec['title']}", f"{edition} · {len(operations)} 项接口 · {_label(review.get('semantic_status'))}", f"{edition}-design.md", sections)

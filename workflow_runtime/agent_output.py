"""Provider-independent output parsing, contracts and platform identifiers."""
from __future__ import annotations
from copy import deepcopy
import json
import re
from jsonschema import Draft202012Validator
from .canonical import canonical_hash


class OutputCompatibilityError(ValueError):
    pass


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise OutputCompatibilityError(f"重复 JSON 字段 {key}")
        result[key] = value
    return result


def _constant(value):
    raise OutputCompatibilityError(f"非法 JSON 常量 {value}")


DECODER = json.JSONDecoder(object_pairs_hook=_pairs, parse_constant=_constant)

def _json_object(value):
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise OutputCompatibilityError("输出包含非 JSON 数据或非有限数值") from error
    return deepcopy(value)


def parse_output(raw, *, text_field=None, code_field=None, file_path=None, depth=0):
    if depth > 3:
        raise OutputCompatibilityError("输出包装层数过多")
    if isinstance(raw, dict):
        return _json_object(raw)
    if isinstance(raw, list):
        if not all(isinstance(part, dict) and isinstance(part.get("text"), str) for part in raw):
            raise OutputCompatibilityError("内容块必须包含 text 字符串")
        raw = "".join(part["text"] for part in raw)
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > 524288:
        raise OutputCompatibilityError("输出必须是大小受限的文本或对象")
    text = raw.strip()
    try:
        parsed, end = DECODER.raw_decode(text)
        if not text[end:].strip():
            if isinstance(parsed, dict):
                return _json_object(parsed)
            if isinstance(parsed, str):
                return parse_output(parsed, text_field=text_field, code_field=code_field, file_path=file_path, depth=depth+1)
            raise OutputCompatibilityError("输出根节点必须是对象")
    except json.JSONDecodeError:
        if text.startswith(("{", "[")):
            raise OutputCompatibilityError("JSON 未完整闭合或格式无效")
    fence = chr(96) * 3
    fences = re.findall(r"^\s*" + fence + r"([\w-]*)[ \t]*\r?\n(.*?)^\s*" + fence + r"[ \t]*$", text, re.M | re.S)
    structured = [body for language, body in fences if language.lower() in ("json", "")]
    if structured:
        if len(structured) != 1:
            raise OutputCompatibilityError("存在多个候选 JSON，拒绝猜测")
        return parse_output(structured[0], depth=depth+1)
    if len(fences) == 1 and code_field:
        result = {code_field: fences[0][1].strip()}
        if file_path is not None:
            result["path"] = file_path
        return result
    fields, current = {}, None
    pattern = re.compile(r"^(?:#{1,6}\s+|[-*]\s+)?(?:\*\*)?([\w-]+)(?:\*\*)?\s*[:：]\s*(.*)$")
    for line in text.splitlines():
        match = pattern.match(line)
        heading = re.fullmatch(r"#{1,6}\s+([\w-]+)\s*", line)
        if heading:
            if heading[1] in fields:
                raise OutputCompatibilityError(f"重复 Markdown 字段 {heading[1]}")
            current = heading[1]
            fields[current] = ""
            continue
        if match:
            current = match[1]
            if current in fields:
                raise OutputCompatibilityError(f"重复 Markdown 字段 {current}")
            fields[current] = match[2]
        elif current:
            fields[current] += "\n" + line
    if fields:
        for key, value in fields.items():
            value = value.strip()
            try:
                fields[key] = DECODER.decode(value)
            except json.JSONDecodeError:
                fields[key] = [line[2:].strip() for line in value.splitlines()] if value.startswith(("- ", "* ")) else value
        return fields
    candidates, offset = [], 0
    while offset < len(text):
        match = re.search(r"[{\[]", text[offset:])
        if not match:
            break
        start = offset + match.start()
        try:
            value, end = DECODER.raw_decode(text, start)
            if isinstance(value, dict):
                candidates.append(value)
            offset = end
        except json.JSONDecodeError:
            offset = start + 1
    if len(candidates) > 1:
        raise OutputCompatibilityError("混合输出存在多个 JSON 对象，拒绝猜测")
    if candidates:
        return candidates[0]
    if text_field and text:
        return {text_field: text}
    raise OutputCompatibilityError("输出缺少可识别的 JSON 或带字段的 Markdown")


STRING = {"type": "string", "minLength": 1}
ARRAY = {"type": "array"}
OUTPUT_SCHEMA_VERSION = "agent-output.v1"
FIELD_ALIASES = {
    "观点": "claim", "理由": "reason", "原因": "reason", "证据": "evidence", "影响": "impact",
    "回复": "reply", "方案": "proposal", "立场": "stance", "是否通过": "approved",
    "待定问题": "open_questions", "假设": "assumptions", "需求列表": "requirements",
    "契约": "contract", "建议": "suggestions", "接口": "interface", "测试用例": "cases",
    "描述": "description", "测试目标": "objective", "操作步骤": "steps", "输入": "input", "预期结果": "expected",
    "固定时钟": "clock",
}
VERIFICATION_CASE_FIELDS = {"id", "description", "objective", "steps", "input", "expected", "clock"}


def canonical_fields(value, allowed):
    result = {}
    for key, item in value.items():
        normalized = FIELD_ALIASES.get(key, key)
        normalized = normalized if normalized in allowed else key
        if normalized in result:
            raise OutputCompatibilityError(f"多个字段映射到 {normalized}")
        result[normalized] = item
    return result


def contract(properties):
    return {"type": "object", "properties": properties, "required": list(properties)}


VERIFICATION_CASE_SCHEMA = contract({
    "id": STRING, "description": STRING, "objective": STRING,
    "steps": {"type": "array", "minItems": 1, "items": STRING}, "input": {}, "expected": {},
})
SIMULATION_CLOCK_SCHEMA = {"oneOf": [STRING, {
    "type": "object", "required": ["start"], "additionalProperties": False,
    "properties": {
        "start": STRING, "timezone": STRING,
        "actions": {"type": "array", "maxItems": 64, "items": {"oneOf": [
            {"type": "object", "required": ["advance_ms"], "additionalProperties": False,
             "properties": {"advance_ms": {"type": "integer", "minimum": 0, "maximum": 31622400000}}},
            {"type": "object", "required": ["timezone"], "additionalProperties": False, "properties": {"timezone": STRING}},
            {"type": "object", "required": ["restart"], "additionalProperties": False, "properties": {"restart": {"const": True}}},
        ]}},
    },
}]}
VERIFICATION_CASE_SCHEMA["properties"]["clock"] = SIMULATION_CLOCK_SCHEMA
VERIFICATION_CASE_VALIDATOR = Draft202012Validator(VERIFICATION_CASE_SCHEMA)


AGENT_OUTPUT_SCHEMAS = {
    "intake": contract({"open_questions": ARRAY}),
    "diverge": contract({key: STRING for key in ("claim", "reason", "evidence", "impact")}),
    "roundtable": contract({"reply": STRING}),
    "guidance": contract({"suggestions": {"type": "array", "items": contract({
        "objection_id": STRING, "plain_summary": STRING, "proposal": STRING, "check": STRING})}}),
    "critique": contract({"objections": ARRAY, "resolved_ids": ARRAY, "resolution_reasons": {"type": "object"}, "stance": {"type": "object"}}),
    "proposal": contract({"proposal": STRING}),
    "review": contract({"stance": STRING, "reason": STRING}),
    "objection_review": contract({"objection_id": STRING, "approved": {"type": "boolean"}, "reason": STRING}),
    "requirements": contract({"requirements": {"type": "array", "minItems": 2, "maxItems": 8,
        "items": contract({"description": STRING, "acceptance": {"type": ["array", "string"]}})}}),
    "design": contract({"contract": {"type": "object"}}),
    "entity": contract({"entity": {"type": "object"}}),
    "semantic_review": contract({"status": STRING, "stance": STRING, "reason": STRING, "risks": ARRAY}),
    "test_plan": contract({"interface": {"type": ["object", "string"]}}),
    "code": contract({"code": STRING}),
    "code_file": contract({"path": STRING, "content": STRING}),
    "file_runner": contract({"files": {"type": "object", "minProperties": 1}, "checks": ARRAY}),
    "field_repair": contract({"value": {}}),
}


def schema_for(context, request):
    if context.get("output_contract"):
        return context["output_contract"]
    node = context.get("node_id", "")
    known = {"INTAKE": "intake", "DIVERGE": "diverge", "ROUNDTABLE": "roundtable",
             "OBJECTION_GUIDANCE": "guidance", "CRITIQUE": "critique",
             "OBJECTION_REVISION_REVIEW": "objection_review", "DESIGN_REFINEMENT": "design",
             "DESIGN_MODEL_REFINEMENT": "design", "DESIGN_ENTITY_RECONCILIATION": "entity",
             "DESIGN_SEMANTIC_REVIEW": "semantic_review"}
    if request.get("repair_field"):
        return "field_repair"
    if node == "PROPOSAL_REVIEW":
        return "proposal" if context.get("role") == "方案整合者" else "review"
    if node == "OBJECTION_VERIFICATION_PLANNING":
        return "test_plan" if context.get("planning_batch") in (None, "outline") else None
    if node in ("OBJECTION_VERIFICATION_CODING", "OBJECTION_VERIFICATION_FIX"):
        return "code"
    if node.startswith("OBJECTION_PRODUCT_") or node == "PRODUCT_STREAM_PREFLIGHT":
        return "code_file"
    return known.get(node)


def platform_case_ids(cases, required=()):
    if not isinstance(cases, list):
        raise OutputCompatibilityError("测试用例必须是数组")
    if required and len(cases) != len(required):
        raise OutputCompatibilityError("用例数量未覆盖当前平台批次")
    expected = {item["id"]: item for item in required}
    if required and any(isinstance(item, dict) and re.fullmatch(r"TC-\d+", str(item.get("id", "")))
                        and item["id"] not in expected for item in cases):
        raise OutputCompatibilityError("用例引用了当前批次以外的平台编号")
    if required and all(isinstance(item, dict) and item.get("id") in expected for item in cases):
        if len({item["id"] for item in cases}) != len(required):
            raise OutputCompatibilityError("测试用例重复引用平台编号")
        assigned = deepcopy(cases)
    else:
        assigned = [{**item, "id": required[i]["id"] if required else f"TC-{i + 1:02d}"}
                    if isinstance(item, dict) else item for i, item in enumerate(cases)]
    for index, item in enumerate(assigned):
        if not isinstance(item, dict):
            raise OutputCompatibilityError("用例必须是对象")
        normalized = canonical_fields(item, VERIFICATION_CASE_FIELDS)
        item.clear()
        item.update(normalized)
        description = item.get("description") or expected.get(item["id"], {}).get("description") or item.get("objective")
        if not isinstance(description, str) or not description.strip():
            raise OutputCompatibilityError(f"用例 {item['id']} 缺少 description，且没有可复用的测试目标")
        item["description"] = description.strip()
    return assigned


def platform_operation_ids(contract, existing=()):
    """Keep trusted references and remap new operations plus their local references."""
    result = deepcopy(contract)
    aliases = {}
    assigned_ids = set()
    def identity_fields(value):
        if isinstance(value, dict):
            return {key: identity_fields(item) for key, item in value.items() if key not in ("op_id", "model_op_id", "bound_ref")}
        return [identity_fields(item) for item in value] if isinstance(value, list) else value
    for operation in result.get("operations", []):
        if not isinstance(operation, dict):
            continue
        old = operation.get("op_id")
        if old in existing:
            if old in assigned_ids:
                raise OutputCompatibilityError("接口重复引用同一平台编号")
            assigned_ids.add(old)
            continue
        identity = identity_fields(operation)
        assigned = "OP-" + canonical_hash(identity)[:12].upper()
        if assigned in assigned_ids:
            raise OutputCompatibilityError("重复的接口定义无法分配唯一平台编号")
        assigned_ids.add(assigned)
        if old and old in aliases and aliases[old] != assigned:
            raise OutputCompatibilityError("多个新接口使用同一模型编号，引用不明确")
        operation["op_id"] = assigned
        if isinstance(old, str):
            aliases[old] = assigned
    def remap(value):
        if isinstance(value, dict):
            return {remap(key): item if key == "model_op_id" else remap(item) for key, item in value.items()}
        if isinstance(value, list):
            return [remap(item) for item in value]
        if isinstance(value, str):
            if value in aliases:
                return aliases[value]
            for old, assigned in aliases.items():
                if value.startswith(old + "."):
                    return assigned + value[len(old):]
        return value
    return remap(result)


def adapt_output(raw, *, context=None, request=None, schema=None):
    context, request = context or {}, request or {}
    name = schema_for(context, request)
    schema = schema or AGENT_OUTPUT_SCHEMAS.get(name, {"type": "object"})
    properties = schema.get("properties", {})
    text_field = next(iter(properties)) if name in ("roundtable", "proposal") else None
    code_field = "content" if name == "code_file" else "code" if name == "code" else None
    if not name and set(properties) == {"code"}:
        code_field = "code"
    result = parse_output(raw, text_field=text_field, code_field=code_field,
                          file_path=request.get("file") if name == "code_file" else None)
    result = canonical_fields(result, properties)
    if len(result) == 1:
        key = next(iter(result))
        if key.lower() in ("result", "data", "output") and key not in properties and isinstance(result[key], dict):
            result = result[key]
    try:
        json.dumps(result, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise OutputCompatibilityError("输出包含非 JSON 数据或非有限数值") from error
    if context.get("verification_draft") and context.get("node_id") == "OBJECTION_VERIFICATION_PLANNING":
        # Preserve partial rows for the planner. Only the frozen plan can enter execution.
        result = canonical_fields(result, {"interface", "cases", "value"})
        if isinstance(result.get("cases"), list):
            result["cases"] = [
                canonical_fields(case, VERIFICATION_CASE_FIELDS) if isinstance(case, dict) else case
                for case in result["cases"]
            ]
        return result
    if name == "requirements" and isinstance(result.get("requirements"), list):
        result["requirements"] = [{**item, "req_id": f"REQ-{i:02d}"} if isinstance(item, dict) else item
                                  for i, item in enumerate(result["requirements"], 1)]
    if name == "guidance" and isinstance(result.get("suggestions"), list):
        for suggestion in result["suggestions"]:
            if isinstance(suggestion, dict) and suggestion.get("verification_cases"):
                suggestion["verification_cases"] = platform_case_ids(suggestion["verification_cases"])
    if name == "objection_review" and context.get("objection_id"):
        existing = context["objection_id"]
        if result.get("objection_id", existing) != existing:
            raise OutputCompatibilityError("复核引用了当前上下文以外的异议")
        result["objection_id"] = existing
    if name == "file_runner" and isinstance(result.get("checks"), list):
        expected = request.get("required_test_ids", [])
        for index, check in enumerate(result["checks"]):
            if not isinstance(check, dict):
                continue
            if not check.get("test_id"):
                if len(expected) == 1:
                    check["test_id"] = expected[0]
                elif len(expected) == len(result["checks"]):
                    check["test_id"] = expected[index]
                else:
                    raise OutputCompatibilityError("无法将检查项唯一绑定到平台测试编号")
            elif check["test_id"] not in expected:
                raise OutputCompatibilityError(f"未知检查 {check['test_id']}：检查项引用了计划外测试编号")
    if isinstance(result.get("cases"), list) and context.get("node_id") == "OBJECTION_VERIFICATION_PLANNING":
        result["cases"] = platform_case_ids(result["cases"], request.get("required_cases", []))
        if context.get("planning_batch") != "outline":
            for case in result["cases"]:
                errors = list(VERIFICATION_CASE_VALIDATOR.iter_errors(case))
                if errors:
                    raise OutputCompatibilityError(f"用例 {case['id']} 缺少有效字段或类型错误：{errors[0].message}")
    for error in Draft202012Validator(schema).iter_errors(result):
        path = ".".join(map(str, error.absolute_path)) or "$"
        if name == "file_runner" and path == "files" and error.validator == "minProperties":
            raise OutputCompatibilityError("MODEL_EMPTY: 没有生成任何文件；file_runner Schema 校验失败")
        raise OutputCompatibilityError(f"{name or 'Agent'} Schema 校验失败，字段 {path}，约束 {error.validator}")
    return result

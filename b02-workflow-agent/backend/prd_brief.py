"""Compact read model and version-pinned evidence for the local workbench."""
from collections import Counter
import hashlib
import json
import re
from uuid import uuid4

from .adapters import specification_texts
from .errors import WorkflowError
from .specification_review import _document, _facts, _fields, _list, _paragraph, _readable, _section, _table


def brief_document(prd, board):
    scope, overview, proposal = prd["scope"], prd["overview"], prd["proposal"]
    requirements = prd["requirements"]
    rid, revision = prd["run_id"], prd["revision"]
    common = specification_texts(overview["constraints"]) + specification_texts(scope.get("nonfunctional"))
    common.extend(specification_texts((board.get("requirements_draft") or {}).get("constraints")))
    counts = Counter(c for r in requirements for c in specification_texts(r.get("constraints")))
    common = list(dict.fromkeys(common + [c for c, count in counts.items() if count > 1]))
    goals = specification_texts(scope.get("goals"))
    goals = [g for g in goals if g not in (overview["problem"], prd["title"], f"交付 {prd['title']} 的首版可验收能力")]
    if not goals:
        goals = specification_texts(proposal.get("objectives"))
    background = []
    if overview["problem"] and overview["problem"] != prd["title"]:
        background.append(_paragraph(overview["problem"]))
    if goals:
        background.append(_list("产品目标", goals))
    actors = specification_texts([item.get("actor") for item in requirements])
    audience = specification_texts(scope.get("target_users"))
    if actors and set(audience) <= {"目标用户（待确认）", "授权用户", "使用关键操作的用户", "目标用户"}:
        audience = actors
    excluded = specification_texts(scope.get("out_of_scope"))
    excluded = [v for v in excluded if v != "未在 goals、requirements 与 constraints 中明确列出的扩展功能"]
    for label, values in (("目标用户", audience), ("范围外", excluded or proposal.get("scope_out"))):
        if specification_texts(values):
            background.append(_list(label, specification_texts(values)))
    if not background:
        background.append(_paragraph("范围以本版功能需求为准。" if requirements else "尚未形成范围，请先完成需求讨论。"))
    constraints = [_list("公共约束", common)] if common else []
    if overview["assumptions"]:
        constraints.append(_list("待验证假设", overview["assumptions"]))
    items = []
    checks = []
    for r in requirements:
        key = r["req_id"]
        title = r.get("title") or r.get("description") or key
        blocks = []
        if r.get("description") and title != r["description"]:
            blocks.append(_paragraph(r["description"]))
        for field, label in (("input_fields", "输入"), ("output_fields", "输出")):
            if r.get(field):
                blocks.append(_fields(label, r[field], default_source="requirement"))
        local = specification_texts(r.get("constraints"))
        specific = [c for c in local if c not in common]
        if specific:
            blocks.append(_list("专属约束", specific))
        refs = [str(common.index(c)+1) for c in local if c in common]
        if refs:
            blocks.append(_paragraph("参见公共约束第 " + "、".join(refs) + " 项。"))
        items.append({"requirement_id":key, **_section(f"{key} · {title} · {r.get('priority') or '未分级'}", *blocks)})
        checks.extend((key, text) for text in specification_texts(r.get("acceptance")) or ["待补充验收条件"])
    if common:
        constraints[0]["ordered"] = True
    issues = specification_texts(prd["open_questions"])
    for issue in board.get("objections") or []:
        if issue.get("status") != "resolved" and issue.get("content"):
            issues.append(f"{issue.get('objection_id') or '待核对'} · {issue['content']}")
    if issues:
        constraints.append(_list("待确认与保留事项", list(dict.fromkeys(issues))))
    architecture = proposal.get("architecture") or {}
    tech = []
    if isinstance(architecture, dict):
        for label, names in (("客户端", ("frontend","client","客户端","前端")), ("服务端", ("backend","server","服务端","后端")),
                             ("数据存储", ("database","storage","数据存储","数据库")), ("主要接口", ("api","apis","interfaces","主要接口","接口"))):
            tech.append((label, next((_readable(architecture[k]) for k in names if architecture.get(k)), "待确认")))
        remaining = {k:v for k,v in architecture.items() if k not in
                     {"frontend","client","客户端","前端","backend","server","服务端","后端","database","storage","数据存储","数据库",
                      "api","apis","interfaces","主要接口","接口"}}
        if remaining:
            tech.append(("其他方案", _readable(remaining)))
    else:
        tech.append(("架构建议", _readable(architecture)))
    sections = [
        _section("产品目标与范围", *background),
        _section("约束与待确认事项", *(constraints or [_paragraph("暂无明确约束或待确认事项。")])),
        _section("功能需求", *([] if items else [_paragraph("等待需求条目。")]), children=items),
        _section("技术方案", _facts("方案建议，选型以设计评审为准", tech)),
        _section("验收标准", _table("验收条件", ("需求编号", "预期结果"), checks) if checks else _paragraph("尚无可核验的需求。")),
    ]
    summary = f"{rid} · r{revision} · {len(items)} 项需求 · " + ("已确认" if prd["status"] == "CONFIRMED" else "草案")
    if prd.get("sha256"):
        summary += " · " + prd["sha256"][:12]
    return _document(prd["title"], summary, f"{rid}_PRD_r{revision}_brief.md", sections)


def scrub(value):
    if isinstance(value, dict):
        return {k:scrub(v) for k,v in value.items()
                if not re.search(r"(?i)(api[_-]?key|authorization|password|secret|cookie|token|headers|credentials)", k)}
    if isinstance(value, (list, tuple)):
        return [scrub(v) for v in value]
    if isinstance(value, str):
        value = re.sub(r"(?i)\b(?:bearer\s+|sk-)[\w./+=-]+", "[已隐藏]", value)
        value = re.sub(r"(?i)(?:authorization|cookie|x-api-key)\s*[:=：][^\n]+", "[已隐藏]", value)
        value = re.sub(r"(?i)(\b[a-z][a-z0-9+.-]*://)[^/\s@]+:[^/\s@]+@", r"\1[已隐藏]@", value)
        return re.sub(r"""(?i)(?:api[_-]?key|token|password|secret|密钥|密码)["']?\s*[:=：]\s*[^\n]+""", "[已隐藏]", value)
    return value


def capture(run, messages):
    board = run["blackboard"]
    from .prd import build_prd_document
    from .prd_standard import standard_document
    prd = build_prd_document(run)
    brief = brief_document(prd, board)
    fields = ("claims","objections","discussion_issues","decisions","stances","signoffs","user_context",
              "clarification_history","semantic_review","semantic_risk_acceptance","open_questions")
    return scrub({"schema_version":"discussion.v1", "run_id":run["run_id"], "revision":prd["revision"],
                  "r1_id":prd.get("r1_id"), "r1_sha256":prd.get("sha256"), "updated_at":run.get("updated_at"),
                  "brief":brief["markdown"], "standard":standard_document(prd, board, brief)["markdown"],
                  "budget":run.get("budget"), "failure":run.get("failure"),
                  "messages":list(reversed(messages)), "events":run["events"],
                  "discussion":{key:board[key] for key in fields if key in board}})


def freeze(store, document):
    """Persist before the old PRD is superseded. Only the digest enters normal page reads."""
    body = json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2).encode()
    key = hashlib.sha256(body).hexdigest()
    path = store.data_dir / f"{document['run_id']}.{key}.archive"
    if not path.exists():
        temporary = path.with_suffix("." + uuid4().hex + ".tmp")
        try:
            temporary.write_bytes(body)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    if path.is_symlink() or path.read_bytes() != body:
        raise WorkflowError("讨论归档内容异常，未保存新版本。", 409)
    return key


def read_archive(store, run, revision, messages):
    from .prd import current_prd_revision
    if revision == current_prd_revision(run):
        return capture(run, messages())
    key = next((v.get("archive_sha256") for v in run["blackboard"].get("prd_versions", [])
                if v.get("revision") == revision), None)
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{64}", key):
        raise WorkflowError("此版本没有可核对的讨论归档。", 404)
    return read_frozen(store, run["run_id"], revision, key)


def read_frozen(store, run_id, revision, key):
    if (not re.fullmatch(r"RUN-[A-Za-z0-9_-]+", str(run_id))
            or not re.fullmatch("[a-f0-9]{64}", str(key)) or type(revision) is not int):
        raise WorkflowError("讨论快照标识无效。", 409)
    path = store.data_dir / f"{run_id}.{key}.archive"
    if path.is_symlink() or not path.is_file():
        raise WorkflowError("历史讨论归档已缺失。", 409)
    body = path.read_bytes()
    if hashlib.sha256(body).hexdigest() != key:
        raise WorkflowError("历史讨论归档摘要不匹配。", 409)
    result = json.loads(body)
    if result["run_id"] != run_id or result["revision"] != revision:
        raise WorkflowError("历史讨论归档版本不匹配。", 409)
    return result

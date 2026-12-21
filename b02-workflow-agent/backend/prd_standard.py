"""A five-section reading view of the existing PRD, without discussion transcripts."""
from .adapters import specification_texts
from .prd import proposal_label
from .prd_brief import brief_document
from .specification_review import _document, _list, _paragraph, _readable, _section, _table


def _lines(value):
    """Keep structured proposal items readable, including nested validation plans."""
    if isinstance(value, dict):
        result = []
        for key, data in value.items():
            parts = _lines(data)
            if parts:
                result.append(f"{proposal_label(key)}（{'、'.join(parts)}）")
        return ["，".join(result)] if result else []
    if isinstance(value, (tuple, list)):
        return list(dict.fromkeys(text for item in value for text in _lines(item)))
    return specification_texts(value) if isinstance(value, str) else [] if value is None else [_readable(value)]


def _extend(blocks, label, values, *, ordered=False):
    existing = set()
    for block in blocks:
        existing.update(block.get("items", []))
        existing.add(block.get("text", ""))
    entries = [line for line in _lines(values) if line not in existing]
    if entries:
        blocks.append(_list(label, entries, ordered=ordered))


def _constraints(base, board, proposal):
    blocks = list(base["blocks"])
    if blocks == [_paragraph("暂无明确约束或待确认事项。")]:
        blocks.clear()
    _extend(blocks, "隐私与安全", proposal.get("privacy_and_security"))
    _extend(blocks, "方案风险与应对", proposal.get("risks"))
    retained = (board.get("r1") or {}).get("accepted_risks") or []
    rows = []
    for risk in retained:
        if not isinstance(risk, dict) or not risk.get("summary"):
            continue
        status = {"accepted": "已接受", "deferred": "暂缓"}.get(risk.get("status"), "保留")
        rows.append((status, risk["summary"], risk.get("affected_req_ids") or "项目范围",
                     risk.get("rationale") or "未记录", risk.get("verification") or "待明确"))
    if rows:
        blocks.append(_table("确认时保留的风险", ("处置", "风险", "影响范围", "依据", "复核方式"), rows))
    return _section("约束、风险与待确认事项", *(blocks or base["blocks"]))


def _requirement(base, item, audience):
    blocks = list(base["blocks"])
    flow = specification_texts(item.get("main_flow"))
    description = item.get("description")
    if flow and description in flow and blocks and blocks[0] == _paragraph(description):
        blocks.pop(0)
    intro = []
    actor = item.get("actor")
    if actor and audience != {actor}:
        intro.append(_paragraph(f"参与者　{actor}"))
    _extend(intro, "前置条件", item.get("preconditions"))
    _extend(intro, "主流程", flow, ordered=True)
    _extend(intro, "异常与边界场景", item.get("exception_flows"))
    # Description first, then the interaction, then field tables and constraints.
    pos = 1 if blocks and blocks[0]["kind"] == "paragraph" and blocks[0]["text"] == description else 0
    blocks[pos:pos] = intro
    return {**base, "blocks": blocks}


def standard_document(prd, board, brief=None):
    brief = brief or brief_document(prd, board)
    goal, limits, features, technology, _ = brief["sections"]
    proposal = prd["proposal"]
    background = list(goal["blocks"])
    _extend(background, "项目背景", proposal.get("background"))
    _extend(background, "首期范围", [proposal.get("scope_in"), proposal.get("mvp")])
    _extend(background, "核心流程", proposal.get("key_flows"), ordered=True)
    audience = {v for b in background if b.get("title") == "目标用户" for v in b.get("items", [])}
    children, rows = [], []
    methods = {"test": "测试", "manual": "人工核验", "contract": "契约校验", "acceptance": "功能验收"}
    for base, item in zip(features["sections"], prd["requirements"], strict=True):
        children.append(_requirement(base, item, audience))
        method = methods.get(item.get("verification"), item.get("verification") or "待明确")
        for index, expected in enumerate(specification_texts(item.get("acceptance")), 1):
            rows.append((item["req_id"], f"{item['req_id']}-{index:02d}", method, expected))
    tech = []
    _extend(tech, "方案概述", proposal.get("summary"))
    if proposal.get("architecture"):
        tech.extend(technology["blocks"])
    if not tech:
        tech.append(_paragraph("当前需求尚未确定技术方案。"))
    checks = []
    if rows:
        checks.append(_table("验收条件", ("需求编号", "用例", "验证方式", "预期结果"), rows))
    missing = [r["req_id"] for r in prd["requirements"] if not specification_texts(r.get("acceptance"))]
    if missing:
        checks.append(_list("尚未明确验收条件的需求", missing))
    _extend(checks, "验证计划", proposal.get("validation_plan"))
    _extend(checks, "成功指标", proposal.get("success_metrics"))
    sections = [
        _section(goal["title"], *background),
        _constraints(limits, board, proposal),
        _section(features["title"], *features["blocks"], children=children),
        _section(technology["title"], *tech),
        _section("验收标准", *(checks or [_paragraph("尚无可核验的需求。")])),
    ]
    summary = f"{brief['summary']} · {len(rows)} 条验收条件"
    return _document(prd["title"], summary, brief["filename"].replace("_brief.md", "_standard.md"), sections)

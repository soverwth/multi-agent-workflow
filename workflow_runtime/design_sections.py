"""Structured design sections shared by B02 refinement and B01 planning."""

from __future__ import annotations

from typing import Any, Iterable


DESIGN_SECTION_TITLES = {
    "architecture": "系统架构设计",
    "technology": "技术选型",
    "modules": "功能模块设计",
    "flows": "业务流程设计",
    "ui": "界面与交互设计",
    "security": "安全设计",
    "deployment": "工程与部署设计",
    "decisions": "设计决策",
}


def _texts(value: Any, path: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f"{path} 必须是非空字符串组成的数组")
    return list(dict.fromkeys(item.strip() for item in value))


def normalize_design_sections(raw: Any, design_ids: Iterable[str]) -> dict[str, list[dict]]:
    """Validate optional sections and their references without inventing missing designs."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("design_sections 必须是对象")
    unknown = raw.keys() - DESIGN_SECTION_TITLES.keys()
    if unknown:
        raise ValueError("未支持的设计章节：" + "、".join(sorted(map(str, unknown))))

    known_ids = set(design_ids)
    result = {}
    for key in DESIGN_SECTION_TITLES:
        rows = raw.get(key, [])
        if not isinstance(rows, list):
            raise ValueError(f"design_sections.{key} 必须是数组")
        records = []
        for index, row in enumerate(rows):
            path = f"design_sections.{key}[{index}]"
            if not isinstance(row, dict) or not isinstance(row.get("title"), str) or not row["title"].strip():
                raise ValueError(f"{path} 缺少标题")
            details = _texts(row.get("details"), f"{path}.details")
            if not details:
                raise ValueError(f"{path} 缺少设计内容")
            refs = _texts(row.get("design_refs", []), f"{path}.design_refs")
            if not refs and key in {"modules", "flows", "ui"}:
                raise ValueError(f"{path} 缺少设计条目引用")
            invalid = set(refs) - known_ids
            if invalid:
                raise ValueError(f"{path} 引用了未登记的设计条目：" + "、".join(sorted(invalid)))
            records.append({"title": row["title"].strip(), "details": details, "design_refs": refs})
        if records:
            result[key] = records
    return result


def reviewable_design(spec: dict) -> dict:
    """Return the design content signed by the semantic review."""
    content = {
        "requirements": spec.get("requirements", []),
        "design_entries": spec.get("design_entries", []),
        "contract": spec.get("contract", {}),
    }
    if spec.get("design_sections"):
        content["design_sections"] = spec["design_sections"]
    return content

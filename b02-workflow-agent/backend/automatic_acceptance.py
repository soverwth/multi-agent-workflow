"""Derive acceptance from verifiable evidence, independently of task success."""
from __future__ import annotations

import hashlib
import html
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from threading import Lock

from .delivery import FULL_WEB, sanitized_environment
from .fullstack_scaffold import build_fullstack_scaffold, write_scaffold

PROBE_LOCK = Lock()

# Only these exact assertions are exercised by the bundled browser suite.
TASK_ASSERTIONS = {
    "页面有「新增任务」按钮", "输入标题提交后，新任务出现在列表中",
    "接口提交纯空白标题或无效优先级时返回 400，列表无新增任务",
    "筛选只显示匹配项", "刷新列表后已创建的任务仍存在",
    "高优先级的已完成任务在待办筛选下不可见，切回已完成后可见",
    "重启服务并刷新后仍能读到已完成状态，删除后刷新不再显示该任务",
}


def template_files(root, files):
    """Reconstruct trusted sources. Neither import nor run code from a delivery."""
    name = "frontend/index.html"
    if name not in files or (root / name).stat().st_size > 64000:
        return None
    page = (root / name).read_text("utf-8", errors="replace")
    match = re.search(r"<h1>([^<]{1,480})</h1>", page)
    if not match:
        return None
    template = build_fullstack_scaffold(html.unescape(match[1]))
    trusted = {}
    for path in ("frontend/index.html", "frontend/app.js", "frontend/styles.css", "backend/app.py"):
        content = template[path]
        if files.get(path) not in {hashlib.sha256(content.replace("\n", nl).encode()).hexdigest()
                                  for nl in ("\n", "\r\n")}:
            return None
        trusted[path] = content
    return trusted


def probe_template(template, criteria=None):
    script = Path(__file__).resolve().parents[2] / "frontend/tests/acceptTaskApp.mjs"
    try:
        with tempfile.TemporaryDirectory(prefix="wf-review-") as temp:
            write_scaffold(Path(temp), template)
            selected = set(criteria or TASK_ASSERTIONS)
            parts = [key for key, labels in {
                "invalid": {"接口提交纯空白标题或无效优先级时返回 400，列表无新增任务"},
                "create": {"输入标题提交后，新任务出现在列表中"},
                "refresh": {"刷新列表后已创建的任务仍存在"},
                "filter": {"筛选只显示匹配项", "高优先级的已完成任务在待办筛选下不可见，切回已完成后可见"},
                "restart": {"重启服务并刷新后仍能读到已完成状态，删除后刷新不再显示该任务"},
            }.items() if labels & selected]
            result = subprocess.run(["node", str(script), sys.executable, "page", *parts], cwd=temp, env=sanitized_environment(),
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=65,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode == 0 and result.stdout.strip() == b"PASS":
                return "pass", "独立数据库与浏览器复测通过，已核验本需求的验收条件。"
            if result.returncode == 2:
                return "fail", "本需求的隔离复测未通过，请核对操作与接口响应。"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "pending", "未完成隔离复测，请检查 Node.js 22、Chrome 或 Edge 及本机端口后重试。"


def signed_tests(req, entries, tasks, signed, files, required_paths):
    """Require the plan's explicit design-to-test links, not model-authored test claims."""
    bound = [d for d in entries if isinstance(d, dict) and req["id"] in (d.get("req_refs") or [])]
    if not bound or any(not d.get("test_refs") or not d.get("design_id") for d in bound):
        return None
    # The final entry and executable dependencies must also be covered by verified artifacts.
    covered = set()
    passed = {}
    for t in tasks:
        if t["task_id"] not in signed or t["state"] != "SUCCEEDED":
            continue
        prescribed = set(t.get("required_test_ids") or [])
        actual = {case.get("test_id") for case in t.get("test_results") or [] if case.get("status") == "PASS"}
        if not prescribed or not prescribed <= actual:
            continue
        covered.update(a["path"] for a in t.get("artifacts") or []
                       if a.get("sha256") and files.get(a.get("path")) == a["sha256"])
        if t["task_id"] in req["tasks"]:
            for design in t.get("design_refs") or []:
                passed.setdefault(design, set()).update(prescribed)
    if not files or not required_paths <= covered:
        return None
    tests = set()
    for design in bound:
        refs = design["test_refs"]
        if not isinstance(refs, list) or not all(isinstance(r, str) and r for r in refs):
            return None
        if not set(refs) <= passed.get(design["design_id"], set()):
            return None
        tests.update(refs)
    return "独立签名已核验，设计关联验收测试全部通过：" + "、".join(sorted(tests))


def page_hints(root, files, entry):
    """Diagnostics only. Static inspection can neither certify nor disprove JS behavior."""
    if entry not in files or (root / entry).stat().st_size > 1_000_000:
        return []
    raw = (root / entry).read_bytes()
    if hashlib.sha256(raw).hexdigest() != files[entry]:
        return []
    source = raw.decode("utf-8", "replace")
    if re.search(r"<form\b|<script\b[^>]*\bsrc\s*=|addEventListener|\.onclick\s*=|\.on\s*\(", source, re.I):
        return []
    hints = []
    for tag, label in re.findall(r"<button\b([^>]{0,512})>([^<>]{1,40})</button>", source, re.I):
        if not re.search(r"\bon\w+\s*=|\b(?:disabled|form|popovertarget|commandfor)\b", tag, re.I):
            hints.append("「" + label.strip() + "」未发现点击绑定，请实测按钮能否产生预期结果。")
    return list(dict.fromkeys(hints))[:5]


def assess(req, rules, *, eligible, signed_proof, probe):
    if any(r["status"] == "fail" for r in rules):
        return "fail", "页面检查未通过。"
    if not eligible:
        return "pending", "仅对真实执行成功且交付文件完整、摘要一致的版本自动验收。"
    if not req["tasks"] or not req["criteria"] or not all(c.strip() for c in req["criteria"]):
        return "pending", "缺少关联任务或明确的验收条件。"
    if any(r["status"] != "pass" for r in rules):
        return "pending", "页面检查尚无结果。"
    if probe and set(req["criteria"]) <= TASK_ASSERTIONS:
        return probe["verdict"], probe["evidence"]
    if signed_proof:
        return "pass", signed_proof
    return "pending", "缺少覆盖本需求和交付文件的独立签名测试。请补充受控测试或记录行为复测证据。"

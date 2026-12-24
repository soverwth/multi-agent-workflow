"""Private, resumable drafts for one full-web delivery node."""

import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _brief(context):
    rows, constraints = [], {}
    for item in context.get("requirements", []):
        rows.append({key: item[key] for key in ("req_id", "title", "description", "acceptance") if key in item})
        for rule in item.get("constraints") or []:
            constraints[str(rule)] = None
    return {"title": context.get("title"), "requirements": rows, "constraints": list(constraints)}


def _inputs(stage, drafts, upstream):
    # Reserve space for the actual API before excerpts of prototypes and reports.
    inputs = {}
    remaining = 42000 if stage == "verification" else 30000
    for path, body in sorted(drafts.items(), key=lambda pair: (pair[0] != "backend/app.py", pair[0])):
        excerpt = body[:min(18000, remaining)]
        if excerpt:
            inputs[path] = excerpt
            remaining -= len(excerpt)
    for path, body in upstream.items():
        if not remaining:
            break
        if path in drafts:
            continue
        relevant = (stage == "backend" and path.endswith(".py")
                    or stage == "frontend" and path.endswith((".html", ".css", ".js"))
                    or stage == "verification" and path.startswith("evidence/"))
        excerpt = body[:min(1800 if relevant else 350, remaining)]
        inputs[path] = excerpt
        remaining -= len(excerpt)
    return inputs


class StagedDelivery:
    def __init__(self, root: Path, request: dict, upstream: dict):
        self.request = request
        self.upstream = upstream
        self.path = root / ".runtime" / "drafts" / request["run_id"] / (_digest(request["task_id"]) + ".json")
        if not self.path.resolve().is_relative_to(root):
            raise ValueError("PATH_OUT_OF_SCOPE: 暂存路径越界")
        # Budgets and attempt numbers may change on retry. Content and scope must match.
        transient = {"attempt_id", "previous_output_truncations", "learned_output_limit",
                     "last_truncated_limit", "timeout", "retry_budget"}
        self.binding = _digest([1, {k: v for k, v in request.items() if k not in transient}, upstream])

    def _load(self):
        if not self.path.is_file():
            return {}
        try:
            cached = json.loads(self.path.read_text(encoding="utf-8"))
            parts = cached["parts"]
            if isinstance(parts, dict) and cached["digest"] == _digest([self.binding, parts]):
                return parts
        except (KeyError, TypeError, ValueError):
            pass
        return {}

    def _save(self, parts):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=self.path.parent, delete=False, mode="w", encoding="utf-8") as f:
            json.dump({"parts": parts, "digest": _digest([self.binding, parts])}, f, ensure_ascii=False)
        try:
            os.replace(f.name, self.path)
        finally:
            Path(f.name).unlink(missing_ok=True)

    def clear(self):
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            # A cleanup error after publication must never trigger a second dispatch.
            pass

    def generate(self, generate, validate, progress):
        task = {**self.request, "delivery_context": _brief(self.request["delivery_context"])}
        parts, files = self._load(), {}
        for stage, label, entry in (("backend", "1/3 后端接口", "backend/app.py"),
                                    ("frontend", "2/3 前端联调", "frontend/index.html")):
            scope = [stage + "/**"]
            subtask = {**task, "delivery_stage": stage, "write_scope": scope,
                       "required_test_ids": [], "outputs": [entry], "delivery_manifest": [entry]}
            cached = stage in parts
            response = ({"files": parts[stage]} if cached else
                        generate(subtask, _inputs(stage, files, self.upstream), delivery_stage=label))
            progress("validate", delivery_stage=label, reused=cached)
            part = validate(response, subtask, budget=100_000)
            if entry not in part:
                raise ValueError("MODEL_OUTPUT_INVALID: 交付任务缺少入口文件: " + entry)
            files.update(part)
            if not cached:
                parts[stage] = part
                self._save(parts)

        docs = [p for p in task["write_scope"] if p not in ("backend/**", "frontend/**")]
        final = {**task, "delivery_stage": "verification", "write_scope": docs,
                 "delivery_manifest": ["README.md"]}
        result = generate(final, _inputs("verification", files, self.upstream),
                          delivery_stage="3/3 说明与验收检查")
        notes = validate(result, final, budget=60_000)
        if "README.md" not in notes or files.keys() & notes.keys():
            raise ValueError("MODEL_OUTPUT_INVALID: 说明阶段缺少 README.md 或改写了源码")
        return {**result, "files": {**files, **notes}}

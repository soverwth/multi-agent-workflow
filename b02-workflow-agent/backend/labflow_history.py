"""One-time, insert-only import of the reviewed LabFlow case on this branch."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from .history import OBSERVATION_TABLES, TASK_RUN_TABLES


CASE = "LabFlow-V1"
AUTO_RUN = "TASK-RUN-171C46B0D62A"
BASE_RUN = "TASK-RUN-3E22CE20BD84"
NEW_RUNS = (BASE_RUN, AUTO_RUN)
RUN_TITLES = {
    AUTO_RUN: "LabFlow V1 · 自动返工验收版",
    BASE_RUN: "LabFlow V1 · 自动返工前版本",
    "TASK-RUN-0AAFEA66FB0D": "LabFlow V1 · 人工复核版",
    "TASK-RUN-1B702DDF": "LabFlow V1 · 原始执行与 T23 修复",
    "TASK-RUN-A85BCB2F": "LabFlow V1 · 模拟初始记录",
}
# Pin the reviewed manifest. Never execute archived SQL, operator profiles or scripts.
PREVIOUS_SHA256 = "c07a97454cd350c3f4ea20f6c53d3285f0df843ac6b5297fb0f70f2eb54a0d7f"
MANIFEST_SHA256 = "27b991eaf629c53f21b94d21866ebb5d7e9403ab184bc25f60f64d73ea1e76e9"
TABLES = {
    "main": ("task-state", ("task_plans", "task_runs",
                            *(t for t in TASK_RUN_TABLES if t != "task_runs"),
                            *OBSERVATION_TABLES, "conversation_messages")),
    "discussion": ("conversation", ("conversation_messages",)),
    "baselines": ("baseline-history", ("design_baselines", "r1_baselines")),
    "repairs": ("repairs", ("jobs",)),
}


def _payload(archive: Path):
    manifest = (archive / "SHA256SUMS").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != MANIFEST_SHA256:
        raise ValueError("SHA256SUMS 与发布版本不符")
    sums = {name: digest for digest, name in
            (line.split("  ", 1) for line in manifest.decode("utf-8").splitlines())}

    def read(name):
        source = archive / name
        if source.resolve() != source:
            raise ValueError(f"归档文件路径异常 {name}")
        content = source.read_bytes()
        if hashlib.sha256(content).hexdigest() != sums[name]:
            raise ValueError(f"归档文件校验失败 {name}")
        return content

    rows = {}
    for alias, (folder, tables) in TABLES.items():
        for table in tables:
            lines = read(f"records/{folder}/{table}.jsonl").decode("utf-8").splitlines()
            rows[alias, table] = [json.loads(line) for line in lines]
    files = {
        name: read(name) for name in sums
        if name.startswith(("b02-workflow-agent/data/RUN-", "work/deliverables/"))
    }
    return rows, files


def _merge(db, alias, table, rows):
    if not rows:
        return
    # Identifiers come from the local schema, never from the archive.
    columns = [r[1] for r in db.execute(f"PRAGMA {alias}.table_info({table})")]
    names = ",".join(columns)
    placeholders = ",".join("?" for _ in columns)
    same = " AND ".join(f"{key} IS ?" for key in columns)
    for row in rows:
        if row.keys() != set(columns):
            raise ValueError(f"{table} 字段不匹配")
        values = tuple(row[key] for key in columns)
        try:
            db.execute(f"INSERT INTO {alias}.{table} ({names}) VALUES ({placeholders})", values)
        except sqlite3.IntegrityError:
            if not db.execute(f"SELECT 1 FROM {alias}.{table} WHERE {same}", values).fetchone():
                raise ValueError(f"{table} 存在同编号的不同记录") from None


def _install_files(repo, files, created):
    missing = []
    for name, content in files.items():
        path = repo / name
        if path.resolve() != path:
            raise ValueError(f"本地路径指向链接 {name}")
        if not path.exists():
            missing.append((path, content))
        elif not path.is_file() or path.read_bytes() != content:
            raise ValueError(f"已有同名文件且内容不同 {name}")
    for path, content in missing:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            created.append(path)
            stream.write(content)


def _upgrade(db, rows, files):
    # Never replay old records, including files that the owner edited or deleted.
    for plan in rows["main", "task_plans"]:
        if not db.execute("SELECT 1 FROM task_plans WHERE plan_id=? AND input_snapshot=? AND document_json=?",
                          (plan["plan_id"], plan["input_snapshot"], plan["document_json"])).fetchone():
            raise ValueError("原 LabFlow 计划已移除或更改，已保留本地历史")
    additions = {key: [r for r in records if r.get("run_id") in NEW_RUNS]
                 for key, records in rows.items() if key[0] == "main"}
    paths = {f"work/deliverables/.runtime/{rid}.json" for rid in NEW_RUNS}
    directories = tuple(f"work/deliverables/{rid}/" for rid in NEW_RUNS)
    return additions, {k: v for k, v in files.items() if k in paths or k.startswith(directories)}


def _import(repo: Path, archive: Path, database: Path) -> str:
    from b03_implementation.repair_state import RepairState

    created = []
    data = database.parent
    with closing(sqlite3.connect(database, timeout=10)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS imported_cases (name TEXT PRIMARY KEY, digest TEXT NOT NULL)")
        if db.execute("SELECT 1 FROM imported_cases WHERE name=? AND digest=?", (CASE, MANIFEST_SHA256)).fetchone():
            return "already_imported"
        rows, files = _payload(archive)
        for target in (data / "conversation.db", data / "baseline-history.db",
                       repo / "work/repairs/repairs.sqlite"):
            if target.resolve() != target.absolute():
                raise ValueError(f"数据库路径指向链接 {target.name}")
        jobs = RepairState(repo / "work" / "repairs")
        db.execute("ATTACH DATABASE ? AS discussion", (str(data / "conversation.db"),))
        db.execute("ATTACH DATABASE ? AS baselines", (str(data / "baseline-history.db"),))
        db.execute("ATTACH DATABASE ? AS repairs", (str(jobs.db),))
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                # The marker belongs to the import, not individual records. Respect later deletions.
                marker = db.execute("SELECT digest FROM imported_cases WHERE name=?", (CASE,)).fetchone()
                if marker == (MANIFEST_SHA256,):
                    return "already_imported"
                if marker:
                    if marker != (PREVIOUS_SHA256,):
                        raise ValueError("本地已有其他版本的 LabFlow 档案，未覆盖")
                    rows, files = _upgrade(db, rows, files)
                for (alias, table), records in rows.items():
                    _merge(db, alias, table, records)
                _install_files(repo, files, created)
                db.execute("INSERT INTO imported_cases VALUES (?,?) ON CONFLICT(name) DO UPDATE SET digest=excluded.digest",
                           (CASE, MANIFEST_SHA256))
        except Exception:
            for path in reversed(created):
                path.unlink(missing_ok=True)
            raise
    return "imported"


def import_labflow(root: Path, task_db: Path, deliverables: Path) -> dict | None:
    """Only seed the standard workspace. An unusable demo must not block normal startup."""
    repo = root.resolve().parent
    archive = repo / "cases" / CASE
    if (not archive.is_dir() or root.name != "b02-workflow-agent"
            or task_db.resolve() != repo / "b02-workflow-agent/data/task-state.db"
            or deliverables.resolve() != repo / "work/deliverables"):
        return None
    try:
        return {"status": _import(repo, archive, task_db)}
    except (OSError, ValueError, sqlite3.Error, RuntimeError) as error:
        return {"status": "skipped", "reason": str(error)}

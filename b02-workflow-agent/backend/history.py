"""Permanently remove the files and database rows owned by one history entry."""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from typing import Iterable, Protocol

from .errors import WorkflowError


OBSERVATION_TABLES = ("observations", "model_calls")
TASK_RUN_TABLES = ("task_run_tasks", "task_attempts", "task_run_events", "task_run_checkpoints", "task_runs")


class _RowStore(Protocol):
    db_path: str


def _direct_path(parent: Path, name: str, *, directory: bool) -> Path:
    path = parent / name
    if path.parent != parent:
        raise WorkflowError("历史文件路径不在运行目录内。", 409)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    is_link = stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )
    expected_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if is_link or not expected_type or path.resolve() != path:
        raise WorkflowError("历史文件路径指向链接或意外的文件类型，无法删除。", 409)
    return path


def _delete_rows(run_id: str, stores: Iterable[tuple[_RowStore | None, tuple[str, ...]]]) -> None:
    # Declared stores may share a DB. Use one SQLite transaction across all of them.
    databases = {}
    for store, tables in stores:
        if store is not None:
            path = Path(store.db_path).resolve(strict=True)
            databases.setdefault(path, []).extend(tables)
    if not databases:
        return
    with closing(sqlite3.connect(next(iter(databases)), timeout=10)) as conn:
        aliases = ["main"]
        for index, path in enumerate(list(databases)[1:], 1):
            alias = f"history_{index}"
            conn.execute(f"ATTACH DATABASE ? AS {alias}", (str(path),))
            aliases.append(alias)
        conn.execute("BEGIN IMMEDIATE")
        with conn:
            for alias, tables in zip(aliases, databases.values()):
                for table in dict.fromkeys(tables):
                    conn.execute(f"DELETE FROM {alias}.{table} WHERE run_id = ?", (run_id,))


def delete_history_record(
    run_id: str,
    *,
    record_exists: bool,
    root: Path,
    local_names: tuple[str, ...],
    stores: Iterable[tuple[_RowStore | None, tuple[str, ...]]],
    directories: bool = False,
) -> None:
    """Stage local files before committing the row deletion, restoring them on rollback."""
    root = root.resolve()
    pending_root = _direct_path(root, ".history-deletions", directory=True)
    # Use an opaque basename even for old task identifiers that could not own a preview path.
    key = hashlib.sha256(run_id.encode()).hexdigest()
    pending = _direct_path(pending_root, key, directory=True)
    if not record_exists and not pending.is_dir():
        raise WorkflowError("历史记录不存在。", 404)

    paths = [_direct_path(root, name, directory=directories) for name in local_names]
    moved = []
    try:
        for source in paths:
            if not source.exists():
                continue
            pending.mkdir(parents=True, exist_ok=True)
            destination = _direct_path(pending, source.name, directory=directories)
            if destination.exists():
                raise WorkflowError("同一运行有尚未清理的文件，无法覆盖。", 409)
            source.rename(destination)
            moved.append((source, destination))
        _delete_rows(run_id, stores)
    except (OSError, sqlite3.Error, WorkflowError) as error:
        for source, destination in reversed(moved):
            destination.rename(source)
        if pending.is_dir() and not any(pending.iterdir()):
            pending.rmdir()
        if isinstance(error, WorkflowError):
            raise
        raise WorkflowError("删除历史记录失败，请检查本地文件和数据库权限后重试。", 500) from error

    if pending.is_dir():
        try:
            pending = _direct_path(pending_root, key, directory=True)
            for name in local_names:
                path = _direct_path(pending, name, directory=directories)
                if directories:
                    if path.is_dir():
                        # The quarantine hash can push nested evidence files beyond MAX_PATH.
                        # Only extend the absolute local path checked by _direct_path above.
                        if os.name == "nt" and len(path.drive) == 2:
                            path = Path("\\\\?\\" + str(path))
                        shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)
            pending.rmdir()
        except OSError as error:
            raise WorkflowError("记录已移除，本地文件清理未完成。关闭占用文件的程序后可重试。", 500) from error

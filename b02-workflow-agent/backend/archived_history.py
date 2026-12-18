"""Read-only views for completed project bundles checked into the repository."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal, TypedDict
from urllib.parse import quote
from zipfile import BadZipFile, ZipFile, ZipInfo

from .errors import WorkflowError

ARCHIVE_SUFFIX = "-项目成果.zip"
ARCHIVE_PAGE_LIMIT = 2 * 1024 * 1024
RUN_ID = re.compile(r"TASK-RUN-[A-Z0-9]+(?:-[A-Z0-9]+)*")
DISCUSSION_ID = re.compile(rb"(?<![A-Z0-9-])RUN-[A-Z0-9]{10}(?![A-Z0-9-])")
MEDIA_TYPES = {
    "html": "text/html; charset=utf-8",
    "contract": "application/json; charset=utf-8",
    "evidence": "text/plain; charset=utf-8",
}


class ArchivedDocument(TypedDict):
    kind: Literal["contract", "evidence"]
    path: str
    url: str


class ArchivedRun(TypedDict):
    title: str
    run_id: str
    source_discussion_run_id: str | None
    process_url: str
    delivery_url: str
    documents: list[ArchivedDocument]


def _archive_path(root: Path, name: str) -> Path:
    if not name.endswith(ARCHIVE_SUFFIX) or any(char in name for char in ("/", "\\", ":", "\x00")):
        raise WorkflowError("归档文件不存在。", 404)
    root = root.resolve()
    path = root / name
    if not path.is_file() or path.resolve() != path:
        raise WorkflowError("归档文件不存在。", 404)
    return path


def _member_info(bundle: ZipFile, member: str) -> ZipInfo:
    info = bundle.getinfo(member)
    if info.is_dir() or info.file_size > ARCHIVE_PAGE_LIMIT or info.flag_bits & 0x1:
        raise ValueError("Archive member cannot be displayed")
    return info


def _member_kind(member: str) -> Literal["html", "contract", "evidence"] | None:
    parts = member.split("/")
    if (
        len(parts) < 2 or not RUN_ID.fullmatch(parts[0])
        or any(part in {"", ".", ".."} for part in parts) or "\\" in member or "\x00" in member
    ):
        return None
    if member.endswith(".html"):
        return "html"
    if len(parts) == 4 and parts[1:3] == ["src", "api"] and member.endswith(".json"):
        return "contract"
    if len(parts) >= 3 and parts[1] == "evidence" and member.endswith(".md"):
        return "evidence"
    return None


def _archived_documents(bundle: ZipFile, run_id: str, archive_url: str) -> list[ArchivedDocument]:
    documents: list[ArchivedDocument] = []
    for member in sorted(set(bundle.namelist())):
        owner, _, relative_path = member.partition("/")
        if owner != run_id:
            continue
        kind = _member_kind(member)
        if kind not in ("contract", "evidence"):
            continue
        try:
            _member_info(bundle, member)
        except ValueError:
            continue
        documents.append({"kind": kind, "path": relative_path, "url": f"{archive_url}/{quote(relative_path)}"})
    return documents


def list_archived_runs(root: Path) -> list[ArchivedRun]:
    archives: list[ArchivedRun] = []
    for candidate in sorted(root.glob(f"*{ARCHIVE_SUFFIX}")):
        try:
            archive = _archive_path(root, candidate.name)
            with ZipFile(archive) as bundle:
                for member in dict.fromkeys(bundle.namelist()):
                    run_id, _, filename = member.partition("/")
                    if filename != "process.html" or not RUN_ID.fullmatch(run_id):
                        continue
                    try:
                        _member_info(bundle, f"{run_id}/index.html")
                        report = bundle.read(_member_info(bundle, member))
                    except (BadZipFile, KeyError, RuntimeError, ValueError):
                        continue
                    sources = set(DISCUSSION_ID.findall(report))
                    archive_url = f"/history-archives/{quote(archive.name, safe='')}/{run_id}"
                    archives.append({
                        "title": archive.name.removesuffix(ARCHIVE_SUFFIX),
                        "run_id": run_id,
                        "source_discussion_run_id": sources.pop().decode("ascii") if len(sources) == 1 else None,
                        "process_url": f"{archive_url}/process.html",
                        "delivery_url": f"{archive_url}/index.html",
                        "documents": _archived_documents(bundle, run_id, archive_url),
                    })
        except (WorkflowError, BadZipFile, OSError):
            continue
    return archives


def archived_member(root: Path, archive_name: str, member: str) -> tuple[bytes, str]:
    kind = _member_kind(member)
    if kind is None:
        raise WorkflowError("归档文件不存在。", 404)
    run_id = member.split("/", 1)[0]
    archive = _archive_path(root, archive_name)
    try:
        with ZipFile(archive) as bundle:
            _member_info(bundle, f"{run_id}/process.html")
            return bundle.read(_member_info(bundle, member)), MEDIA_TYPES[kind]
    except (BadZipFile, KeyError, OSError, RuntimeError, ValueError) as error:
        raise WorkflowError("归档文件不存在。", 404) from error

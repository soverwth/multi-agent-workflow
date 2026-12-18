"""成果交付运行时：交付类型、版本清单、交付说明、源码包与受控进程注册表。

本模块只依赖标准库，供 B02 HTTP 层与测试直接调用。所有新增能力都是附加式：
旧运行没有 delivery_type / build-info / registry 文件时会回退到单页契约。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SINGLE_PAGE = "single-page"
FULL_WEB = "full-web-project"
EXE_PACKAGE = "exe"
DELIVERY_TYPES = (SINGLE_PAGE, FULL_WEB, EXE_PACKAGE)

# 每类交付的最小入口清单。single-page 保持历史契约不变。
DELIVERY_ENTRIES: dict[str, tuple[str, ...]] = {}  # type: ignore[valid-type]
DELIVERY_ENTRIES = {
    SINGLE_PAGE: ("index.html",),
    FULL_WEB: ("backend/app.py", "frontend/index.html", "README.md"),
    EXE_PACKAGE: ("index.html", "application.exe"),
}

# 可预览入口：与"必需文件清单"不同，完整项目应指向前端页面而不是后端源码。
PREVIEW_ENTRIES: dict[str, tuple[str, ...]] = {
    SINGLE_PAGE: ("index.html",),
    FULL_WEB: ("frontend/index.html", "index.html"),
    EXE_PACKAGE: ("index.html",),
}

_IGNORED_PARTS = {
    ".git", ".b06-evidence", ".runtime", "_package", "__pycache__", "node_modules",
    ".dist-next", ".dist-prev",
}
_IGNORED_SUFFIXES = {".pyc", ".pyo", ".db", ".sqlite", ".sqlite3", ".log", ".key", ".pem"}

_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]{20,}"),
    re.compile(
        r"(?i)\b(api[_-]?key|secret|access[_-]?token|password)\b\s*[:=]\s*"
        r"[\"']?([A-Za-z0-9_\-]{16,})"
    ),
)
_PLACEHOLDER = re.compile(
    r"(?i)(your[_-]|example|placeholder|changeme|dummy|xxxx|sample|<[^>]+>|\$\{|os\.environ|process\.env)"
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_delivery_type(raw: Any) -> str:
    """把入口参数归一为已知交付类型；空值默认沿用历史单页交付。"""
    if raw is None or raw == "":
        return SINGLE_PAGE
    value = str(raw).strip().lower()
    if value not in DELIVERY_TYPES:
        allowed = "/".join(DELIVERY_TYPES)
        raise ValueError(f"delivery_type 必须是 {allowed}。")
    return value


def required_entries(delivery_type: Any) -> tuple[str, ...]:
    return DELIVERY_ENTRIES[normalize_delivery_type(delivery_type)]


def find_entry(run_root: Path, delivery_type: Any) -> str | None:
    """返回可预览的入口相对路径；找不到时返回 None。"""
    kind = normalize_delivery_type(delivery_type)
    for entry in PREVIEW_ENTRIES[kind]:
        if (run_root / entry).is_file():
            return entry
    return None


def _hashed(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def frontend_version(frontend_root: Path) -> dict[str, Any]:
    """计算工作台前端的构建版本；对旧 dist 也能工作，不抛异常。"""
    empty = {"version": None, "built_at": None, "entry": None, "file_count": 0}
    root = Path(frontend_root)
    if not root.is_dir():
        return empty
    digest = hashlib.sha256()
    count = 0
    newest = 0.0
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        relative = path.relative_to(root).as_posix()
        if relative.startswith((".dist-next/", ".dist-prev/")):
            continue
        data = path.read_bytes()
        digest.update(relative.encode("utf-8"))
        digest.update(data)
        count += 1
        newest = max(newest, path.stat().st_mtime)
    build_info = root / "build-info.json"
    built_at = None
    published = None
    if build_info.is_file():
        try:
            info = json.loads(build_info.read_text(encoding="utf-8"))
            if isinstance(info, dict):
                built_at = info.get("built_at")
                if re.fullmatch(r"[0-9a-f]{12}", str(info.get("version", ""))):
                    published = info["version"]
        except (OSError, ValueError, TypeError):
            built_at = None
    if built_at is None and newest:
        built_at = datetime.fromtimestamp(newest, timezone.utc).isoformat(timespec="seconds")
    entry = None
    index = root / "index.html"
    if index.is_file():
        match = re.search(r'<script[^>]+src=["\']([^"\']+)', index.read_text(encoding="utf-8", errors="replace"))
        entry = match.group(1) if match else None
    return {
        "version": published or (digest.hexdigest()[:12] if count else None),
        "built_at": built_at,
        "entry": entry,
        "file_count": count,
    }


def scan_secrets(text: str) -> list[str]:
    """返回文本中疑似真实凭据的匹配描述；占位符与环境变量引用不算。"""
    findings: list[str] = []
    for pattern in _SECRET_PATTERNS:
        for match in pattern.finditer(text):
            snippet = match.group(0)
            if _PLACEHOLDER.search(snippet):
                continue
            findings.append(snippet[:80])
    return findings


def build_manifest(
    run_root: Path,
    *,
    run_id: str,
    version: str = "",
    delivery_type: str = SINGLE_PAGE,
) -> dict[str, Any]:
    """生成交付清单并做敏感值深度防御；命中疑似凭据时直接拒绝。"""
    root = Path(run_root).resolve()
    if not root.is_dir():
        raise ValueError(f"交付目录不存在: {run_root}")
    files: list[dict[str, Any]] = []
    leaks: list[str] = []
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        relative = path.relative_to(root)
        parts = set(relative.parts)
        if parts & _IGNORED_PARTS or path.suffix.lower() in _IGNORED_SUFFIXES:
            continue
        data = path.read_bytes()
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = ""
        for finding in scan_secrets(text):
            leaks.append(f"{relative.as_posix()}: {finding}")
        files.append({
            "path": relative.as_posix(),
            "bytes": len(data),
            "sha256": _hashed(data),
        })
    if leaks:
        raise ValueError("交付包疑似包含凭据，已停止打包: " + "; ".join(leaks[:5]))
    return {
        "schema_version": "delivery.manifest.v1",
        "run_id": run_id,
        "delivery_type": normalize_delivery_type(delivery_type),
        "version": version,
        "file_count": len(files),
        "files": files,
    }


def package_project(
    run_root: Path,
    destination: Path,
    *,
    run_id: str,
    version: str = "",
    delivery_type: str = SINGLE_PAGE,
    notes: str | None = None,
) -> dict[str, Any]:
    """把交付目录打成 ZIP，包含清单与交付说明；返回清单。"""
    manifest = build_manifest(
        run_root, run_id=run_id, version=version, delivery_type=delivery_type
    )
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    root = Path(run_root).resolve()
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for item in manifest["files"]:
            archive.write(root / item["path"], arcname=item["path"])
        archive.writestr("MANIFEST.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        has_notes = any(item["path"] == "DELIVERY.md" for item in manifest["files"])
        if notes and not has_notes:
            archive.writestr("DELIVERY.md", notes)
    return manifest


def build_delivery_notes(
    *,
    run_id: str,
    title: str,
    delivery_type: str,
    version: str,
    project_dir: str,
    host: str,
    port: int,
    data_dir: str,
    log_path: str,
    test_command: str,
    interfaces: list[str] | None = None,
    known_issues: list[str] | None = None,
) -> str:
    """确定性生成交付说明，覆盖依赖/配置/启动/刷新/停止/数据/密钥。"""
    kind = normalize_delivery_type(delivery_type)
    api_lines = "\n".join(f"- `{item}`" for item in (interfaces or [])) or "- 无后端接口（纯静态单页）"
    issue_lines = "\n".join(f"- {item}" for item in (known_issues or [])) or "- 无已知阻断问题"
    if kind == SINGLE_PAGE:
        start = f"直接用浏览器打开 `{project_dir}/index.html`；平台内可通过 `/preview/{run_id}/` 预览。"
        refresh = "保存文件后重建并刷新浏览器；index.html 使用 no-store，不会被旧缓存挡住。"
        stop = "关闭浏览器标签页即可，无后台进程。"
    else:
        start = (
            f"```sh\ncd {project_dir}\n{test_command}\n"
            f"py -3 -m backend.app --host {host} --port {port} --db {data_dir}\n```\n\n"
            f"浏览器访问 http://{host}:{port}/ 。"
        )
        refresh = (
            "前端文件修改后刷新浏览器即可（前端资源禁止强缓存）；"
            "后端修改后先停止再启动，权威入口见「受控重启」。"
            "工作台的 `/preview/` 只提供静态快照，真实 API 交互请启动后端后访问上表地址。"
        )
        stop = (
            "优先调用工作台 `POST /api/runtime/stop`（带 owner_token 校验）；"
            "手工启动时用 Ctrl+C，或按 PID 结束进程树，不要直接杀掉其它项目进程。"
        )
    return f"""# 交付说明 · {title}

## 版本与来源
- 运行编号：`{run_id}`
- 交付类型：`{kind}`
- 交付版本：`{version or '未生成'}`
- 生成时间：{_now()}

## 前置依赖
- Python 3.10+（本仓库当前验证环境为 3.13）；SQLite 3.38+。
- 生成项目的依赖清单见 `{project_dir}/backend/requirements.txt`，按其中的约定安装。
- 所有密钥由运行环境在启动时提供，源码包与本文档不含任何真实凭据值。

## 接口与数据规格
{api_lines}

## 配置步骤
1. 解压源码包到可写目录。
2. 检查 `{project_dir}/backend/requirements.txt`，在隔离环境中安装依赖。
3. 数据文件放在 `{data_dir}`；父目录必须存在且可写。

## 启动命令
{start}

## 访问、刷新与受控重启
- 访问地址：http://{host}:{port}/
- 刷新：{refresh}
- 受控重启：`POST /api/runtime/restart` 会先核实进程归属、停止自有进程树，再复用原参数启动并等待健康检查。
- 停止：{stop}

## 数据与持久化
- 数据文件：`{data_dir}`；重启后复用同一文件即可保留业务数据。
- 平台运行日志：`{log_path}`；日志中不记录密钥，交付清单只记录路径、字节数与 SHA-256。

## 测试与证据
```sh
{test_command}
```
测试结果、版本清单与产物摘要与本次运行编号绑定，可在运行详情中查看。

## 已知问题与边界
{issue_lines}
"""


class ProcessRegistry:
    """生成项目后端进程的归属登记与受控停止（原子持久化）。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def _save(self, data: dict[str, dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        temporary.write_text(payload, encoding="utf-8")
        try:
            os.replace(temporary, self.path)
        except OSError:
            time.sleep(0.05)
            os.replace(temporary, self.path)

    def register(
        self,
        run_id: str,
        *,
        pid: int,
        argv: list[str],
        cwd: str,
        host: str,
        port: int,
        log_path: str,
        owner_token: str | None = None,
    ) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Z0-9-]+", run_id):
            raise ValueError("run_id 格式无效。")
        entry = {
            "run_id": run_id,
            "pid": int(pid),
            "argv": list(argv),
            "cwd": str(cwd),
            "host": str(host),
            "port": int(port),
            "log_path": str(log_path),
            "owner_token": owner_token or secrets.token_hex(16),
            "started_at": _now(),
        }
        with self._lock:
            data = self._load()
            data[run_id] = entry
            self._save(data)
        return dict(entry)

    def get(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._load().get(run_id)
            return dict(entry) if entry else None

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._load().values()]

    def unregister(self, run_id: str) -> None:
        with self._lock:
            data = self._load()
            if run_id in data:
                data.pop(run_id)
                self._save(data)

    def verify_owner(self, run_id: str, owner_token: str) -> bool:
        entry = self.get(run_id)
        return bool(entry and secrets.compare_digest(str(entry.get("owner_token", "")), str(owner_token or "")))

    def allocate_port(self, host: str = "127.0.0.1", start: int = 7101, end: int = 7199) -> int:
        used = {int(item.get("port", 0)) for item in self.list()}
        for port in range(start, end + 1):
            if port in used:
                continue
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.settimeout(0.2)
                if probe.connect_ex((host, port)) != 0:
                    return port
        raise RuntimeError(f"{host}:{start}-{end} 无可用端口。")

    def stop_tree(self, run_id: str, owner_token: str) -> dict[str, Any]:
        """只在归属令牌匹配时杀整个进程树，返回 confirmed / rejected / unknown。"""
        entry = self.get(run_id)
        if entry is None:
            return {"status": "unknown", "reason": "not_registered", "run_id": run_id}
        if not self.verify_owner(run_id, owner_token):
            return {"status": "rejected", "reason": "owner_token_mismatch", "run_id": run_id}
        pid = int(entry["pid"])
        try:
            if sys.platform == "win32":
                completed = subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    capture_output=True, text=True, errors="replace",
                    timeout=15, check=False,
                )
                output = (completed.stdout or "") + (completed.stderr or "")
                # 中文 Windows 的 taskkill 输出不是 UTF-8；上面已用 errors="replace" 兜底。
                alive = completed.returncode != 0 and not any(
                    marker in output for marker in ("没有找到进程", "No process", "not found")
                )
            else:
                os.killpg(pid, 15)
                time.sleep(0.2)
                os.kill(pid, 0)
                alive = True
        except (OSError, subprocess.SubprocessError):
            alive = False
        if alive:
            return {"status": "unknown", "reason": "process_still_alive", "run_id": run_id, "pid": pid}
        self.unregister(run_id)
        return {"status": "confirmed", "run_id": run_id, "pid": pid}


def sanitized_environment() -> dict[str, str]:
    """构建子进程环境：白名单 + 显式剔除任何凭据字段。"""
    keep = {
        "PATH", "SystemRoot", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE",
        "COMSPEC", "LANG", "LC_ALL", "PYTHONIOENCODING",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in {name.upper() for name in keep}}
    # Windows Winsock 初始化必须看到 SystemRoot；Git Bash 等环境只提供 WINDIR。
    if "SystemRoot" not in env and "WINDIR" in env:
        env["SystemRoot"] = env["WINDIR"]
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def write_text_atomic(path: Path, content: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    os.replace(temporary, path)


def remove_tree(path: Path) -> None:
    target = Path(path)
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)

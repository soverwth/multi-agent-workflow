"""E-5：把真实 runner 的测试结果接入 B06 签名证据链。

职责：当任务有 required_test_ids 且产物目录下存在测试 suite 配置时，调用 B06 的
受控 runner 跑测试、HMAC 签名 report，产出可交给 `check_evidence` 校验的 envelope。

红线（docs/team/E-observability-and-acceptance.md E-5）：
- mock 执行器不产签名（模拟不冒充真实）；
- 签名 key 来自环境变量 `B06_EVIDENCE_KEY`，不入库、不进日志；
- 未配置 key 时返回 None（调用方记 warning，不阻断）；
- 本模块只产出 evidence，不改任务状态、不改 B06 校验规则。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

# 套件配置默认文件名：产物目录里的 tests/suite.json（相对 run 产物根）。
DEFAULT_SUITE_PATH = "tests/suite.json"


def load_key(env_name: str = "B06_EVIDENCE_KEY") -> bytes | None:
    """从环境变量读取 32 字节 hex 密钥；未配置或格式非法返回 None。"""
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return None
    try:
        key = bytes.fromhex(raw)
    except ValueError:
        return None
    return key if len(key) >= 32 else None


def build_evidence(
    *,
    artifact_root: str | Path,
    context: dict[str, Any],
    suite_path: str = DEFAULT_SUITE_PATH,
    key: bytes | None = None,
    env_name: str = "B06_EVIDENCE_KEY",
) -> dict[str, Any] | None:
    """若产物目录含测试 suite 且密钥可用，跑受控测试并返回签名 envelope；否则 None。"""
    import json

    from multiagent_quality.runner import run_suite  # 延迟导入，避免 mock 路径依赖 B06

    secret = key if key is not None else load_key(env_name)
    if secret is None:
        return None
    root = Path(artifact_root).resolve(strict=True)
    suite_file = root / suite_path
    if not suite_file.is_file():
        return None
    suite = json.loads(suite_file.read_text(encoding="utf-8"))
    return run_suite(suite, context=context, root=root, key=secret)

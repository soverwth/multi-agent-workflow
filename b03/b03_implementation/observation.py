"""E-2：全过程观测与模型调用的原子落盘与只读查询。

职责边界（与 task_state.py 一致）：
- 事件本体仍在 task_run_events / 黑板事件里；本模块只存"观测视角"的记录与派生指标，
  payload.event_seq 只引用事件序号，不复制事件全文（同一事实一条记录）。
- 模型调用是一等主体：每次 llm.complete_json 落一条，含 input/output hash、usage、latency。
- 新文件、新表；不改 task_state.py 本体（那是 C 的地盘），复用其 _connect/_tx 事务风格。

Schema 见 docs/contracts/observation.schema.json；字段名冻结后改动须同步 Schema。
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .errors import InvalidField

SUBJECT_TYPES = ("run", "stage", "task", "agent", "model_call")
OBS_TYPES = ("state_change", "input", "output", "error", "metric")
MODEL_CALL_STATUSES = ("success", "budget_exhausted", "needs_input", "failed")

# 关键任务事件的观测视角：这些事件各写一条 observation(state_change)。
# 选择原则是"运行级/任务级的状态转折"，不含每个任务的 READY/DISPATCHED 噪声。
OBSERVED_EVENT_TYPES = (
    "RUN_CREATED",
    "TASK_DISPATCHED",
    "TASK_ACCEPTED",
    "TASK_REJECTED",
    "TASK_BLOCKED",
    "RUN_COMPLETED",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _uuid() -> str:
    return str(uuid.uuid4())


def _require_timezone(value: str) -> str:
    """occurred_at 必须带时区；无时区的 ISO 字符串直接拒绝。"""
    if not isinstance(value, str) or not value:
        raise InvalidField("occurred_at 必须是非空 ISO 8601 字符串")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise InvalidField(f"occurred_at 格式非法: {value}") from error
    if parsed.utcoffset() is None:
        raise InvalidField("occurred_at 必须带时区（例如 ...Z 或 +00:00）")
    return value


class ObservationStore:
    """观测表与模型调用表：只追加，游标查询，字段严格等于 Schema。"""

    def __init__(self, db_path):
        self.db_path = str(db_path)
        self.initialize()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except Exception:
                conn.rollback()
                raise
            else:
                conn.commit()

    def initialize(self) -> None:
        ddl = """
        CREATE TABLE IF NOT EXISTS observations (
            obs_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            subject_type TEXT NOT NULL,
            subject_id TEXT NOT NULL,
            obs_type TEXT NOT NULL,
            occurred_at TEXT NOT NULL,
            stage TEXT,
            context_json TEXT NOT NULL,
            payload_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_obs_run_seq ON observations(run_id, seq);
        CREATE INDEX IF NOT EXISTS idx_obs_run_subject ON observations(run_id, subject_type);
        CREATE TABLE IF NOT EXISTS model_calls (
            call_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            attempt_id INTEGER,
            node_id TEXT NOT NULL,
            role TEXT NOT NULL,
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            input_hash TEXT NOT NULL,
            output_hash TEXT,
            usage_json TEXT,
            latency_ms INTEGER NOT NULL,
            status TEXT NOT NULL,
            error_code TEXT,
            occurred_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_call_run_seq ON model_calls(run_id, seq);
        CREATE INDEX IF NOT EXISTS idx_call_output_hash ON model_calls(output_hash);
        """
        with self._tx() as conn:
            conn.executescript(ddl)

    # ---------- 写入 ----------

    def record(self, obs: dict[str, Any]) -> dict[str, Any]:
        """写一条观测；obs_id 幂等，seq 按 run 单调递增。"""
        subject_type = obs.get("subject_type")
        obs_type = obs.get("obs_type")
        if subject_type not in SUBJECT_TYPES:
            raise InvalidField(f"未知 subject_type: {subject_type}")
        if obs_type not in OBS_TYPES:
            raise InvalidField(f"未知 obs_type: {obs_type}")
        occurred_at = _require_timezone(obs.get("occurred_at") or _now())
        obs_id = obs.get("obs_id") or _uuid()
        with self._tx() as conn:
            existing = conn.execute("SELECT * FROM observations WHERE obs_id=?", (obs_id,)).fetchone()
            if existing is not None:
                return self._obs_row(existing)
            seq = obs.get("seq")
            if seq is None:
                row = conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) AS m FROM observations WHERE run_id=?",
                    (obs["run_id"],),
                ).fetchone()
                seq = int(row["m"]) + 1
            conn.execute(
                """INSERT INTO observations
                   (obs_id, run_id, seq, subject_type, subject_id, obs_type, occurred_at,
                    stage, context_json, payload_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    obs_id,
                    obs["run_id"],
                    seq,
                    subject_type,
                    str(obs.get("subject_id") or obs["run_id"]),
                    obs_type,
                    occurred_at,
                    obs.get("stage"),
                    json.dumps(obs.get("context") or {}, ensure_ascii=False, sort_keys=True),
                    json.dumps(obs.get("payload") or {}, ensure_ascii=False, sort_keys=True),
                ),
            )
            stored = conn.execute("SELECT * FROM observations WHERE obs_id=?", (obs_id,)).fetchone()
        assert stored is not None
        return self._obs_row(stored)

    def record_model_call(self, call: dict[str, Any]) -> dict[str, Any]:
        """写一条模型调用；call_id 幂等。字段严格等于 Schema 的 modelCall 定义。"""
        status = call.get("status")
        if status not in MODEL_CALL_STATUSES:
            raise InvalidField(f"未知 model_call status: {status}")
        occurred_at = _require_timezone(call.get("occurred_at") or _now())
        call_id = call.get("call_id") or _uuid()
        with self._tx() as conn:
            existing = conn.execute("SELECT * FROM model_calls WHERE call_id=?", (call_id,)).fetchone()
            if existing is not None:
                return self._call_row(existing)
            seq = call.get("seq")
            if seq is None:
                row = conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) AS m FROM model_calls WHERE run_id=?",
                    (call["run_id"],),
                ).fetchone()
                seq = int(row["m"]) + 1
            conn.execute(
                """INSERT INTO model_calls
                   (call_id, run_id, seq, attempt_id, node_id, role, provider, model,
                    input_hash, output_hash, usage_json, latency_ms, status, error_code, occurred_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    call_id,
                    call["run_id"],
                    seq,
                    call.get("attempt_id"),
                    str(call.get("node_id") or ""),
                    str(call.get("role") or ""),
                    str(call.get("provider") or ""),
                    str(call.get("model") or ""),
                    call["input_hash"],
                    call.get("output_hash"),
                    json.dumps(call["usage"], ensure_ascii=False, sort_keys=True) if call.get("usage") is not None else None,
                    int(call.get("latency_ms") or 0),
                    status,
                    call.get("error_code"),
                    occurred_at,
                ),
            )
            stored = conn.execute("SELECT * FROM model_calls WHERE call_id=?", (call_id,)).fetchone()
        assert stored is not None
        return self._call_row(stored)

    # ---------- 查询 ----------

    @staticmethod
    def _obs_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "obs_id": row["obs_id"],
            "run_id": row["run_id"],
            "seq": row["seq"],
            "subject_type": row["subject_type"],
            "subject_id": row["subject_id"],
            "obs_type": row["obs_type"],
            "occurred_at": row["occurred_at"],
            "stage": row["stage"],
            "context": json.loads(row["context_json"]),
            "payload": json.loads(row["payload_json"]),
        }

    @staticmethod
    def _call_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "call_id": row["call_id"],
            "run_id": row["run_id"],
            "seq": row["seq"],
            "attempt_id": row["attempt_id"],
            "node_id": row["node_id"],
            "role": row["role"],
            "provider": row["provider"],
            "model": row["model"],
            "input_hash": row["input_hash"],
            "output_hash": row["output_hash"],
            "usage": json.loads(row["usage_json"]) if row["usage_json"] else None,
            "latency_ms": row["latency_ms"],
            "status": row["status"],
            "error_code": row["error_code"],
            "occurred_at": row["occurred_at"],
        }

    def list_observations(
        self,
        run_id: str,
        *,
        subject_type: str | None = None,
        after: int = 0,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        if subject_type is not None and subject_type not in SUBJECT_TYPES:
            raise InvalidField(f"未知 subject_type: {subject_type}")
        with self._connect() as conn:
            if subject_type is None:
                rows = conn.execute(
                    "SELECT * FROM observations WHERE run_id=? AND seq>? ORDER BY seq LIMIT ?",
                    (run_id, after, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM observations WHERE run_id=? AND subject_type=? AND seq>? ORDER BY seq LIMIT ?",
                    (run_id, subject_type, after, limit),
                ).fetchall()
            return [self._obs_row(row) for row in rows]

    def list_model_calls(
        self,
        run_id: str,
        *,
        after: int = 0,
        limit: int = 200,
        output_hash: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if output_hash is None:
                rows = conn.execute(
                    "SELECT * FROM model_calls WHERE run_id=? AND seq>? ORDER BY seq LIMIT ?",
                    (run_id, after, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM model_calls WHERE run_id=? AND output_hash=? AND seq>? ORDER BY seq LIMIT ?",
                    (run_id, output_hash, after, limit),
                ).fetchall()
            return [self._call_row(row) for row in rows]

"""阶段一边界消息存储：用户插话与圆桌指令。

约束来源：团队分工 A-3 / A-5。
- 与黑板过程数据、校园业务数据分开落在独立 SQLite 文件。
- 消息只追加；消费通过 consumed_at / applied_to 标记，不更新正文。
- 本模块只存消息，不改变阶段状态，也不把消息当成共识证据。
"""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from .config import CONVERSATION_DB

VALID_KINDS = ("user", "roundtable", "agent_reply")
VALID_ACTIONS = ("call_on", "follow_up", "demand_evidence", "debate")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class ConversationStore:
    """只追加的阶段边界消息表。"""

    def __init__(self, db_path=CONVERSATION_DB):
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def initialize(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversation_messages (
                    message_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    stage TEXT,
                    role TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    action TEXT,
                    target_role TEXT,
                    opponent_role TEXT,
                    ref_id TEXT,
                    group_id TEXT,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    consumed_at TEXT,
                    applied_to TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_conversation_run_pending
                    ON conversation_messages(run_id, consumed_at);
                """
            )
            conn.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(conversation_messages)")}
            for column in ("opponent_role", "ref_id", "group_id", "stage"):
                if column not in columns:
                    conn.execute(f"ALTER TABLE conversation_messages ADD COLUMN {column} TEXT")
            conn.commit()

    def append(
        self,
        *,
        run_id: str,
        content: str,
        stage: str | None = None,
        role: str = "user",
        kind: str = "user",
        action: str | None = None,
        target_role: str | None = None,
        opponent_role: str | None = None,
        ref_id: str | None = None,
        message_id: str | None = None,
        group_id: str | None = None,
        peer_ref_id: str | None = None,
    ) -> dict:
        if not isinstance(content, str) or not content.strip():
            raise ValueError("content must be a non-empty string")
        if kind not in VALID_KINDS:
            raise ValueError(f"kind must be one of {VALID_KINDS}")
        if kind == "roundtable" and action not in VALID_ACTIONS:
            raise ValueError(f"roundtable action must be one of {VALID_ACTIONS}")
        message = {
            "message_id": message_id or "MSG-" + uuid.uuid4().hex[:12].upper(),
            "run_id": run_id,
            "stage": stage,
            "role": role,
            "kind": kind,
            "action": action,
            "target_role": target_role,
            "opponent_role": opponent_role,
            "ref_id": ref_id,
            "group_id": group_id,
            "content": content.strip(),
            "created_at": _now(),
            "consumed_at": None,
            "applied_to": None,
        }
        records = [message]
        if peer_ref_id is not None:
            message["group_id"] = message["message_id"]
            records.append({
                **message,
                "message_id": "MSG-" + uuid.uuid4().hex[:12].upper(),
                "target_role": opponent_role,
                "opponent_role": target_role,
                "ref_id": peer_ref_id,
            })
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO conversation_messages
                    (message_id, run_id, stage, role, kind, action, target_role, opponent_role, ref_id, group_id,
                     content, created_at, consumed_at, applied_to)
                VALUES (:message_id, :run_id, :stage, :role, :kind, :action, :target_role, :opponent_role, :ref_id, :group_id,
                        :content, :created_at, :consumed_at, :applied_to)
                """,
                records,
            )
            conn.commit()
        return message

    def pending(self, run_id: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM conversation_messages
                WHERE run_id=? AND consumed_at IS NULL AND kind!='agent_reply'
                ORDER BY created_at, rowid
                """,
                (run_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def pending_count(self, run_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM conversation_messages WHERE run_id=? AND consumed_at IS NULL AND kind!='agent_reply'",
                (run_id,),
            ).fetchone()
        return int(row[0])

    def mark_consumed(self, message_id: str, applied_to: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM conversation_messages WHERE message_id=?", (message_id,)
            ).fetchone()
            if row is None:
                return None
            consumed_at = _now()
            conn.execute(
                "UPDATE conversation_messages SET consumed_at=?, applied_to=? WHERE message_id=?",
                (consumed_at, applied_to, message_id),
            )
            conn.commit()
            updated = dict(row)
        updated["consumed_at"] = consumed_at
        updated["applied_to"] = applied_to
        return updated

    def for_task(self, run_id: str, task_id: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM conversation_messages WHERE run_id=? AND ref_id=? AND kind!='agent_reply' "
                "ORDER BY created_at, rowid", (run_id, task_id)
            ).fetchall()
        return [dict(row) for row in rows]

    def replies_in_group(self, run_id: str, group_id: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM conversation_messages WHERE run_id=? AND group_id=? AND kind='agent_reply' "
                "ORDER BY created_at, rowid", (run_id, group_id)
            ).fetchall()
        return [dict(row) for row in rows]

    def list(self, run_id: str, limit: int = 100) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM conversation_messages
                WHERE run_id=?
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (run_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

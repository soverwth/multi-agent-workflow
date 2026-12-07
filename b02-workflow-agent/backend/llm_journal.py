"""Durable model send intents and completed responses, without stored credentials."""
from copy import deepcopy
from functools import wraps
from contextlib import contextmanager
import json
import sqlite3
from pathlib import Path
from workflow_runtime.canonical import canonical_hash
from .errors import ModelAPIError, ModelOutputError, ModelOutputTruncated


class ModelRequestJournal:
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS model_requests (
                request_id TEXT PRIMARY KEY, run_id TEXT, objection_id TEXT, version INTEGER,
                state TEXT, result TEXT, error TEXT)""")
            db.execute("UPDATE model_requests SET state='uncertain' WHERE state='in_flight'")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def begin(self, key, context):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state,result,error FROM model_requests WHERE request_id=?", (key,)).fetchone()
            if row and row[0] == "succeeded":
                return json.loads(row[1])
            if row and row[0] in ("in_flight", "uncertain"):
                raise ModelAPIError("MODEL_OUTCOME_UNCONFIRMED",
                    f"请求 {key} 已派发，结果尚未确认；已阻止自动重复消耗。可明确确认后重试。",
                    phase="recovery", delivery="unknown")
            if row and row[0] == "invalid":
                raise ModelOutputError(row[2])
            if row and row[0] == "partial":
                saved = json.loads(row[1])
                if context.get("_raw_json_chunk"):
                    return {"content": saved["content"], "finish_reason": "length"}
                raise ModelOutputTruncated(saved["content"], saved["finish_reason"])
            db.execute("INSERT OR REPLACE INTO model_requests VALUES(?,?,?,?,?,?,?)",
                       (key, context.get("run_id"), context.get("objection_id"), context.get("guidance_version"),
                        "in_flight", None, None))
        return None

    def finish(self, key, *, result=None, error=None):
        if error is None:
            state = "succeeded"
        elif isinstance(error, ModelOutputTruncated):
            state = "partial"
            result = {"content": error.content, "finish_reason": error.finish_reason}
        elif getattr(error, "delivery", None) == "unknown":
            state = "uncertain"
            if getattr(error, "partial_content", None):
                result = {"content": error.partial_content, "finish_reason": "stream_interrupted"}
        else:
            state = "failed" if getattr(error, "safe_retry", False) else "invalid"
        with self.connect() as db:
            db.execute("UPDATE model_requests SET state=?,result=?,error=? WHERE request_id=?",
                       (state, json.dumps(result, ensure_ascii=False) if result is not None else None,
                        str(error) if error is not None else None, key))

    def confirm_retry(self, run_id, objection_id, version):
        with self.connect() as db:
            db.execute("UPDATE model_requests SET state=CASE WHEN result IS NULL THEN 'failed' ELSE 'partial' END "
                       "WHERE run_id=? AND objection_id=? AND version=? AND state='uncertain'",
                       (run_id, objection_id, version))


def journaled_request(method):
    @wraps(method)
    def call(self, *, system, user, context=None, **kwargs):
        journal = getattr(self, "request_journal", None)
        context = context or {}
        if journal is None or not context.get("run_id"):
            return method(self, system=system, user=user, context=context, **kwargs)
        key = canonical_hash({
            "system": system, "user": user, "context": context, "method": method.__name__,
            "base_url": self.config.base_url, "model": self.config.model,
            "enabled": self.config.enabled,
            "credential_fingerprint": canonical_hash(self.config.api_key),
        })
        result = journal.begin(key, context)
        if result is not None:
            if kwargs.get("on_event"):
                kwargs["on_event"]({"event": "cached_success", "request_id": key, "elapsed_ms": 0,
                                    "chunks": 0, "usage": None})
            return deepcopy(result)
        try:
            result = method(self, system=system, user=user, context=context, **kwargs)
        except BaseException as error:
            if isinstance(error, (KeyboardInterrupt, SystemExit)):
                error = ModelAPIError("MODEL_INTERRUPTED", "模型请求执行被中断", delivery="unknown")
            journal.finish(key, error=error)
            raise
        journal.finish(key, result=result)
        return result
    return call

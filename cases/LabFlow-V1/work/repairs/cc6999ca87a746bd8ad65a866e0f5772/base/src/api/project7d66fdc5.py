"""Authenticated handler for POST /api/project-7d66fdc5/op-req-v1-007."""
import sqlite3
from datetime import datetime, timezone
from uuid import uuid4

PATH = "/api/project-7d66fdc5/op-req-v1-007"
REQUIRED = ("lab_id", "start_at", "end_at", "purpose")
RESPONSE_FIELDS = ("id", "lab_id", "start_at", "end_at", "purpose", "status", "created_at")


class ContractError(Exception):
    def __init__(self, status, body):
        super().__init__(body["code"])
        self.status, self.body = status, body


class OperationService:
    def __init__(self, db):
        self.db = db
        self.db.execute("CREATE TABLE IF NOT EXISTS operations (id TEXT PRIMARY KEY, lab_id TEXT NOT NULL, start_at TEXT NOT NULL, end_at TEXT NOT NULL, purpose TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL)")

    def post(self, actor, data):
        if not actor:
            raise ContractError(401, {"code": "authentication_required"})
        data = data if isinstance(data, dict) else {}
        errors = {k: "required" for k in REQUIRED if not isinstance(data.get(k), str) or not data[k].strip()}
        if errors:
            raise ContractError(422, {"code": "validation_failed", "errors": errors})
        row = {"id": str(uuid4()), "status": "pending", "created_at": datetime.now(timezone.utc).isoformat()}
        row.update({k: data[k].strip() for k in REQUIRED})
        try:
            self.db.execute("INSERT INTO operations VALUES (:id,:lab_id,:start_at,:end_at,:purpose,:status,:created_at)", row)
            self.db.commit()
        except sqlite3.Error:
            self.db.rollback()
            raise
        return 201, {k: row[k] for k in RESPONSE_FIELDS}


def handle(service, method, path, actor, data):
    if method != "POST" or path != PATH:
        raise ContractError(404, {"code": "not_found"})
    return service.post(actor, data)

"""契约操作 POST /api/project-8069dc05/op-req-v1-003（认证=True）。

store 与 ds-req-v1-003 共用：{'labs': {...}, 'reservations': [...]}。
成功仅追加一条 pending 预约；任何失败分支均在写入前返回。
"""
import re
from datetime import date
from uuid import uuid4

PATH = "/api/project-8069dc05/op-req-v1-003"
REQUIRED = ("lab_id", "date", "start", "end")
RESPONSE_FIELDS = ("id", "lab_id", "date", "start", "end", "status")


def _minutes(value):
    if not re.fullmatch(r"\d{2}:\d{2}", value):
        raise ValueError(value)
    hour, minute = map(int, value.split(":"))
    if hour > 23 or minute > 59:
        raise ValueError(value)
    return hour * 60 + minute


def create_reservation(store, payload, authenticated=False):
    """返回 (HTTP 状态, JSON body)；body['fields'] 给出字段级错误。"""
    if not authenticated:
        return 401, {"error": "authentication_required"}
    payload = payload if isinstance(payload, dict) else {}
    errors = {}
    for field in REQUIRED:
        value = payload.get(field)
        if not isinstance(value, str) or not value.strip():
            errors[field] = "required"
    if errors:
        return 422, {"error": "validation_failed", "fields": errors}
    try:
        date.fromisoformat(payload["date"])
    except ValueError:
        errors["date"] = "invalid_date"
    for field in ("start", "end"):
        try:
            _minutes(payload[field])
        except ValueError:
            errors[field] = "invalid_time"
    if payload["lab_id"] not in store.get("labs", {}):
        errors["lab_id"] = "unknown_lab"
    if not errors and _minutes(payload["start"]) >= _minutes(payload["end"]):
        errors["end"] = "must_be_after_start"
    if errors:
        return 422, {"error": "validation_failed", "fields": errors}
    reservation = {field: payload[field] for field in REQUIRED}
    reservation.update(id=uuid4().hex, status="pending")
    store.setdefault("reservations", []).append(reservation)
    body = {field: reservation[field] for field in RESPONSE_FIELDS}
    return 201, body


def handle(method, path, store, payload, authenticated=False):
    """可复用 HTTP 入口；错误响应不暴露未在契约中的成功字段。"""
    if path != PATH:
        return 404, {"error": "not_found"}
    if method != "POST":
        return 405, {"error": "method_not_allowed"}
    return create_reservation(store, payload, authenticated)

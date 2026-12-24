"""Authenticated cancellation contract for op-req-v1-005."""
from datetime import datetime

METHOD = "DELETE"
PATH = "/api/project-e7744e1e/op-req-v1-005"


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def handle(db, method, path, actor, body):
    """Return (HTTP status, JSON-compatible body); actor comes from auth."""
    if path != PATH:
        return 404, {"error": "not_found"}
    if method != METHOD:
        return 405, {"error": "method_not_allowed"}
    if not actor or actor.get("id") is None:
        return 401, {"error": "authentication_required"}
    body = body if isinstance(body, dict) else {}
    errors = {}
    for field in ("reservation_id", "now"):
        value = body.get(field)
        if value is None or (isinstance(value, str) and not value.strip()):
            errors[field] = "required"
    if errors:
        return 422, {"error": "validation_failed", "fields": errors}
    try:
        datetime.fromisoformat(body["now"].replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return 422, {"error": "validation_failed", "fields": {"now": "invalid_datetime"}}
    try:
        result = _cancel(db, actor["id"], body["reservation_id"], body["now"])
    except ApiError as exc:
        return exc.status, {"error": exc.message}
    return 200, {"id": result["id"], "status": result["status"]}


def _cancel(db, student_id, reservation_id, now):
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT student_id,status FROM reservations WHERE id=?",
            (reservation_id,)
        ).fetchone()
        if row is None:
            raise ApiError(404, "not_found")
        if row[0] != student_id:
            raise ApiError(403, "not_owner")
        if row[1] not in ("pending", "approved"):
            raise ApiError(409, "not_cancellable")
        changed = db.execute(
            "UPDATE reservations SET status='cancelled' "
            "WHERE id=? AND status=? AND status IN ('pending','approved') "
            "AND julianday(start_at)>julianday(?)",
            (reservation_id, row[1], now)
        )
        if changed.rowcount != 1:
            raise ApiError(409, "not_cancellable")
        if row[1] == "approved":
            db.execute("DELETE FROM occupancies WHERE reservation_id=?", (reservation_id,))
        db.execute(
            "INSERT INTO reservation_history(reservation_id,status) VALUES(?,'cancelled')",
            (reservation_id,)
        )
        db.commit()
        return {"id": reservation_id, "status": "cancelled"}
    except Exception:
        db.rollback()
        raise

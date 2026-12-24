"""Authenticated HTTP contract adapter for the lab booking request operation."""

METHOD = "POST"
PATH = "/api/project-b3846266/op-req-v1-002"
REQUIRED_FIELDS = ("lab", "start", "end", "seats")
RESPONSE_FIELDS = ("id", "lab", "start", "end", "seats", "status")


def handle(service, actor, payload, now, method=METHOD, path=PATH):
    """Return (status, body); service.request persists and returns a booking."""
    if path != PATH:
        return 404, {"error": "not_found"}
    if method != METHOD:
        return 405, {"error": "method_not_allowed"}
    if not actor:
        return 401, {"error": "authentication_required"}
    if not isinstance(payload, dict):
        return 422, {"error": "validation_failed", "fields": {"body": "object_required"}}

    missing = {
        field: "required"
        for field in REQUIRED_FIELDS
        if field not in payload
        or payload[field] is None
        or (isinstance(payload[field], str) and not payload[field].strip())
    }
    if missing:
        return 422, {"error": "validation_failed", "fields": missing}

    try:
        booking = service.request(
            payload["lab"], payload["start"], payload["end"],
            payload["seats"], now,
        )
    except Exception as exc:
        status = getattr(exc, "code", None)
        if not isinstance(status, int):
            raise
        return status, {"error": str(exc)}

    return 201, {field: booking[field] for field in RESPONSE_FIELDS}

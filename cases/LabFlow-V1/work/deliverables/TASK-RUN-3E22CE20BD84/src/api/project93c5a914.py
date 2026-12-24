"""预约审批 HTTP 契约；actor 由认证适配层提供，service 为 ApprovalService。"""

PATH = "/api/project-93c5a914/op-req-v1-006"
METHOD = "POST"
AUTHENTICATED = True
RESPONSE_FIELDS = ("reservation", "history")


def _invalid(fields):
    return 422, {"error": {"code": "validation_failed", "fields": fields}}


def post_op_req_v1_006(service, actor, payload):
    """校验审批请求，执行领域决定，并返回 (HTTP 状态, 响应体)。"""
    if not actor:
        return 401, {"error": {"code": "authentication_required", "fields": {}}}
    if not isinstance(payload, dict):
        return _invalid({"body": "must be an object"})

    fields = {}
    reservation_id = payload.get("reservation_id")
    if reservation_id is None or (isinstance(reservation_id, str) and not reservation_id.strip()):
        fields["reservation_id"] = "required"
    if "approve" not in payload:
        fields["approve"] = "required"
    elif type(payload["approve"]) is not bool:
        fields["approve"] = "must be a boolean"

    reason = payload.get("reason")
    if payload.get("approve") is False:
        if not isinstance(reason, str) or not reason.strip() or not any(c.isalnum() for c in reason):
            fields["reason"] = "required when approve is false"
    if fields:
        return _invalid(fields)

    result = service.decide(actor, reservation_id, payload["approve"], reason)
    if not isinstance(result, dict) or set(result) != set(RESPONSE_FIELDS):
        raise ValueError("contract response mismatch")
    return 201, result

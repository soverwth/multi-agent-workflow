"""POST /api/project-a87a2bee/op-req-v1-004 的 HTTP 契约适配器。
service 为既有 BookingService 实例，actor 为会话用户；返回值是
(HTTP 状态码, JSON 可序列化字典)，网络层负责序列化，本模块不写响应套接字。
"""

PATH = "/api/project-a87a2bee/op-req-v1-004"
METHOD = "POST"
REQUIRED_FIELDS = ("lab_id", "date", "start", "end")
RESPONSE_FIELDS = (
    "id", "student_id", "lab_id", "date", "start", "end",
    "people", "reason", "status"
)


def _missing(payload):
    return {
        name: "is required"
        for name in REQUIRED_FIELDS
        if name not in payload
        or payload[name] is None
        or (isinstance(payload[name], str) and not payload[name].strip())
    }


def handle(service, method, path, actor, payload):
    if path != PATH:
        return 404, {"error": "not found"}
    if method != METHOD:
        return 405, {"error": "method not allowed"}
    if not actor:
        return 401, {"error": "authentication required"}
    if not isinstance(payload, dict):
        return 422, {"errors": {"body": "must be an object"}}
    errors = _missing(payload)
    if errors:
        return 422, {"errors": errors}
    data = dict(payload)
    # 学生身份来自认证会话，禁止请求体冒用他人 student_id。
    data["student_id"] = actor.get("id")
    try:
        created = service.create(actor, data)
    except Exception as exc:
        status = getattr(exc, "status", None)
        if status is None:
            raise
        return status, {"error": str(exc)}
    return 201, {name: created.get(name) for name in RESPONSE_FIELDS}

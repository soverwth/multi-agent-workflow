"""OP-REQ-V1-001：认证用户创建本地账户，响应仅暴露契约字段。"""
import hashlib
import re
import secrets
import uuid
from datetime import datetime, timezone

PATH = "/api/project-755990bb/op-req-v1-001"
ROLES = ("student", "teacher", "lab_admin", "sys_admin")
FIELDS = ("id", "username", "role", "enabled", "createdAt", "updatedAt")
REQUIRED = ("username", "password", "role", "enabled")


def handle(method, path, body, users, authenticated=False):
    """处理 HTTP 契约并写入调用方提供的 users 列表，返回 (状态码, JSON对象)。"""
    if method != "POST" or path != PATH:
        return 404, {"error": "not_found"}
    if not authenticated:
        return 401, {"error": "authentication_required"}
    if not isinstance(body, dict):
        body = {}
    errors = {}
    for field in REQUIRED:
        value = body.get(field)
        if value is None or (isinstance(value, str) and not value.strip()):
            errors[field] = "required"
    if errors:
        return 400, {"errors": errors}

    username = body["username"].strip()
    password = body["password"]
    if not re.fullmatch(r"[A-Za-z0-9_]{3,24}", username):
        errors["username"] = "invalid_format"
    if not isinstance(password, str) or not 6 <= len(password) <= 72:
        errors["password"] = "invalid_length"
    if body["role"] not in ROLES:
        errors["role"] = "invalid_role"
    if type(body["enabled"]) is not bool:
        errors["enabled"] = "invalid_boolean"
    if errors:
        return 400, {"errors": errors}
    if any(u["username"].lower() == username.lower() for u in users):
        return 409, {"errors": {"username": "already_exists"}}

    salt = secrets.token_hex(16)
    password_hash = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), bytes.fromhex(salt), 120000
    ).hex()
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    record = {
        "id": str(uuid.uuid4()), "username": username,
        "role": body["role"], "enabled": body["enabled"],
        "createdAt": now, "updatedAt": now,
        "salt": salt, "passwordHash": password_hash,
    }
    users.append(record)
    return 201, {field: record[field] for field in FIELDS}

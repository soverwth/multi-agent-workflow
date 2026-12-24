#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# LabFlow V1 后端：Python 标准库 + SQLite 持久化，单文件，前后端同源。
# 启动：python backend/app.py --host 127.0.0.1 --port 8090 --db labflow.db
# 静态资源：同源托管相邻 frontend/ 目录，GET / 返回 frontend/index.html（no-cache）。
# 演示口令：环境变量 LABFLOW_DEMO_CODE；未配置则随机生成并打印到控制台。
# 内置账户（共用演示口令）：admin/teacher/lab/student1/student2，角色 admin/teacher/lab/student。
# 内置实验室：id=1 综合实验室 08:00-20:00 容量 10 启用。
# 会话：POST /api/login 返回 {"session": token, "user": {...}}；之后请求带 X-Lab-Session 头
#      （兼容 Authorization: Bearer <token>）。停用或改角色立即删除该用户全部会话。
# 错误统一 {"error": "..."}：401 未认证，403 越权，404 不存在，409 业务冲突，422 非法输入；
# 成功均 200，JSON 对象/数组直返，不包裹 data。
# 路由、字段与响应：
#   GET  /api/health -> {"status":"ok"}
#   POST /api/login {username,password} -> {session, user:{id,username,name,role,enabled}}
#   GET  /api/me -> user；POST /api/logout -> {"status":"ok"}
#   GET  /api/users（admin）-> [user]
#   POST /api/users（admin）新建 {username,name,role,enabled?} 或修改 {id,role?,enabled?} -> user
#        重复用户名 409，非法角色/参数 422；历史预约与审批记录不因停用/改角色而改写。
#   GET  /api/labs -> [lab:{id,name,opens,closes,capacity,enabled}]
#   POST /api/labs（lab）新建 {name,opens,closes,capacity,enabled?} 或修改 {id,...} -> lab
#        opens<closes（HH:MM），capacity 正整数；影响未来已批准预约的停用/缩时/缩容整体 409，无部分写入。
#   GET  /api/calendar?lab_id=&date=YYYY-MM-DD[&start=&end=]
#        -> {open_time,close_time,busy:[{start,end}],free:[{start,end}]}
#        仅已批准预约占用，左闭右开、首尾相邻不冲突；非法日期/参数成对缺失/非开放时间 422。
#   GET  /api/bookings -> [booking]（student 仅本人，teacher/lab/admin 全部）
#   POST /api/bookings（student）{lab_id,date,start,end,people?=1,reason?} -> booking
#        people 正整数且不超容量；学生身份取自会话；本人同室 pending/approved 重叠 409；
#        不同学生的重叠待审批可并存；BEGIN IMMEDIATE 写事务内查重并插入。
#   POST /api/bookings/{id}/approve（teacher）{reason?} -> booking
#        写事务内复查 pending、实验室启用、当前开放时间、人数容量与已批准时段独占冲突。
#   POST /api/bookings/{id}/reject （teacher）{reason 必填，空 422} -> booking
#   POST /api/bookings/{id}/cancel （student 本人，开始时刻或之后 409）-> booking
#   booking:{id,student_id,student_name,lab_id,lab_name,date,start,end,people,reason,
#            status(pending/approved/rejected/cancelled),created_at,
#            history:[{action(created/approved/rejected/cancelled),actor,reason,at}]}
#        每次状态转换只追加一条 history；取消与审批在事务内串行复查最新状态。
# 持久化：users/labs/bookings/history/sessions 五表全部存于 SQLite，服务重启后一致。

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROLES = ("admin", "teacher", "lab", "student")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{2,32}$")
BOOKING_ACTION = {"approve": "approved", "reject": "rejected", "cancel": "cancelled"}
MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}
DB_LOCK = threading.RLock()
DEMO_PASSWORD = ""

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 username TEXT NOT NULL UNIQUE,
 name TEXT NOT NULL DEFAULT '',
 role TEXT NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 1,
 salt TEXT NOT NULL,
 pwdhash TEXT NOT NULL,
 created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS labs(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 name TEXT NOT NULL,
 opens TEXT NOT NULL,
 closes TEXT NOT NULL,
 capacity INTEGER NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS bookings(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 student_id INTEGER NOT NULL,
 lab_id INTEGER NOT NULL,
 date TEXT NOT NULL,
 start TEXT NOT NULL,
 end TEXT NOT NULL,
 people INTEGER NOT NULL DEFAULT 1,
 reason TEXT NOT NULL DEFAULT '',
 status TEXT NOT NULL DEFAULT 'pending',
 created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS history(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 booking_id INTEGER NOT NULL,
 action TEXT NOT NULL,
 actor_id INTEGER,
 reason TEXT NOT NULL DEFAULT '',
 at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
 token TEXT PRIMARY KEY,
 user_id INTEGER NOT NULL,
 created_at TEXT NOT NULL);
"""


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def valid_date(value):
    if not isinstance(value, str) or not DATE_RE.match(value):
        return False
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return False
    return True


def valid_time(value):
    return isinstance(value, str) and bool(TIME_RE.match(value))


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), 60000
    ).hex()
    return salt, digest


def check_password(password, salt, digest):
    _, candidate = hash_password(password, salt)
    return hmac.compare_digest(candidate, digest)


def row_user(row):
    return {
        "id": row["id"],
        "username": row["username"],
        "name": row["name"],
        "role": row["role"],
        "enabled": bool(row["enabled"]),
    }


def row_lab(row):
    return {
        "id": row["id"],
        "name": row["name"],
        "opens": row["opens"],
        "closes": row["closes"],
        "capacity": row["capacity"],
        "enabled": bool(row["enabled"]),
    }


def row_booking(db, row):
    student = db.execute("SELECT name FROM users WHERE id=?", (row["student_id"],)).fetchone()
    lab = db.execute("SELECT name FROM labs WHERE id=?", (row["lab_id"],)).fetchone()
    history = db.execute(
        "SELECT h.action, h.reason, h.at, COALESCE(u.name, '') AS actor "
        "FROM history h LEFT JOIN users u ON u.id = h.actor_id "
        "WHERE h.booking_id=? ORDER BY h.id",
        (row["id"],),
    ).fetchall()
    return {
        "id": row["id"],
        "student_id": row["student_id"],
        "student_name": student["name"] if student else "",
        "lab_id": row["lab_id"],
        "lab_name": lab["name"] if lab else "",
        "date": row["date"],
        "start": row["start"],
        "end": row["end"],
        "people": row["people"],
        "reason": row["reason"],
        "status": row["status"],
        "created_at": row["created_at"],
        "history": [
            {"action": h["action"], "actor": h["actor"], "reason": h["reason"], "at": h["at"]}
            for h in history
        ],
    }


def fetch_booking(db, booking_id):
    row = db.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
    return row_booking(db, row) if row else None


def require(user, *roles):
    if user is None:
        raise ApiError(401, "authentication required")
    if roles and user["role"] not in roles:
        raise ApiError(403, "forbidden")


def bearer_token(headers):
    token = headers.get("X-Lab-Session")
    if not token:
        auth = headers.get("Authorization") or ""
        if auth.startswith("Bearer "):
            token = auth[7:].strip()
    return token or None


def current_user(db, headers):
    token = bearer_token(headers)
    if not token:
        return None
    with DB_LOCK:
        return db.execute(
            "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token=? AND u.enabled=1",
            (token,),
        ).fetchone()


def seed(db, password):
    with DB_LOCK:
        if db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            for username, name, role in (
                ("admin", "系统管理员", "admin"),
                ("teacher", "教师", "teacher"),
                ("lab", "实验室管理员", "lab"),
                ("student1", "学生一", "student"),
                ("student2", "学生二", "student"),
            ):
                salt, digest = hash_password(password)
                db.execute(
                    "INSERT INTO users(username,name,role,enabled,salt,pwdhash,created_at) "
                    "VALUES(?,?,?,1,?,?,?)",
                    (username, name, role, salt, digest, now_str()),
                )
        if db.execute("SELECT COUNT(*) FROM labs").fetchone()[0] == 0:
            db.execute(
                "INSERT INTO labs(name,opens,closes,capacity,enabled) "
                "VALUES('综合实验室','08:00','20:00',10,1)"
            )


def api_login(db, body):
    if not isinstance(body, dict):
        raise ApiError(422, "object required")
    username = body.get("username")
    password = body.get("password")
    if not isinstance(username, str) or not isinstance(password, str):
        raise ApiError(422, "username and password required")
    with DB_LOCK:
        row = db.execute("SELECT * FROM users WHERE username=?", (username.strip(),)).fetchone()
        if row is None or not check_password(password, row["salt"], row["pwdhash"]):
            raise ApiError(401, "invalid credentials")
        if not row["enabled"]:
            raise ApiError(401, "account disabled")
        token = secrets.token_hex(24)
        db.execute(
            "INSERT INTO sessions(token,user_id,created_at) VALUES(?,?,?)",
            (token, row["id"], now_str()),
        )
        return {"session": token, "user": row_user(row)}


def api_users_write(db, user, body):
    require(user, "admin")
    if not isinstance(body, dict):
        raise ApiError(422, "object required")
    with DB_LOCK:
        db.execute("BEGIN IMMEDIATE")
        try:
            if body.get("id") is not None:
                uid = body["id"]
                if type(uid) is not int:
                    raise ApiError(422, "invalid id")
                row = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
                if row is None:
                    raise ApiError(404, "user not found")
                role = body.get("role", row["role"])
                enabled = body.get("enabled", bool(row["enabled"]))
                if role not in ROLES:
                    raise ApiError(422, "invalid role")
                if type(enabled) is not bool:
                    raise ApiError(422, "invalid enabled")
                db.execute(
                    "UPDATE users SET role=?, enabled=? WHERE id=?",
                    (role, 1 if enabled else 0, uid),
                )
                # 停用或改角色立即撤销旧会话；历史预约与审批记录不改写。
                db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
                db.commit()
                row = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
                return row_user(row)
            username = body.get("username")
            name = body.get("name", "")
            role = body.get("role")
            enabled = body.get("enabled", True)
            if not isinstance(username, str) or not USERNAME_RE.match(username.strip()):
                raise ApiError(422, "invalid username")
            if not isinstance(name, str):
                raise ApiError(422, "invalid name")
            if role not in ROLES:
                raise ApiError(422, "invalid role")
            if type(enabled) is not bool:
                raise ApiError(422, "invalid enabled")
            if db.execute(
                "SELECT 1 FROM users WHERE lower(username)=lower(?)", (username.strip(),)
            ).fetchone():
                raise ApiError(409, "username exists")
            salt, digest = hash_password(DEMO_PASSWORD)
            cur = db.execute(
                "INSERT INTO users(username,name,role,enabled,salt,pwdhash,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (username.strip(), name.strip(), role, 1 if enabled else 0, salt, digest, now_str()),
            )
            db.commit()
            row = db.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
            return row_user(row)
        except Exception:
            db.rollback()
            raise


def api_labs_write(db, user, body):
    require(user, "lab")
    if not isinstance(body, dict):
        raise ApiError(422, "object required")
    with DB_LOCK:
        db.execute("BEGIN IMMEDIATE")
        try:
            lid = body.get("id")
            existing = None
            if lid is not None:
                if type(lid) is not int:
                    raise ApiError(422, "invalid id")
                existing = db.execute("SELECT * FROM labs WHERE id=?", (lid,)).fetchone()
                if existing is None:
                    raise ApiError(404, "lab not found")
            name = body.get("name", existing["name"] if existing else None)
            opens = body.get("opens", existing["opens"] if existing else None)
            closes = body.get("closes", existing["closes"] if existing else None)
            capacity = body.get("capacity", existing["capacity"] if existing else None)
            enabled = body.get("enabled", bool(existing["enabled"]) if existing else True)
            if not isinstance(name, str) or not name.strip():
                raise ApiError(422, "name required")
            if not valid_time(opens) or not valid_time(closes) or opens >= closes:
                raise ApiError(422, "invalid opening hours")
            if type(capacity) is not int or capacity < 1:
                raise ApiError(422, "capacity must be a positive integer")
            if type(enabled) is not bool:
                raise ApiError(422, "invalid enabled")
            if existing is not None:
                # 维护冲突只检查未来已批准预约；待审批预约不阻塞，留待审批时重新校验。
                future = db.execute(
                    "SELECT start,end,people FROM bookings WHERE lab_id=? AND status='approved' "
                    "AND date||' '||end > ?",
                    (lid, now_str()),
                ).fetchall()
                for b in future:
                    if (
                        not enabled
                        or b["start"] < opens
                        or b["end"] > closes
                        or b["people"] > capacity
                    ):
                        raise ApiError(409, "conflicts with future approved bookings")
                db.execute(
                    "UPDATE labs SET name=?,opens=?,closes=?,capacity=?,enabled=? WHERE id=?",
                    (name.strip(), opens, closes, capacity, 1 if enabled else 0, lid),
                )
                db.commit()
                row = db.execute("SELECT * FROM labs WHERE id=?", (lid,)).fetchone()
            else:
                cur = db.execute(
                    "INSERT INTO labs(name,opens,closes,capacity,enabled) VALUES(?,?,?,?,?)",
                    (name.strip(), opens, closes, capacity, 1 if enabled else 0),
                )
                db.commit()
                row = db.execute("SELECT * FROM labs WHERE id=?", (cur.lastrowid,)).fetchone()
            return row_lab(row)
        except Exception:
            db.rollback()
            raise


def api_booking_create(db, user, body):
    require(user, "student")
    if not isinstance(body, dict):
        raise ApiError(422, "object required")
    # 学生身份只取自会话；指定他人 student_id 的代预约一律拒绝，禁止冒名创建。
    if body.get("student_id") is not None and body["student_id"] != user["id"]:
        raise ApiError(403, "cannot create booking for another student")
    lab_id = body.get("lab_id")
    day = body.get("date")
    start = body.get("start")
    end = body.get("end")
    people = body.get("people", 1)
    reason = body.get("reason", "")
    if type(lab_id) is not int:
        raise ApiError(422, "invalid lab_id")
    if not valid_date(day) or not valid_time(start) or not valid_time(end) or start >= end:
        raise ApiError(422, "invalid date or time range")
    if type(people) is not int or people < 1:
        raise ApiError(422, "people must be a positive integer")
    if not isinstance(reason, str):
        raise ApiError(422, "invalid reason")
    with DB_LOCK:
        db.execute("BEGIN IMMEDIATE")
        try:
            lab = db.execute("SELECT * FROM labs WHERE id=?", (lab_id,)).fetchone()
            if lab is None:
                raise ApiError(422, "unknown lab")
            if not lab["enabled"]:
                raise ApiError(409, "lab disabled")
            if people > lab["capacity"]:
                raise ApiError(422, "people exceed capacity")
            if start < lab["opens"] or end > lab["closes"]:
                raise ApiError(422, "outside opening hours")
            # 左闭右开重叠：既有.start < 新.end 且 既有.end > 新.start；首尾相邻不冲突。
            clash = db.execute(
                "SELECT 1 FROM bookings WHERE student_id=? AND lab_id=? AND date=? "
                "AND status IN ('pending','approved') AND start<? AND end>? LIMIT 1",
                (user["id"], lab_id, day, end, start),
            ).fetchone()
            if clash:
                raise ApiError(409, "overlapping active booking")
            cur = db.execute(
                "INSERT INTO bookings(student_id,lab_id,date,start,end,people,reason,status,created_at) "
                "VALUES(?,?,?,?,?,?,?,'pending',?)",
                (user["id"], lab_id, day, start, end, people, reason.strip(), now_str()),
            )
            booking_id = cur.lastrowid
            db.execute(
                "INSERT INTO history(booking_id,action,actor_id,reason,at) VALUES(?,?,?,?,?)",
                (booking_id, "created", user["id"], "", now_str()),
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
    return fetch_booking(db, booking_id)


def api_booking_action(db, user, booking_id, action, body):
    body = body if isinstance(body, dict) else {}
    reason = body.get("reason", "")
    if reason is None:
        reason = ""
    if not isinstance(reason, str):
        raise ApiError(422, "invalid reason")
    reason = reason.strip()
    if action in ("approve", "reject"):
        require(user, "teacher")
    else:
        require(user)
    if action == "reject" and not reason:
        raise ApiError(422, "rejection reason required")
    with DB_LOCK:
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
            if row is None:
                raise ApiError(404, "booking not found")
            if action == "cancel":
                if user["role"] != "student" or row["student_id"] != user["id"]:
                    raise ApiError(403, "only the owning student may cancel")
                if row["status"] not in ("pending", "approved"):
                    raise ApiError(409, "booking not cancellable")
                if row["date"] + " " + row["start"] <= now_str():
                    raise ApiError(409, "booking already started")
                db.execute("UPDATE bookings SET status='cancelled' WHERE id=?", (booking_id,))
            elif action == "approve":
                if row["status"] != "pending":
                    raise ApiError(409, "booking not pending")
                lab = db.execute("SELECT * FROM labs WHERE id=?", (row["lab_id"],)).fetchone()
                if lab is None or not lab["enabled"]:
                    raise ApiError(409, "lab disabled")
                if row["start"] < lab["opens"] or row["end"] > lab["closes"]:
                    raise ApiError(409, "outside opening hours")
                if row["people"] > lab["capacity"]:
                    raise ApiError(409, "people exceed capacity")
                clash = db.execute(
                    "SELECT 1 FROM bookings WHERE lab_id=? AND date=? AND status='approved' "
                    "AND id<>? AND start<? AND end>? LIMIT 1",
                    (row["lab_id"], row["date"], booking_id, row["end"], row["start"]),
                ).fetchone()
                if clash:
                    raise ApiError(409, "time slot already approved")
                db.execute("UPDATE bookings SET status='approved' WHERE id=?", (booking_id,))
            else:
                if row["status"] != "pending":
                    raise ApiError(409, "booking not pending")
                db.execute("UPDATE bookings SET status='rejected' WHERE id=?", (booking_id,))
            db.execute(
                "INSERT INTO history(booking_id,action,actor_id,reason,at) VALUES(?,?,?,?,?)",
                (booking_id, BOOKING_ACTION[action], user["id"], reason, now_str()),
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
    return fetch_booking(db, booking_id)


def api_bookings_list(db, user):
    require(user)
    with DB_LOCK:
        if user["role"] == "student":
            rows = db.execute(
                "SELECT * FROM bookings WHERE student_id=? ORDER BY id", (user["id"],)
            ).fetchall()
        else:
            rows = db.execute("SELECT * FROM bookings ORDER BY id").fetchall()
        return [row_booking(db, r) for r in rows]


def api_calendar(db, user, query):
    require(user)
    raw_id = (query.get("lab_id") or [""])[0]
    try:
        lab_id = int(raw_id)
    except (TypeError, ValueError):
        raise ApiError(422, "invalid lab_id")
    day = (query.get("date") or [""])[0]
    start = (query.get("start") or [None])[0]
    end = (query.get("end") or [None])[0]
    if not valid_date(day):
        raise ApiError(422, "invalid date")
    if (start is None) != (end is None):
        raise ApiError(422, "start and end must be provided together")
    with DB_LOCK:
        lab = db.execute("SELECT * FROM labs WHERE id=?", (lab_id,)).fetchone()
        if lab is None:
            raise ApiError(404, "lab not found")
        opens, closes = lab["opens"], lab["closes"]
        win_start = start if start is not None else opens
        win_end = end if end is not None else closes
        if not valid_time(win_start) or not valid_time(win_end) or win_start >= win_end:
            raise ApiError(422, "invalid time range")
        if win_start < opens or win_end > closes:
            raise ApiError(422, "outside opening hours")
        rows = db.execute(
            "SELECT start,end FROM bookings WHERE lab_id=? AND date=? AND status='approved' "
            "AND start<? AND end>? ORDER BY start,end",
            (lab_id, day, win_end, win_start),
        ).fetchall()
    merged = []
    for r in rows:
        s = max(r["start"], win_start)
        e = min(r["end"], win_end)
        if s >= e:
            continue
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    busy = [{"start": s, "end": e} for s, e in merged]
    free = []
    cursor = win_start
    for s, e in merged:
        if cursor < s:
            free.append({"start": cursor, "end": s})
        cursor = e
    if cursor < win_end:
        free.append({"start": cursor, "end": win_end})
    return {"open_time": opens, "close_time": closes, "busy": busy, "free": free}


class Handler(BaseHTTPRequestHandler):
    server_version = "LabFlow/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def _send_json(self, status, payload):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ApiError(422, "invalid content length")
        raw = self.rfile.read(length) if length > 0 else b""
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(422, "invalid json body")

    def _dispatch(self, method):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if not path.startswith("/api"):
                if method != "GET":
                    raise ApiError(405, "method not allowed")
                return self._static(path)
            user = None
            if path not in ("/api/health", "/api/login"):
                user = current_user(self.server.db, self.headers)
                if user is None:
                    raise ApiError(401, "authentication required")
            status, payload = self._route(method, path, parse_qs(parsed.query), user)
            self._send_json(status, payload)
        except ApiError as exc:
            self._send_json(exc.status, {"error": exc.message})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self._send_json(500, {"error": "internal error"})

    def _route(self, method, path, query, user):
        db = self.server.db
        if path == "/api/health" and method == "GET":
            return 200, {"status": "ok"}
        if path == "/api/login" and method == "POST":
            return 200, api_login(db, self._body())
        if path == "/api/me" and method == "GET":
            return 200, row_user(user)
        if path == "/api/logout" and method == "POST":
            token = bearer_token(self.headers)
            with DB_LOCK:
                db.execute("DELETE FROM sessions WHERE token=?", (token,))
            return 200, {"status": "ok"}
        if path == "/api/users":
            if method == "GET":
                require(user, "admin")
                with DB_LOCK:
                    rows = db.execute("SELECT * FROM users ORDER BY id").fetchall()
                return 200, [row_user(r) for r in rows]
            if method == "POST":
                return 200, api_users_write(db, user, self._body())
        if path == "/api/labs":
            if method == "GET":
                with DB_LOCK:
                    rows = db.execute("SELECT * FROM labs ORDER BY id").fetchall()
                return 200, [row_lab(r) for r in rows]
            if method == "POST":
                return 200, api_labs_write(db, user, self._body())
        if path == "/api/calendar" and method == "GET":
            return 200, api_calendar(db, user, query)
        if path == "/api/bookings":
            if method == "GET":
                return 200, api_bookings_list(db, user)
            if method == "POST":
                return 200, api_booking_create(db, user, self._body())
        match = re.fullmatch(r"/api/bookings/(\d+)/(approve|reject|cancel)", path)
        if match and method == "POST":
            return 200, api_booking_action(db, user, int(match.group(1)), match.group(2), self._body())
        raise ApiError(404, "not found")

    def _static(self, path):
        root = self.server.frontend
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        full = os.path.normpath(os.path.join(root, rel))
        if full != root and not full.startswith(root + os.sep):
            raise ApiError(403, "forbidden")
        if not os.path.isfile(full):
            raise ApiError(404, "not found")
        with open(full, "rb") as fh:
            data = fh.read()
        ctype = MIME.get(os.path.splitext(full)[1].lower(), "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)


def main():
    global DEMO_PASSWORD
    parser = argparse.ArgumentParser(description="LabFlow V1 backend")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--db", default="labflow.db")
    args = parser.parse_args()

    password = os.environ.get("LABFLOW_DEMO_CODE")
    if password:
        print("[LabFlow] 使用 LABFLOW_DEMO_CODE 环境变量中的演示口令")
    else:
        password = secrets.token_hex(4)
        print("[LabFlow] LABFLOW_DEMO_CODE 未配置，本次随机演示口令: %s" % password)
    DEMO_PASSWORD = password

    db = sqlite3.connect(args.db, check_same_thread=False, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=5000")
    with DB_LOCK:
        db.executescript(SCHEMA)
    seed(db, password)

    frontend = os.path.normpath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "frontend")
    )
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.db = db
    server.frontend = frontend
    print("[LabFlow] 演示账户: admin / teacher / lab / student1 / student2（共用演示口令）")
    print("[LabFlow] 服务启动: http://%s:%d  数据库: %s" % (args.host, args.port, os.path.abspath(args.db)))
    if not os.path.isdir(frontend):
        print("[LabFlow] 提示: 未找到 frontend/ 目录，静态页面暂不可用，API 正常。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        db.close()


if __name__ == "__main__":
    main()

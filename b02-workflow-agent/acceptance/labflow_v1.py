"""LabFlow V1 HTTP contract tests. Called by the trusted suite inside one fresh B06 container per ID."""
import datetime
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import os
import secrets
import subprocess
import sys
import threading
import time

port = 8055
secret = secrets.token_hex(12)
sessions = {}


def call(user, path, body=None, expected=200):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    method = "GET" if body is None else "POST"
    try:
        conn.request(method, "/api/" + path, None if body is None else json.dumps(body),
                     {"Content-Type": "application/json", "X-Lab-Session": sessions.get(user, "")})
        res = conn.getresponse()
        trace.append(f"{method}:/api/{path.split('?')[0]}:{res.status}")
        if expected is None:
            return res.status
        assert res.status == expected, f"{method} /api/{path.split('?')[0]} {res.status} != {expected}"
        return json.loads(res.read(100000))
    finally:
        conn.close()


def start():
    proc = subprocess.Popen([sys.executable, "-B", "backend/app.py", "--port", str(port), "--db", "/tmp/probe.db"],
                            env={**os.environ, "LABFLOW_DEMO_CODE": secret}, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(70):
        if proc.poll() is not None:
            break
        try:
            if call("", "health", expected=None) == 200:
                return proc
        except OSError:
            pass
        time.sleep(.1)
    raise RuntimeError("server not ready")


def race(*requests):
    gate = threading.Barrier(len(requests))
    def send(args):
        gate.wait(timeout=4)
        return call(*args, expected=None)
    with ThreadPoolExecutor(len(requests)) as pool:
        return sorted(pool.map(send, requests))


def bookings():
    return call("teacher", "bookings")


def labs():
    return call("lab", "labs")


def change(expected=200, **fields):
    return call("lab", "labs", {"id": lab, **fields}, expected)


def operation(item, op, expected=200, user=None, reason="checked"):
    return call(user or ("student1" if op == "cancel" else "teacher"),
                f"bookings/{item['id']}/{op}", {"reason": reason}, expected)


def book(user="student1", expected=200, **fields):
    return call(user, "bookings", {**slot, **fields}, expected)


def calendar(extra="", expected=200):
    return call("student1", f"calendar?lab_id={lab}&date={day}" + extra, expected=expected)


def restart():
    global proc
    proc.terminate()
    proc.wait(4)
    proc = start()


def check():
    if case_id == "LF01":
        call("", "bookings", expected=401)
        item = book()
        saved = bookings()
        operation(item, "cancel", 403, "student2")
        assert saved == bookings()
        users = call("admin", "users")
        change(capacity=9)
        assert labs()[0]["capacity"] == 9
        for who in sessions:
            if who != "admin":
                call(who, "users", {"username": "new", "name": "test", "role": "student"}, 403)
            if who != "lab":
                call(who, "labs", {"id": lab, "capacity": 8}, 403)
            if who != "teacher":
                operation(item, "approve", 403, who)
            if not who.startswith("student"):
                book(who, 403)
        assert saved == bookings() and labs()[0]["capacity"] == 9
        operation(item, "approve")
        saved = bookings()
        assert saved[0]["status"] == "approved" and saved[0]["history"][-1]["actor"]
        for name, role, code in [("student1", "student", 409), ("other", "bad", 422), ("", "teacher", 422)]:
            call("admin", "users", {"username": name, "role": role, "name": "Test"}, code)
        assert call("admin", "users") == users
        for who, update in [("student1", {"enabled": False}), ("student2", {"role": "teacher"})]:
            uid = next(u["id"] for u in users if u["username"] == who)
            call("admin", "users", {"id": uid, **update})
            call(who, "me", expected=401)
        login("student1", 401)
        login("student2")
        assert call("student2", "me")["role"] == "teacher"
        book("student2", 403)
        users = call("admin", "users")
        assert not next(u for u in users if u["username"] == "student1")["enabled"]
        assert next(u for u in users if u["username"] == "student2")["role"] == "teacher"
        restart()
        assert call("admin", "users") == users and bookings() == saved
        call("student1", "me", expected=401)
        assert call("student2", "me")["role"] == "teacher"
    elif case_id == "LF02":
        from pathlib import Path
        import re
        html = Path("frontend/index.html").read_text("utf8")
        assert not re.search(r"删除实验室|移除实验室|实验室删除|data-labdelete|['\"]DELETE['\"]", html, re.I)
        old = book(date=str(datetime.date.today() - datetime.timedelta(days=3)), people=10)
        operation(old, "approve")
        change(name="Test", capacity=9, opens="08:30")
        config = labs()[0]
        assert (config["name"], config["opens"], config["capacity"]) == ("Test", "08:30", 9)
        assert calendar()["open_time"] == "08:30"
        book(people=10, expected=422)
        book(start="08:00", expected=422)
        item = book(people=8)
        operation(item, "approve")
        before = labs(), bookings()
        for fields in [{"capacity": 7}, {"enabled": False}, {"opens": "10:00"}]:
            change(409, **fields)
            assert (labs(), bookings()) == before
        change(capacity=8)
        assert labs()[0]["capacity"] == 8
        change(capacity=10)
        big = book(people=9, start="11:00", end="12:00")
        change(capacity=8)
        before = labs(), bookings()
        assert before[0][0]["capacity"] == 8
        operation(big, "approve", 409)
        assert (labs(), bookings()) == before
        assert next(b for b in bookings() if b["id"] == big["id"])["status"] == "pending"
        operation(item, "cancel")
        change(capacity=10, enabled=False)
        before = labs(), bookings()
        assert not before[0][0]["enabled"]
        for path in ("/api/labs", f"/api/labs/{lab}"):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("DELETE", path, headers={"X-Lab-Session": sessions["lab"]})
                code = conn.getresponse().status
                trace.append(f"DELETE:{path}:{code}")
                assert code in (404, 405, 501)
            finally:
                conn.close()
        assert before == (labs(), bookings())
        book(expected=409)
        operation(big, "approve", 409)
        assert before == (labs(), bookings())
        restart()
        assert before == (labs(), bookings())
    elif case_id == "LF03":
        item = book()
        assert calendar()["busy"] == []
        operation(item, "approve")
        assert calendar()["busy"] == [{"start": "09:00", "end": "10:00"}]
        assert not calendar("&start=10:00&end=11:00")["busy"]
        change(opens="08:30")
        assert calendar()["open_time"] == "08:30"
        before = labs(), calendar()
        change(409, opens="10:00")
        assert (labs(), calendar()) == before
        operation(item, "cancel")
        assert not calendar()["busy"]
        operation(book(), "reject")
        assert not calendar()["busy"]
        saved = bookings()
        for suffix in ["&start=11:00", "&start=23:00&end=02:00", "&start=07:00&end=09:00"]:
            calendar(suffix, 422)
        call("student1", f"calendar?lab_id={lab}&date=bad", expected=422)
        assert saved == bookings()
    elif case_id == "LF04":
        for people in (0, -1, 1.2, "1", 11, True):
            book(expected=422, people=people)
        for fields in [dict(start="bad"), dict(date="invalid"), dict(end="09:00"),
                       dict(start="23:00", end="01:00"), dict(start="07:00")]:
            book(expected=422, **fields)
        assert not bookings()
        assert race(*[("student1", "bookings", slot)] * 2) == [200, 409]
        assert len(bookings()) == 1
        item = bookings()[0]
        assert item["people"] == 1 and item["status"] == "pending"
        book("student2", people=3)
        assert len(bookings()) == 2 and {b["people"] for b in bookings()} == {1, 3}
        for approved in (False, True):
            if approved:
                operation(item, "approve")
            before = bookings()
            for left, right in [("09:00", "10:00"), ("09:30", "10:30"), ("08:30", "11:00")]:
                book(expected=409, start=left, end=right)
            assert before == bookings()
            adjacent = book(start="10:00", end="11:00")
            operation(adjacent, "cancel")
        operation(item, "cancel")
        operation(book(), "reject")
        before = bookings()
        book()
        book(expected=409)
        saved = bookings()
        assert len(saved) == len(before) + 1
        book(expected=409)
        assert bookings() == saved
        pair = [("student1", "bookings", {**slot, "start": "13:00", "end": "14:00"}),
                ("student1", "bookings", {**slot, "start": "13:30", "end": "15:00"})]
        assert race(*pair) == [200, 409]
        assert len(bookings()) == len(saved) + 1
    elif case_id == "LF04-owner":
        book()
        before = bookings()
        restart()
        assert before == bookings()
        book("", 401)
        book("teacher", 403)
        target = next(u for u in call("admin", "users") if u["username"] == "student2")
        book(expected=403, student_id=target["id"], start="11:00", end="12:00")
        assert before == bookings()
    elif case_id == "LF05":
        for state in ("pending", "approved", "rejected"):
            item = book()
            if state != "pending":
                operation(item, "approve" if state == "approved" else "reject")
            operation(item, "cancel", 403, "student2")
            if state != "rejected":
                operation(item, "cancel")
                updated = next(b for b in bookings() if b["id"] == item["id"])
                assert updated["status"] == "cancelled"
                assert len([h for h in updated["history"] if h["action"] == "cancelled"]) == 1
                assert not calendar()["busy"]
            before = bookings()
            operation(item, "cancel", 409)
            operation(item, "approve", 409)
            assert bookings() == before
        old = book(date=str(datetime.date.today() - datetime.timedelta(days=3)))
        before = bookings()
        operation(old, "cancel", 409)
        assert bookings() == before
        item = book()
        cancel = ("student1", f"bookings/{item['id']}/cancel", {})
        assert race(cancel, cancel) == [200, 409]
        item = book()
        assert race(("student1", f"bookings/{item['id']}/cancel", {}),
                    ("teacher", f"bookings/{item['id']}/approve", {})) in ([200, 200], [200, 409])
        saved = bookings()
        last = next(b for b in saved if b["id"] == item["id"])
        assert last["status"] == "cancelled" and not calendar()["busy"]
        actions = [h["action"] for h in last["history"]]
        assert actions.count("cancelled") == 1 and actions.count("approved") <= 1
        restart()
        assert bookings() == saved and not calendar()["busy"]
    elif case_id == "LF06":
        test = book(start="08:00", end="09:00")
        for update in ({"enabled": False}, {"enabled": True, "opens": "08:30"}):
            change(**update)
            before = bookings()
            operation(test, "approve", 409)
            assert before == bookings()
        change(opens="08:00")
        operation(test, "cancel")
        operation(test, "approve", 409)
        first = book(people=9)
        change(capacity=8)
        before = labs(), bookings()
        operation(first, "approve", 409)
        assert before == (labs(), bookings())
        operation(first, "reject", 422, reason="")
        operation(first, "reject", reason="capacity")
        rejected = next(b for b in bookings() if b["id"] == first["id"])
        assert rejected["status"] == "rejected"
        assert rejected["history"][-1]["reason"] == "capacity" and not calendar()["busy"]
        second, third = book(), book("student2")
        assert race(*[("teacher", f"bookings/{b['id']}/approve", {}) for b in (second, third)]) == [200, 409]
        assert len(calendar()["busy"]) == 1
        winner, = [b for b in bookings() if b["status"] == "approved"]
        assert winner["history"][-1]["actor"] and winner["history"][-1]["action"] == "approved"
        before = bookings(), calendar()
        for b in (winner, first):
            operation(b, "approve", 409)
        operation(next(b for b in bookings() if b["status"] == "pending"), "approve", 409)
        assert (bookings(), calendar()) == before
        restart()
        assert (bookings(), calendar()) == before
        operation(winner, "approve", 409)
    elif case_id == "LF07-race":
        def pair(user, path, data):
            return race((user, path, data), (user, path, data))
        assert pair("student1", "bookings", slot) == [200, 409]
        assert len(bookings()) == 1
        item, = bookings()
        assert item["status"] == "pending" and len(item["history"]) == 1
        assert pair("teacher", f"bookings/{item['id']}/approve", {}) == [200, 409]
        approved, = bookings()
        assert approved["status"] == "approved" and len(approved["history"]) == 2
        assert calendar()["busy"] == [{"start":"09:00", "end":"10:00"}]
        assert pair("student1", f"bookings/{item['id']}/cancel", {}) == [200, 409]
        cancelled, = bookings()
        assert cancelled["status"] == "cancelled" and not calendar()["busy"]
        assert [h["action"] for h in cancelled["history"]] == ["created","approved","cancelled"]
        assert pair("lab","labs",{"id":lab,"capacity":10}) == [200,200]
        big = book(people=9)
        before = next(b for b in bookings() if b["id"] == big["id"])
        assert race(("lab","labs",{"id":lab,"capacity":8}),
                    ("teacher",f"bookings/{big['id']}/approve",{})) == [200,409]
        saved = bookings(), labs(), calendar()
        assert len(saved[0]) == 2 and len(saved[1]) == 1
        target = next(b for b in saved[0] if b["id"] == big["id"])
        if saved[1][0]["capacity"] == 8:
            assert target == before and not saved[2]["busy"]
            operation(big,"approve",409)
        else:
            assert saved[1][0]["capacity"] == 10 and target["status"] == "approved"
            assert len(target["history"]) == 2 and len(saved[2]["busy"]) == 1
            change(409,capacity=8)
        restart()
        assert (bookings(), labs(), calendar()) == saved
    elif case_id == "LF07":
        first = book()
        operation(first, "approve")
        before = bookings(), labs(), calendar(), call("admin", "users")
        for role, code, data in [("", 401, {}), ("teacher", 403, {}), ("student1", 422, {"people": 0}), ("student1", 409, {})]:
            book(role, code, **data)
            assert before == (bookings(), labs(), calendar(), call("admin", "users"))
        call("student2", "logout", {})
        restart()
        call("student2", "me", expected=401)
        book(expected=409)
        assert before == (bookings(), labs(), calendar(), call("admin", "users"))
    else:
        raise ValueError("unknown case")


def login(user, code=200):
    data = call("", "login", {"username": user, "password": secret}, code)
    if code == 200:
        sessions[user] = data["session"]


proc = start()
try:
    for user in ("admin", "lab", "teacher", "student1", "student2"):
        login(user)
    lab = labs()[0]["id"]
    day = str(datetime.date.today() + datetime.timedelta(days=7))
    slot = {"lab_id": lab, "date": day, "start": "09:00", "end": "10:00"}
    check()
finally:
    proc.terminate()
    proc.wait(4)

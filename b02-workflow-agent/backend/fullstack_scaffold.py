"""确定性的完整前后端项目脚手架（DEL-01）。

用途：当需求确认选择 full-web-project 时，平台可以生成一个真实可启动的最小项目：
后端提供 /api/tasks 增删改查 + SQLite 持久化，前端通过真实 fetch 调用接口并支持
状态/优先级筛选。脚手架由平台代码生成，不依赖模型输出，保证交付基线可用；
模型可以在此基线上继续完善。所有文件都受 write_scope 与敏感值扫描约束。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_BACKEND_APP = r'''from __future__ import annotations

import argparse
import json
import mimetypes
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

DB_PATH = "tasks.sqlite3"
VALID_STATUS = ("todo", "doing", "done")
VALID_PRIORITY = ("low", "medium", "high")


def init_db(path: str) -> None:
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS tasks ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "title TEXT NOT NULL, "
        "status TEXT NOT NULL DEFAULT 'todo', "
        "priority TEXT NOT NULL DEFAULT 'medium', "
        "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    connection.commit()
    connection.close()


class Handler(BaseHTTPRequestHandler):
    db_path = DB_PATH
    frontend_root = Path("frontend")

    def log_message(self, fmt, *args):
        return

    def _send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        if not length:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def _connect(self):
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        return connection

    def do_OPTIONS(self):
        self._send(204, {})

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            self._send(200, {"status": "ok", "service": "task-manager"})
            return
        if parsed.path == "/api/tasks":
            query = parse_qs(parsed.query)
            clauses, params = [], []
            if query.get("status"):
                clauses.append("status=?")
                params.append(query["status"][0])
            if query.get("priority"):
                clauses.append("priority=?")
                params.append(query["priority"][0])
            sql = "SELECT id,title,status,priority,created_at FROM tasks"
            if clauses:
                sql += " WHERE " + " AND ".join(clauses)
            sql += " ORDER BY id DESC"
            connection = self._connect()
            try:
                rows = [dict(row) for row in connection.execute(sql, params)]
            finally:
                connection.close()
            self._send(200, {"items": rows})
            return
        self._serve_static(parsed.path)

    def _serve_static(self, path):
        relative = "index.html" if path in ("", "/") else path.lstrip("/")
        root = self.frontend_root.resolve()
        candidate = (root / relative).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            self._send(404, {"error": "not found"})
            return
        if not candidate.is_file():
            candidate = root / "index.html"
        if not candidate.is_file():
            self._send(404, {"error": "not found"})
            return
        body = candidate.read_bytes()
        content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in ("application/javascript",):
            content_type += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if urlparse(self.path).path != "/api/tasks":
            self._send(404, {"error": "not found"})
            return
        try:
            payload = self._read()
        except ValueError:
            self._send(400, {"error": "invalid json"})
            return
        title = str(payload.get("title") or "").strip()
        status = str(payload.get("status") or "todo")
        priority = str(payload.get("priority") or "medium")
        if not title or status not in VALID_STATUS or priority not in VALID_PRIORITY:
            self._send(400, {"error": "title/status/priority invalid"})
            return
        connection = self._connect()
        try:
            cursor = connection.execute(
                "INSERT INTO tasks(title,status,priority) VALUES(?,?,?)",
                (title, status, priority),
            )
            connection.commit()
            item = {"id": cursor.lastrowid, "title": title, "status": status, "priority": priority}
        finally:
            connection.close()
        self._send(201, item)

    def do_PUT(self):
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/tasks/"):
            self._send(404, {"error": "not found"})
            return
        task_id = parsed.path.rsplit("/", 1)[-1]
        if not task_id.isdigit():
            self._send(400, {"error": "invalid id"})
            return
        try:
            payload = self._read()
        except ValueError:
            self._send(400, {"error": "invalid json"})
            return
        title = str(payload.get("title") or "").strip()
        status = str(payload.get("status") or "todo")
        priority = str(payload.get("priority") or "medium")
        if not title or status not in VALID_STATUS or priority not in VALID_PRIORITY:
            self._send(400, {"error": "title/status/priority invalid"})
            return
        connection = self._connect()
        try:
            cursor = connection.execute(
                "UPDATE tasks SET title=?, status=?, priority=? WHERE id=?",
                (title, status, priority, int(task_id)),
            )
            connection.commit()
            found = cursor.rowcount > 0
        finally:
            connection.close()
        self._send(200 if found else 404, {"id": int(task_id), "title": title, "status": status, "priority": priority} if found else {"error": "not found"})

    def do_DELETE(self):
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/tasks/"):
            self._send(404, {"error": "not found"})
            return
        task_id = parsed.path.rsplit("/", 1)[-1]
        if not task_id.isdigit():
            self._send(400, {"error": "invalid id"})
            return
        connection = self._connect()
        try:
            cursor = connection.execute("DELETE FROM tasks WHERE id=?", (int(task_id),))
            connection.commit()
            found = cursor.rowcount > 0
        finally:
            connection.close()
        self._send(200 if found else 404, {"deleted": int(task_id)} if found else {"error": "not found"})


def main():
    parser = argparse.ArgumentParser(description="Task manager HTTP API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--db", default=DB_PATH)
    parser.add_argument("--frontend-dir", default="frontend")
    args = parser.parse_args()
    init_db(args.db)
    Handler.db_path = args.db
    Handler.frontend_root = Path(args.frontend_dir).resolve()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    print("Task manager: http://%s:%s/ (db=%s)" % (args.host, args.port, args.db))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
'''

_BACKEND_TESTS = r'''from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import Handler, init_db  # noqa: E402


def call(base, method, path, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        base + path, data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


class TaskApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.database = str(Path(cls.temporary.name) / "tasks.sqlite3")
        init_db(cls.database)
        Handler.db_path = cls.database
        Handler.frontend_root = (Path(__file__).resolve().parents[1] / "frontend").resolve()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.server.daemon_threads = True
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.temporary.cleanup()

    def test_full_crud_and_filters(self):
        status, created = call(self.base, "POST", "/api/tasks", {
            "title": "实现登录", "status": "todo", "priority": "high"})
        self.assertEqual(status, 201)
        task_id = created["id"]
        call(self.base, "POST", "/api/tasks", {
            "title": "补充文档", "status": "done", "priority": "low"})

        _, listing = call(self.base, "GET", "/api/tasks")
        self.assertTrue(any(item["id"] == task_id for item in listing["items"]))
        _, filtered = call(self.base, "GET", "/api/tasks?status=todo&priority=high")
        self.assertEqual([item["id"] for item in filtered["items"]], [task_id])

        _, updated = call(self.base, "PUT", "/api/tasks/%d" % task_id, {
            "title": "实现登录并复核", "status": "doing", "priority": "medium"})
        self.assertEqual(updated["status"], "doing")
        call(self.base, "DELETE", "/api/tasks/%d" % task_id)
        _, after = call(self.base, "GET", "/api/tasks")
        self.assertFalse(any(item["id"] == task_id for item in after["items"]))

    def test_data_survives_restart(self):
        _, created = call(self.base, "POST", "/api/tasks", {"title": "重启后仍存在"})
        task_id = created["id"]
        second = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        second.daemon_threads = True
        thread = threading.Thread(target=second.serve_forever, daemon=True)
        thread.start()
        try:
            base = "http://127.0.0.1:%d" % second.server_port
            _, listing = call(base, "GET", "/api/tasks")
            self.assertTrue(any(item["id"] == task_id for item in listing["items"]))
        finally:
            second.shutdown()
            second.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
'''

_FRONTEND_HTML = r'''<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>@@TITLE@@ · 任务管理</title>
  <link rel="stylesheet" href="styles.css">
</head>
<body>
  <main class="shell">
    <h1>@@TITLE@@</h1>
    <p class="subtitle">数据由后端 API 提供，新增、修改、删除与筛选均通过真实 HTTP 请求完成。</p>
    <form id="task-form" class="toolbar">
      <input id="task-title" name="title" placeholder="任务标题" required>
      <select id="task-priority" name="priority">
        <option value="low">低优先级</option>
        <option value="medium" selected>中优先级</option>
        <option value="high">高优先级</option>
      </select>
      <button type="submit">新增任务</button>
    </form>
    <div class="filters">
      <label>状态 <select id="filter-status"><option value="">全部</option><option value="todo">待办</option><option value="doing">进行中</option><option value="done">已完成</option></select></label>
      <label>优先级 <select id="filter-priority"><option value="">全部</option><option value="low">低</option><option value="medium">中</option><option value="high">高</option></select></label>
      <span id="status-line" role="status"></span>
    </div>
    <ul id="task-list" class="tasks"></ul>
  </main>
  <script src="app.js"></script>
</body>
</html>
'''

_FRONTEND_JS = r'''const API = '/api/tasks';
const elements = {
  form: document.getElementById('task-form'),
  title: document.getElementById('task-title'),
  priority: document.getElementById('task-priority'),
  statusFilter: document.getElementById('filter-status'),
  priorityFilter: document.getElementById('filter-priority'),
  list: document.getElementById('task-list'),
  status: document.getElementById('status-line'),
};
const labels = {todo: '待办', doing: '进行中', done: '已完成'};

async function request(method, path, payload) {
  const options = {method, headers: {'Content-Type': 'application/json'}};
  if (payload !== undefined) options.body = JSON.stringify(payload);
  const response = await fetch(path, options);
  if (!response.ok) throw new Error(`${method} ${path} 失败: ${response.status}`);
  return response.status === 204 ? null : response.json();
}

function statusText(text) {
  elements.status.textContent = text;
}

function render(items) {
  elements.list.replaceChildren();
  if (!items.length) {
    const empty = document.createElement('li');
    empty.textContent = '没有符合条件的任务';
    elements.list.append(empty);
    return;
  }
  items.forEach((item) => {
    const line = document.createElement('li');
    line.dataset.id = String(item.id);
    const title = document.createElement('span');
    title.className = 'title';
    title.textContent = item.title;
    const stateSelect = document.createElement('select');
    stateSelect.className = 'row-status';
    Object.keys(labels).forEach((value) => {
      const option = document.createElement('option');
      option.value = value;
      option.textContent = labels[value];
      if (value === item.status) option.selected = true;
      stateSelect.append(option);
    });
    stateSelect.addEventListener('change', () => update(item, {status: stateSelect.value}));
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'danger';
    remove.textContent = '删除';
    remove.addEventListener('click', () => removeTask(item.id));
    const badge = document.createElement('span');
    badge.className = `priority ${item.priority}`;
    badge.textContent = item.priority;
    line.append(title, badge, stateSelect, remove);
    elements.list.append(line);
  });
}

async function load() {
  const params = new URLSearchParams();
  if (elements.statusFilter.value) params.set('status', elements.statusFilter.value);
  if (elements.priorityFilter.value) params.set('priority', elements.priorityFilter.value);
  const query = params.toString();
  try {
    const data = await request('GET', query ? `${API}?${query}` : API);
    render(data.items);
    statusText(`已加载 ${data.items.length} 条任务`);
  } catch (error) {
    statusText(error.message);
  }
}

async function update(item, changes) {
  try {
    await request('PUT', `${API}/${item.id}`, {
      title: item.title, status: item.status, priority: item.priority, ...changes,
    });
    await load();
  } catch (error) {
    statusText(error.message);
  }
}

async function removeTask(id) {
  try {
    await request('DELETE', `${API}/${id}`);
    await load();
  } catch (error) {
    statusText(error.message);
  }
}

elements.form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const title = elements.title.value.trim();
  if (!title) return;
  try {
    await request('POST', API, {title, status: 'todo', priority: elements.priority.value});
    elements.title.value = '';
    await load();
  } catch (error) {
    statusText(error.message);
  }
});
elements.statusFilter.addEventListener('change', load);
elements.priorityFilter.addEventListener('change', load);
load();
'''

_FRONTEND_CSS = r'''body { margin: 0; font-family: system-ui, "Microsoft YaHei", sans-serif; background: #f4f6fb; color: #1f2937; }
.shell { max-width: 760px; margin: 40px auto; padding: 24px; background: #fff; border-radius: 12px; box-shadow: 0 8px 28px rgba(31,41,55,.08); }
h1 { margin: 0 0 4px; font-size: 24px; }
.subtitle { margin: 0 0 20px; color: #6b7280; font-size: 14px; }
.toolbar, .filters { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-bottom: 14px; }
input, select, button { padding: 8px 10px; border: 1px solid #d1d5db; border-radius: 6px; font-size: 14px; }
input { flex: 1; min-width: 220px; }
button { background: #2563eb; color: #fff; border-color: #2563eb; cursor: pointer; }
button.danger { background: #dc2626; border-color: #dc2626; }
#status-line { color: #059669; font-size: 13px; }
.tasks { list-style: none; margin: 0; padding: 0; }
.tasks li { display: flex; align-items: center; gap: 10px; padding: 10px 0; border-bottom: 1px solid #e5e7eb; }
.title { flex: 1; }
.priority { font-size: 12px; padding: 2px 8px; border-radius: 999px; background: #e5e7eb; }
.priority.high { background: #fee2e2; color: #b91c1c; }
.priority.low { background: #dcfce7; color: #15803d; }
'''

_REQUIREMENTS = """# 生成项目运行时只依赖 Python 标准库（http.server / sqlite3）。
# 验证环境：Python >= 3.10, SQLite >= 3.38。
# 如需部署到生产环境，请在此固定 WSGI 服务器与反向代理版本。
"""

_README = r'''# @@TITLE@@ · 完整前后端项目

由平台确定性脚手架生成，后端提供真实 REST API + SQLite 持久化，前端通过 `fetch` 调用后端接口。

## 目录
- `backend/app.py`：HTTP API 与静态文件托管；参数 `--host --port --db --frontend-dir`。
- `backend/tests/test_api.py`：真实 HTTP 增删改查、筛选与重启持久化测试。
- `frontend/`：原生 HTML/CSS/JS 前端，无外部资源依赖。
- `requirements.txt`：依赖清单（运行时仅标准库）。

## 启动
```sh
cd <项目目录>
py -3 -m unittest discover -s backend/tests -v
py -3 backend/app.py --host 127.0.0.1 --port @@PORT@@ --db tasks.sqlite3 --frontend-dir frontend
```
浏览器打开 http://127.0.0.1:@@PORT@@/ 。

## 数据与密钥
- 数据文件 `tasks.sqlite3` 由 `--db` 指定；复用同一文件即可在重启后保留数据。
- 本项目不需要任何 API Key。若后续扩展需要密钥，必须由环境变量在运行时提供，不得写入源码、README 或交付清单。

## 停止与重启
- 手工启动用 Ctrl+C；平台托管时用 `POST /api/runtime/stop` 与 `POST /api/runtime/restart`，并携带 owner_token 校验归属。
- 前端刷新即可看到最新版本；后端修改后按上述重启流程操作。

## 接口
- `GET /api/health`、`GET /api/tasks?status=&priority=`
- `POST /api/tasks`、`PUT /api/tasks/{id}`、`DELETE /api/tasks/{id}`
'''


def build_fullstack_scaffold(
    title: str,
    *,
    port: int = 5000,
    operations: list[dict[str, Any] | str] | None = None,
) -> dict[str, str]:
    """返回 {相对路径: 文件内容}；operations 仅作为接口清单写入 README 备注。"""
    import html
    safe_title = html.escape(str(title or "任务管理项目").strip()[:80])
    readme = _README.replace("@@TITLE@@", safe_title).replace("@@PORT@@", str(port))
    files = {
        "backend/app.py": _BACKEND_APP,
        "backend/requirements.txt": _REQUIREMENTS,
        "backend/tests/test_api.py": _BACKEND_TESTS,
        "frontend/index.html": _FRONTEND_HTML.replace("@@TITLE@@", safe_title),
        "frontend/app.js": _FRONTEND_JS,
        "frontend/styles.css": _FRONTEND_CSS,
        "README.md": readme,
    }
    if operations:
        listed = "\n".join(
            f"- `{item.get('method', 'GET')} {item.get('path', '')}` ← {item.get('op_id', '')}"
            if isinstance(item, dict) else f"- `{item}`"
            for item in operations
        )
        files["README.md"] += "\n## 来自已确认规格的接口\n" + listed + "\n"
    return files


def write_scaffold(target_root: Path, files: dict[str, str], *, overwrite: bool = False) -> list[str]:
    """把脚手架写入交付目录；默认不覆盖已有产物，返回实际写入的相对路径。"""
    root = Path(target_root).resolve()
    written: list[str] = []
    for relative, content in files.items():
        destination = (root / relative).resolve()
        destination.relative_to(root)
        if destination.exists() and not overwrite:
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content, encoding="utf-8")
        written.append(relative)
    return written


def interface_summary(spec: dict[str, Any] | None) -> list[str]:
    if not isinstance(spec, dict):
        return []
    contract = spec.get("contract") if isinstance(spec.get("contract"), dict) else {}
    operations = contract.get("operations") or []
    return [
        f"{item.get('method', 'GET')} {item.get('path', '')}"
        for item in operations if isinstance(item, dict)
    ]

"""Check only the built-in 7210 template in an empty directory, with no running workbench needed."""
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "b02-workflow-agent"))
from backend.fullstack_scaffold import build_fullstack_scaffold


def verify(rid):
    if not re.fullmatch("TASK-RUN-[A-F0-9]+", rid):
        raise ValueError("演练编号无效")
    folder = ROOT / "work" / "docker-acceptance" / rid
    expected = build_fullstack_scaffold("个人任务管理 · Docker 自动修复验收")
    with ZipFile(folder / "source.zip") as source, ZipFile(folder / "项目档案.zip") as records:
        manifest = json.loads(source.read("MANIFEST.json"))
        snapshot = json.loads(records.read("交付/MANIFEST.json"))
        if manifest["run_id"] != rid or snapshot["run_id"] != rid:
            raise ValueError("交付物运行编号不匹配")
        hashes = {f["path"]: f["sha256"] for f in manifest["files"]}
        if hashes != {f["path"]: f["sha256"] for f in snapshot["files"]}:
            raise ValueError("源码清单与验收记录不一致")
        if (set(hashes) != set(expected) | {"DELIVERY.md"} or
                sorted(source.namelist()) != sorted([*hashes, "MANIFEST.json"])):
            raise ValueError("交付文件不匹配")
        files = {name: source.read(name) for name in hashes}
        if any(hashlib.sha256(data).hexdigest() != hashes[name] for name, data in files.items()):
            raise ValueError("文件摘要不匹配")
        if any(files[k] != v.encode() for k, v in expected.items()):
            raise ValueError("只允许启动经比对的本机内置模板")
    print("PASS 交付源码与项目档案逐文件一致", len(files))
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        for name, data in files.items():
            path = Path(tmp) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT","WINDIR","TEMP","TMP","PATH"}}
        subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "backend/tests", "-v"],
                       cwd=tmp, env=env, timeout=45, check=True)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]

        def fetch(path, body=None):
            data = json.dumps(body).encode() if body else None
            req = Request(f"http://127.0.0.1:{port}" + path, data=data, headers={"Content-Type":"application/json"})
            with urlopen(req, timeout=3) as res:
                return res.read()

        for attempt in (1, 2):
            proc = subprocess.Popen([sys.executable, "backend/app.py", "--port", str(port)], cwd=tmp, env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                for _ in range(50):
                    if proc.poll() is not None:
                        raise RuntimeError("独立服务退出")
                    try:
                        if json.loads(fetch("/api/health"))["service"] == "task-manager":
                            break
                    except URLError:
                        time.sleep(0.1)
                else:
                    raise RuntimeError("健康检查超时")
                if attempt == 1:
                    if fetch("/") != files["frontend/index.html"]:
                        raise RuntimeError("页面内容与交付包不一致")
                    with (Path(tmp) / "frontend/index.html").open("ab") as f:
                        f.write(b"<!-- refresh check -->")
                    if not fetch("/").endswith(b"<!-- refresh check -->"):
                        raise RuntimeError("刷新没有读到最新页面")
                    fetch("/api/tasks", {"title":"standalone", "priority":"high"})
                if json.loads(fetch("/api/tasks"))["items"][0]["title"] != "standalone":
                    raise RuntimeError("持久化验证失败")
                print("PASS", "独立启动、页面更新和新增任务" if attempt == 1 else "独立重启与 SQLite 持久化")
            finally:
                proc.terminate()
                proc.wait(timeout=10)


if __name__ == "__main__":
    verify(sys.argv[1])

"""Operator-owned tests. No command, expected value or coverage comes from the delivery."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
import subprocess
from uuid import uuid4

from .delivery import sanitized_environment

DEFAULT = Path(__file__).resolve().parents[1] / "acceptance" / "suite.json"
BROWSER = DEFAULT.parents[2] / "frontend/tests/acceptLabFlow.mjs"


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def binding(req):
    return fingerprint({k: req[k] for k in ("id", "title", "description", "criteria", "constraints")})


def catalog(reqs, root):
    """Freeze reviewed scripts and contract bindings before dispatch. Reject the entire invalid suite."""
    path = Path(os.environ.get("WF_ACCEPTANCE_SUITE") or DEFAULT).resolve()
    wanted = {r["id"]: r for r in reqs}
    for r in reqs:
        r["binding"] = binding(r)
    tests = {}
    scripts = {}
    try:
        if path.is_relative_to(root) or path.stat().st_size > 256000:
            raise ValueError
        rows = json.loads(path.read_text("utf-8"))["cases"]
        if not isinstance(rows, list) or len(rows) > 100:
            raise ValueError
        for row in rows:
            req = wanted.get(row["req"])
            if not req or req["binding"] != row["binding"]:
                continue
            key = row["id"]
            engine = row.get("engine", "python")
            if engine not in ("python", "labflow_browser", "report"):
                raise ValueError
            script = ((path.parent / row["script"]).resolve() if engine == "python" else
                      BROWSER if engine == "labflow_browser" else Path(__file__))
            target = row["file"]
            if (not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", key) or key in tests
                    or (engine == "python" and (script.parent != path.parent or script.suffix != ".py"))
                    or script.stat().st_size > 22000
                    or not isinstance(row["covers"], list)
                    or not all(type(i) is int and 1 <= i <= len(req["criteria"]) for i in row["covers"])
                    or not re.fullmatch(r"[\w./-]{1,160}", target) or ".." in target or target.startswith("/")
                    or not isinstance(row["expected"], str) or not 0 < len(row["expected"]) <= 300):
                raise ValueError
            if script not in scripts:
                scripts[script] = script.read_text("utf-8")
            tests[key] = {**{k: row[k] for k in ("id", "req", "file", "expected", "covers")},
                          "source": scripts[script], "engine": engine}
        return sorted(tests.values(), key=lambda t: t["engine"] == "report"), []
    except (KeyError, OSError, ValueError, TypeError):
        return [], ["独立测试配置无效或不可用，请核对 WF_ACCEPTANCE_SUITE 和用例文件。"]


# A missing interpreter, crash, timeout or any other non-assertion must not trigger model repair.
WRAPPER = """
import sys, re
trace = []
try:
    exec(compile(SOURCE, '<operator-case>', 'exec'), {'case_id': sys.argv[1], '__name__': '__main__', 'trace': trace})
except AssertionError as error:
    import traceback
    lines = [frame.lineno for frame in traceback.extract_tb(error.__traceback__) if frame.filename == '<operator-case>']
    line = lines[-1] if lines else 0
    text = str(error)
    print('ASSERT ' + str(line) + ' ' + (text if re.fullmatch(r'[A-Z]{3,6} /api/[a-z0-9/_-]+ [0-9]{3} != [0-9]{3}', text) else ''))
    sys.exit(42)
else:
    print('VERIFIED', ' '.join(sorted(set(trace))))
"""


def report_case(case):
    return [f"- {case['req']} · {case['id']} · {case['status']} · {case['file']} · 验收条件 {case['covers']}",
            "  预期 " + case["expected"], "  实际 " + case["actual"]]


def check_trace(rows, requirements):
    # Verify the same rows rendered into the downloadable project report, including negative outcomes.
    if not requirements or not rows or any(r["status"] == "pending" for r in rows):
        return "pending", "仍有用例缺少实测记录。"
    for req in requirements:
        tests = [r for r in rows if r["req"] == req["id"]]
        if not tests or any(not r.get("actual") or not r.get("seconds") or r["status"] not in ("pass","fail")
                            for r in tests):
            return "pending", "未取得完整的逐项测试证据。"
        text = "\n".join(line for r in tests for line in report_case(r))
        if (not re.search(r"(GET|POST|DELETE) /api/", text) or not re.search(r"\b[24]\d\d\b", text)
                or not re.search("重启|回读|不变|重新查询|保留|释放|持久化", text)):
            return "pending", "报告缺少请求、预期状态码或持久化证据。"
        if not all(all(str(r[k]) in text for k in ("req","id","status","actual","expected")) for r in tests):
            return "pending", "报告与逐项执行结果不一致。"
    return "pass", f"已核对 {len(requirements)} 项需求和 {len(rows)} 个用例的请求、状态码与数据复查记录。"


def browser_case(stage, timeout):
    env = sanitized_environment()
    for key in ("DOCKER_HOST","DOCKER_TLS_VERIFY","DOCKER_CERT_PATH","DOCKER_CONFIG","B06_DOCKER_IMAGE"):
        if key in os.environ:
            env[key] = os.environ[key]
    name = "labflow-ui-" + uuid4().hex
    try:
        result = subprocess.run(["node", str(BROWSER), name], cwd=stage, env=env, timeout=timeout,
            capture_output=True, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if result.returncode == 0 and result.stdout.strip() == b"VERIFIED":
            return "pass", "浏览器实测登录、账户、实验室、申请、审批、驳回与取消，成功提示与 API 回读一致，冲突未误报成功。"
        if result.returncode == 2 and re.fullmatch(rb"ASSERT [a-z-]{1,40}", result.stdout.strip()):
            return "fail", "浏览器断言失败 " + result.stdout.decode().strip()[7:]
    except subprocess.TimeoutExpired:
        return "pending", "浏览器测试超时。"
    finally:
        subprocess.run(["docker","rm","-f",name], env=env, timeout=10, capture_output=True,
                       creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    return "pending", "浏览器环境不可用、页面版本未审核或后端启动未完成。"


def run_independent(root, files, tests, requirements=None):
    """B06 creates a disposable, offline container for each test, with no host mounts."""
    deadline = time.monotonic() + 180
    pending = "未取得有效测试结果，请检查测试环境、应用启动和接口契约。"
    rows = []
    for test in tests:
        row = {k: v for k, v in test.items() if k != "source"}
        rows.append(row)
        row.update(status="pending", actual=pending)
        if test.get("engine") == "report":
            row["status"], row["actual"] = check_trace(rows[:-1], requirements)
            continue
        if time.monotonic() >= deadline:
            row["actual"] = "整批测试达到时限。"
            continue
        try:
            from multiagent_quality.runner import run_case
            from b04.repair import snapshot
            with tempfile.TemporaryDirectory(prefix="req-test-") as temp:
                stage = Path(temp) / "project"
                log = Path(temp) / "case.log"
                stage.mkdir()
                size = 0
                for name, sha in files.items():
                    source = root / name
                    size += source.stat().st_size
                    if size > 32_000_000 or source.resolve() != source or not source.is_relative_to(root):
                        raise ValueError
                    data = source.read_bytes()
                    if hashlib.sha256(data).hexdigest() != sha:
                        raise ValueError
                    dest = stage / name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(data)
                if snapshot(stage).keys() != files.keys():
                    raise ValueError
                if test.get("engine") == "labflow_browser":
                    start = time.monotonic()
                    row["status"], row["actual"] = browser_case(stage, max(1, min(60, deadline-start)))
                    row["seconds"] = round(time.monotonic()-start, 2)
                    continue
                code = WRAPPER.replace("SOURCE", ascii(test["source"]))
                result = run_case(["python", "-I", "-B", "-c", code, test["id"]], cwd=stage,
                                  log_file=log, timeout_seconds=max(1, min(40, int(deadline - time.monotonic()))))
                row["seconds"] = round(result["duration_seconds"], 2)
                out = log.read_text("utf8").strip()
                if result["status"] == "PASS" and len(out) < 2000 and re.fullmatch(
                        r"VERIFIED(?: (?:GET|POST|DELETE):/api/[a-z0-9/_-]+:[1-5][0-9]{2})*", out):
                    actual = "独立容器中的断言全部通过。"
                    if out[8:]:
                        actual += " HTTP 实测 " + "，".join(x.replace(":", " ") for x in out[8:].split())
                    row.update(status="pass", actual=actual)
                elif result["status"] == "FAIL" and result["exit_code"] == 42 and re.fullmatch(
                        r"ASSERT [0-9]{1,6}(?: [A-Z]{3,6} /api/[a-z0-9/_-]+ [0-9]{3} != [0-9]{3})?", out):
                    line, _, detail = out[7:].partition(" ")
                    row.update(status="fail", actual=f"用例第 {line} 行断言失败 " + detail)
                elif result["status"] == "TIMEOUT":
                    row["actual"] = "测试超时，未判为业务失败。"
        except (ImportError, OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            row["actual"] = "未能执行独立测试，请核对 Docker、固定镜像和文件摘要。"
    return rows


def verdict(req, cases):
    failed = [c for c in cases if c["status"] == "fail"]
    if failed:
        return "fail", "；".join(c["id"] + " " + c["actual"] for c in failed)
    covered = {i for c in cases if c["status"] == "pass" for i in c["covers"]}
    missing = sorted(set(range(1, len(req["criteria"]) + 1)) - covered)
    if missing:
        return "pending", "尚未覆盖验收条件 " + "、".join(map(str, missing))
    if not all(c["status"] == "pass" for c in cases):
        return "pending", "仍有独立用例未完成。"
    return "pass", "独立测试覆盖全部验收条件，已通过 " + "、".join(c["id"] for c in cases)

"""Trusted process runner. Suites are operator configuration, never model input."""
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from .evidence import artifact_path, sha256_file, sign_report
from .validation import obj, text, integer, unique_strings, sequence, ContractError

def run_case(command, *, cwd, log_file, timeout_seconds, max_output_bytes=1048576, env_extra=None):
    """No host fallback. Only pass an archive, never mount host directories."""
    import sys
    import re
    if not isinstance(command,list) or not command or not all(isinstance(x,str) and x for x in command):
        raise ContractError("invalid command")
    integer(timeout_seconds,"timeout_seconds",1)
    integer(max_output_bytes,"max_output_bytes",1)
    image=os.getenv("B06_DOCKER_IMAGE") or os.getenv("B04_TEST_DOCKER_IMAGE","")
    if not re.fullmatch("sha256:[0-9a-f]{64}",image):
        raise ContractError("Docker pinned image required")
    src=str(Path(__file__).resolve().parents[2]/"b04-agent-integration"/"src")
    if src not in sys.path:
        sys.path.insert(0,src)
    from b04.repair import docker,pack,snapshot
    files=snapshot(Path(cwd))
    argv=list(command)
    if argv[0]==sys.executable:
        argv[0]="python"
    name="b06-"+uuid4().hex
    args=["create","-i","--name",name,"--pull=never","--network=none","--read-only",
          "--cap-drop=ALL","--security-opt=no-new-privileges","--user=10001:10001",
          "--pids-limit=64","--memory=512m","--cpus=1","--tmpfs=/tmp:rw,nosuid,nodev,size=64m",
          "--tmpfs=/job:rw,exec,nosuid,nodev,size=128m,mode=1777","-w","/job","-e","HOME=/tmp"]
    for k,v in (env_extra or {}).items():
        if not re.fullmatch("[A-Za-z_][A-Za-z_0-9]*",k) or not isinstance(v,str):
            raise ContractError("invalid container environment")
        args.extend(["-e",k+"="+v])
    args.extend(["--entrypoint","/bin/sh",image,"-ec",'tar -xf -; exec "$@"',"case",*argv])
    started=time.monotonic()
    try:
        # Keep daemon setup warnings separate from the command's actual test output.
        rc, log = docker(args, min(30, timeout_seconds))
        if rc == 0:
            remaining = min(120, timeout_seconds) - (time.monotonic() - started)
            rc, log = (docker(["start", "-ai", name], remaining, pack(files))
                       if remaining > 0 else (None, ""))
        elif rc is not None:
            raise ContractError("Docker create failed: " + log[:300])
    finally:
        cleanup, detail = docker(["rm", "-f", name], 10)
        if cleanup != 0 and "No such container" not in detail:
            raise ContractError("Docker cleanup failed: " + detail[:300])
    if rc==125:
        Path(log_file).write_text(log,encoding="utf8")
        raise ContractError("Docker unavailable: "+log[:300])
    body=log.encode()
    Path(log_file).write_bytes(body[:max_output_bytes])
    status="TIMEOUT" if rc is None else "OUTPUT_LIMIT" if len(body)>max_output_bytes or log.endswith("[truncated]") else "PASS" if rc==0 else "FAIL"
    return dict(status=status,exit_code=rc,duration_seconds=time.monotonic()-started)


def run_suite(suite, *, context, root, key, log_directory="reports"):
    obj(suite, "suite"); obj(context, "context")
    base = Path(root).resolve(strict=True)
    cases = sequence(suite.get("cases"), "suite.cases")
    ids = [obj(c, "case").get("test_id") for c in cases]
    unique_strings(ids, "suite test IDs")
    artifacts = unique_strings(suite.get("required_artifacts"), "required_artifacts")
    # Fail before execution when prescribed input artifacts are missing.
    before = {name: sha256_file(artifact_path(base, name)) for name in artifacts}
    run_id = uuid4().hex
    if Path(log_directory).name != log_directory or log_directory in {"", ".", ".."}:
        raise ContractError("log_directory must be a single path segment")
    log_dir = (base / log_directory / run_id).resolve()
    log_dir.relative_to(base)
    log_dir.mkdir(parents=True)
    started = datetime.now(timezone.utc).isoformat(); results = []
    for case in cases:
        cid = text(case["test_id"], "test_id")
        # Filenames are generated independently of test identifiers.
        logfile = log_dir / f"case-{len(results)}.log"
        result = run_case(case.get("command"), cwd=base, log_file=logfile,
                          timeout_seconds=case.get("timeout_seconds", 30),
                          max_output_bytes=case.get("max_output_bytes", 1048576),
                          env_extra=suite.get("environment"))
        results.append({"test_id": cid, **result, "log_path": logfile.relative_to(base).as_posix(),
                        "log_sha256": sha256_file(logfile)})
    files = []
    for name, digest in before.items():
        current = sha256_file(artifact_path(base, name))
        if current != digest: raise ContractError(f"test changed candidate artifact: {name}")
        files.append({"path": name, "sha256": current})
    report = {"schema_version": 1, "context": context, "started_at": started,
              "finished_at": datetime.now(timezone.utc).isoformat(), "cases": results, "artifacts": files}
    return sign_report(report, key)

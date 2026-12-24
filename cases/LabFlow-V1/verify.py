"""Check the read-only LabFlow V1 archive using the Python standard library."""
import hashlib
import json
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FINAL = ROOT / "work/labflow-7100/final"
RUNS = ("TASK-RUN-1B702DDF", "TASK-RUN-0AAFEA66FB0D", "TASK-RUN-3E22CE20BD84", "TASK-RUN-171C46B0D62A")


def check(condition, label):
    if not condition:
        raise ValueError(label)


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def read_db(file):
    return closing(sqlite3.connect(file.as_uri() + "?mode=ro&immutable=1", uri=True))


def verify():
    checksums = (ROOT / "SHA256SUMS").read_text(encoding="utf8").splitlines()
    for line in checksums:
        expected, name = line.split("  ", 1)
        file = (ROOT / name).resolve()
        check(file.is_relative_to(ROOT) and digest(file) == expected, name)
        if file.suffix == ".zip":
            with zipfile.ZipFile(file) as archive:
                check(archive.testzip() is None, name)
        if file.suffix in (".db", ".sqlite"):
            with read_db(file) as db:
                check(db.execute("pragma integrity_check").fetchone() == ("ok",), name)
                if file.name == "labflow.db":
                    check(db.execute("select count(*) from sessions").fetchone() == (0,), "sessions")
                for (table,) in db.execute("select name from sqlite_master where type='table'"):
                    export = ROOT / "records" / file.stem / (table + ".jsonl")
                    rows = [json.loads(s) for s in export.read_text(encoding="utf8").splitlines()]
                    db.row_factory = sqlite3.Row
                    check(table.isidentifier(), table)
                    check(rows == [dict(row) for row in db.execute(f'select * from "{table}"')], table)
    print(f"Verified {len(checksums)} files and SQLite exports")
    with read_db(ROOT / "b02-workflow-agent/data/task-state.db") as db:
        for rid in RUNS:
            tasks = db.execute("select state, artifacts_json from task_run_tasks where run_id=?", (rid,)).fetchall()
            check(len(tasks) == 23 and all(t[0] == "SUCCEEDED" for t in tasks), rid)
            artifacts = [item for _, data in tasks for item in json.loads(data)]
            project = ROOT / "work/deliverables" / rid
            for a in artifacts:
                file = (project / a["path"]).resolve()
                check(file.is_relative_to(project) and digest(file) == a["sha256"], file)
            print(f"{rid}: 23/23 tasks, {len(artifacts)} artifact hashes")
        failures = db.execute(
            "select count(*) from task_attempts where run_id=? and task_id='T23' "
            "and state='BLOCKED' and reason like 'MODEL_API_TIMEOUT:%'", (RUNS[0],)
        ).fetchone()[0]
        check(failures == 2, "T23 timeouts")
    result = json.loads((FINAL / "验收记录.json").read_text(encoding="utf8"))
    reqs = result["requirements"]
    check(result["run_id"] == RUNS[1] and len(reqs) == 7 and
          all(r["method"] == "manual" and r["status"] == "pass" for r in reqs), "acceptance")
    print("2 T23 timeouts preserved, 7/7 requirements manually reviewed")
    automatic = ROOT / "records/automatic"
    before, after = [json.loads((automatic / (rid + ".json")).read_text("utf8")) for rid in RUNS[2:]]
    check(before["checks"]["failed"] == ["REQ-V1-004"] and after["parent"] == before["run_id"], "lineage")
    check(after["result"] == "reviewed" and len(after["automatic"]["passed"]) == 7, "automatic review")
    check(after["issues"][0]["closed"] and sum(t["reused"] for t in after["tasks"]) == 22, "repair")
    check([c["status"] for r in after["requirements"] for c in r["cases"]] == ["pass"]*11, "regression")
    with zipfile.ZipFile(ROOT / "work/deliverables" / RUNS[-1] / "_package/source.zip") as archive:
        for name, expected in after["files"].items():
            check(hashlib.sha256(archive.read(name)).hexdigest() == expected, name)
    print("T23 automatic repair verified, 7/7 requirements, 11/11 checks")


if __name__ == "__main__":
    verify()

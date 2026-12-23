"""Explicit Docker integration checks. Run from b02-workflow-agent with -m tests.live_repair_validation."""
import json
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.repair_job import execute, ROOT, snapshot, version

REPAIR_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "repair"


def create(name, source, **options):
    root=ROOT.parent/"repair-validation"
    target=root/(name+"-"+uuid.uuid4().hex[:8])
    target.mkdir(parents=True)
    profile=json.loads((REPAIR_FIXTURES/"temperature.json").read_bytes())
    profile["image"] = os.environ.get("B06_DOCKER_IMAGE") or profile["image"]
    profile.update(project=target.name,**options)
    cfg=target.with_suffix(".json")
    cfg.write_text(json.dumps(profile,indent=2))
    (target/"server.py").write_text(source)
    (target/"test_api.py").write_bytes((REPAIR_FIXTURES/"temperature/test_api.py").read_bytes())
    return cfg,target


def run():
    source=(REPAIR_FIXTURES/"temperature/server.py").read_text()
    assert "result = fahrenheit(number)" in source
    broken=source.replace("result = fahrenheit(number)","result = farenheit(number)")
    # Distinct function names avoid ambiguous near matches.
    names=["kilometres","altitude","latitudeValue","distanceUnits"]
    chain="".join(f"def {n}(v): return {names[i+1]+'x' if i<3 else 'fahrenheit'}(v)\n" for i,n in enumerate(names))
    cfg,p=create("limit",chain+source.replace("result = fahrenheit(number)","result = kilometresx(number)"))
    before=version(snapshot(p))
    r=execute(cfg)
    print("limit",r["id"],r["status"],r["round"],flush=True)
    assert r["status"]=="FAILED" and r["round"]==3 and version(snapshot(p))==before
    assert sum(e["stage"]=="patch" for e in r["events"])==3
    cfg,p=create("approval",broken,confirm=True)
    r=execute(cfg)
    print("confirm",r["id"],r["status"],flush=True)
    assert r["status"]=="APPROVAL" and version(snapshot(p))==r["base"]
    try:
        execute(cfg,resume=r["id"],approve="invalid")
    except PermissionError:
        pass
    else:
        raise AssertionError("invalid authorization")
    r=execute(cfg,resume=r["id"],approve=r["token"],pause_after=1)
    assert r["status"]=="PAUSED" and version(snapshot(p))==r["base"]
    old=r
    r=execute(cfg,resume=r["id"])
    print("resume",r["id"],r["status"],flush=True)
    assert r["status"]=="PASSED" and r["round"]==1 and r["deadline"]==old["deadline"]
    assert version(snapshot(p))==r["version"]
    cfg,p=create("deadline",source,seconds=2,build=["sleep","10"])
    r=execute(cfg)
    print("deadline",r["id"],r["status"],flush=True)
    assert r["status"]=="FAILED" and version(snapshot(p))==r["base"]
    cfg,p=create("gate",source,expected="incorrect")
    r=execute(cfg)
    print("gate",r["id"],r["status"],flush=True)
    assert r["status"]=="BLOCKED" and any(e.get("passed") is False for e in r["events"])


if __name__=="__main__":
    run()

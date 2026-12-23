import json
import sys
import uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.repair_job import ROOT, execute, snapshot, version, write, OpenAICompatibleClient

REPAIR_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "repair"


def run(name):
    client=OpenAICompatibleClient()
    if not client.enabled():
        raise RuntimeError("configure real model")
    root=ROOT.parent/"repair-validation"
    profile=json.loads((REPAIR_FIXTURES/(name+".json")).read_bytes())
    project=root/("model-"+name+"-"+uuid.uuid4().hex[:8])
    files=snapshot(REPAIR_FIXTURES/name)
    p=profile["editable"][0]
    if name=="temperature":
        files[p]=files[p].replace(b"+ 32",b"- 32")
    else:
        files[p]=files[p].replace(b"1+rate",b"1-rate")
    assert files[p]!=(REPAIR_FIXTURES/name/p).read_bytes()
    write(project,files)
    for k in ["start","test","build"]+ (["install"] if name=="invoice" else []):
        del profile[k]
    profile.update(project=project.name,allow_auto_source=True)
    cfg=project.with_suffix(".json")
    cfg.write_text(json.dumps(profile,indent=2))
    calls=[]
    client.set_model_call_recorder(calls.append)
    job=execute(cfg,model_client=client,allow_model=True)
    (ROOT/job["id"]/"model_calls.json").write_text(json.dumps(calls,indent=2))
    print(name,job["id"],job["status"],job["round"],job["events"][-1]["log"],flush=True)
    events=job["events"]
    assert job["status"]=="PASSED" and job["round"]>0
    assert calls and all(c["status"]=="success" for c in calls)
    assert any(e["stage"]=="test" and e.get("code")==1 for e in events)
    assert any(e["stage"]=="regression" and e["code"]==0 and e["gate"]=="B06" for e in events)
    assert any(e.get("passed") is True for e in events)
    assert version(snapshot(project))==job["version"]!=job["base"]


if __name__=="__main__":
    run(sys.argv[1])

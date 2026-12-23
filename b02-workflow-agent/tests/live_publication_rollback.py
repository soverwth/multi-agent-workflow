import json,os,stat,sys,uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.repair_job import ROOT, execute, snapshot, version, write, OpenAICompatibleClient

REPAIR_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "repair"

if os.name!="nt":
    raise SystemExit("Windows read-only publication fault only")
root=ROOT.parent/"repair-validation"
p=root/("rollback-"+uuid.uuid4().hex[:8])
cfg=json.loads((REPAIR_FIXTURES/"temperature.json").read_bytes())
files=snapshot(REPAIR_FIXTURES/"temperature")
files["server.py"]=files["server.py"].replace(b"def fahrenheit(c):",b"def fahrenheit(c)").replace(b"result = fahrenheit(number)",b"result = fahrenheit(number) + adjustment()")
files["server.py"]=b"from adjust import adjustment\n"+files["server.py"]
files["adjust.py"]=b"def adjustment():\n    return undefined_adjustment\n"
write(p,files)
cfg.update(project=p.name,editable=["server.py","adjust.py"],allow_auto_source=True)
path=p.with_suffix(".json")
path.write_text(json.dumps(cfg))
client=OpenAICompatibleClient()
calls=[]
client.set_model_call_recorder(calls.append)
target=p/"adjust.py"
target.chmod(stat.S_IREAD)
try:
    job=execute(path,allow_model=True,model_client=client)
finally:
    target.chmod(stat.S_IREAD|stat.S_IWRITE)
(ROOT/job["id"]/"model_calls.json").write_text(json.dumps(calls,indent=2))
print(job["id"],job["status"],job["events"][-1]["log"])
assert job["status"]=="BLOCKED" and "adjust.py" in job["events"][-1]["log"]
assert any(e["stage"]=="publish" and e["paths"]==cfg["editable"] for e in job["events"])
assert snapshot(p)==files
print("original files byte-identical",version(files))

"""Runner-only cross-stack end-to-end verification with persistent outputs."""
import json
import sys
import threading
import urllib.request
import uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.llm import LLMConfig
from backend.app import RequestHandler, B02HTTPServer, ApplicationService
from backend.repair_job import ROOT, RepairState, snapshot, version, digest, write

REPAIR_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "repair"


def exercise(service,name):
    validation=ROOT.parent/"repair-validation"
    profile=json.loads((REPAIR_FIXTURES/(name+".json")).read_bytes())
    project=validation/(name+"-workflow-"+uuid.uuid4().hex[:8])
    files=snapshot(REPAIR_FIXTURES/name)
    source=profile["editable"][0]
    original=files[source]
    if name=="temperature":
        files[source]=original.replace(b"def fahrenheit(c):",b"def fahrenheit(c)").replace(
            b"result = fahrenheit(number)",b"result = fahrenheiit(number) if number == 0 else fahrenheit(number)")
    else:
        files[source]=original.replace(b"require('rates')",b"require('ratess')").replace(
            b"calculate(amount)",b"calculatte(amount)")
    if name=="invoice":
        files[source]=files[source].replace(b"1+rate",b"1-rate")
        files["rate.test.js"]=b"""const test=require('node:test')
const assert=require('node:assert/strict')
const fs=require('node:fs')
const {execFileSync}=require('node:child_process')
test('use configured rates instead of a fixed multiplier',()=>{
  const dir=fs.mkdtempSync('/tmp/rate-')
  fs.mkdirSync(dir+'/node_modules/rates',{recursive:true})
  fs.writeFileSync(dir+'/node_modules/rates/index.js','module.exports=0.25')
  const logic=fs.readFileSync('app.js','utf8').split('http.createServer')[0]
  fs.writeFileSync(dir+'/check.js',logic+';console.log(calculate(100))')
  assert.equal(execFileSync(process.execPath,[dir+'/check.js']).toString().trim(),'125')
})
"""
    assert files[source]!=original
    write(project,files)
    api=service.task_api
    orch=api.orchestrator
    plan_version="PLAN-"+project.name
    ids={"regression":"test","contract":"accept"}
    task=dict(role_id="AgentIntegrationAgent",block_id="B04",task_id="T01",project_id=project.name,
              req_refs=["HTTP"],design_refs=["API"],spec_version="S1",contract_version="C1",
              goal="Restore project and verify HTTP response",inputs=[source],outputs=[source],
              depends_on=[],capability="BE-01",write_scope=[source],acceptance=[profile["expected"]],
              required_test_ids=list(ids),priority="P0",timeout=900,retry_budget=3,escalation_target="B02")
    plan=dict(project_id=project.name,spec_version="S1",contract_version="C1",plan_version=plan_version,
              required_requirements=["HTTP"],tasks=[task],topological_order=["T01"],
              input_snapshot=dict(spec_sha256=version(files),contract_sha256=digest(json.dumps(profile).encode())))
    orch.load_plan(plan)
    run_id="TASK-RUN-"+uuid.uuid4().hex[:8].upper()
    orch.create_run(plan_version,run_id=run_id,execution_mode="runner")
    target=ROOT.parent/"repair-bindings"/run_id/"T01.json"
    target.parent.mkdir(parents=True)
    for key in ("start","build","test"):
        del profile[key]
    if name=="invoice":
        del profile["install"]
    profile.update(allow_model=True,allow_auto_source=True,project=str(project),plan_version=plan_version,case_ids=ids)
    target.write_text(json.dumps(profile,indent=2))
    orch.step(run_id)
    record=api.store.get_task_state(run_id,"T01")
    job=RepairState(ROOT).bound(run_id+"/T01")
    print(run_id,job["id"],job["status"],job["round"],record["state"],flush=True)
    calls=api.observation.list_model_calls(job["id"])
    (ROOT/job["id"]/"model_calls.json").write_text(json.dumps(calls,indent=2))
    assert calls and all(c["status"]=="success" for c in calls)
    assert job["status"]=="PASSED" and 1<=job["round"]<=3,job["events"][-1]
    assert any(e.get("gate")=="B06" and e["stage"]=="regression" and e["code"]==0 for e in job["events"])
    assert api.store.get_run(run_id)["status"]=="SUCCEEDED",str(record)[-1800:]
    assert record["result"]["simulated"] is False
    assert version(snapshot(project))==job["version"]
    assert any(e.get("passed") is True for e in job["events"])
    assert all(snapshot(project)[p]==files[p] for p in files if p!=source)
    return job["id"]


if __name__=="__main__":
    data=ROOT.parent/"repair-integration"
    (data/"data").mkdir(exist_ok=True,parents=True)
    RequestHandler.service=ApplicationService(data,execution_mode="runner", llm_config=LLMConfig.from_env(),
        frontend_root=ROOT.parents[1]/"frontend"/"dist")
    ids=[exercise(RequestHandler.service,n) for n in sys.argv[1:] or ["temperature","invoice"]]
    with B02HTTPServer(("127.0.0.1",0),RequestHandler) as server:
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            base=f"http://127.0.0.1:{server.server_port}"
            assert b"<html" in urllib.request.urlopen(base).read()
            jobs=json.load(urllib.request.urlopen(base+"/api/repairs"))["jobs"]
            assert set(ids)<={j["id"] for j in jobs}
            assert all("token" not in j and "pending" not in j for j in jobs)
            print("HTTP verified",ids)
        finally:
            server.shutdown()

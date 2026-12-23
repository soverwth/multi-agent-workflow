"""Real JSON contract fault, independently detected by a clean B06 rebuild."""
import json
import sys
import uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.repair_job import ROOT, execute, snapshot, version, write

REPAIR_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "repair"


if __name__=="__main__":
    root=ROOT.parent/"repair-validation"
    project=root/("invoice-api-"+uuid.uuid4().hex[:8])
    files=snapshot(REPAIR_FIXTURES/"invoice")
    src=files["app.js"].decode()
    route="""if (req.url.startsWith('/summary?')) {
    res.setHeader('Content-Type','application/json')
    return res.end(JSON.stringify({totla:calculate(amount)}))
  }
  """
    assert "res.end(String(" in src
    files["app.js"]=src.replace("res.end(String(",route+"res.end(String(").encode()
    write(project,files)
    profile=json.loads((REPAIR_FIXTURES/"invoice.json").read_bytes())
    profile["project"]=project.name
    profile["accept"][-1]=profile["accept"][-1].replace("/?v=20","/summary?v=15")
    profile["expected"]='{"total":18}'
    path=project.with_suffix(".json")
    path.write_text(json.dumps(profile,indent=2))
    job=execute(path)
    print(job["id"],job["status"],job["round"])
    assert job["status"]=="PASSED" and job["round"]==1,job["events"][-1]
    assert [e["passed"] for e in job["events"] if e["stage"]=="verdict"]==[False,True]
    assert [e["code"] for e in job["events"] if e["stage"]=="test"]==[0,0]
    assert version(snapshot(project))==job["version"]
    assert snapshot(project)["invoice.test.js"]==files["invoice.test.js"]

"""Kill only the test worker started here and resume its journal in a fresh process."""
import json
import subprocess
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from live_repair_validation import create
from backend.repair_job import ROOT, RepairState, snapshot, version

REPAIR_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "repair"


if __name__=="__main__":
    src=(REPAIR_FIXTURES/"temperature/server.py").read_text()
    config,project=create("restart",src.replace("result = fahrenheit(number)","result = farenheit(number)"))
    base=version(snapshot(project))
    cmd=[sys.executable,"-B","-m","backend.repair_job",str(config)]
    state=RepairState(ROOT)
    worker=subprocess.Popen(cmd)
    try:
        for _ in range(1200):
            current=next((j for j in state.recent() if j["project"]==str(project)),None)
            if current and current["round"]==1 and current["events"][-1]["stage"]=="upload":
                break
            if worker.poll() is not None:
                raise RuntimeError("worker finished before interruption")
            time.sleep(.05)
        else:
            raise TimeoutError("no checkpoint")
    finally:
        if worker.poll() is None:
            worker.terminate()
            worker.wait(timeout=10)
    assert version(snapshot(project))==base
    subprocess.run([*cmd,"--resume",current["id"]],check=True,timeout=180)
    done=state.read(current["id"])
    assert done["status"]=="PASSED" and done["deadline"]==current["deadline"]
    assert done["round"]==1 and sum(e["stage"]=="patch" for e in done["events"])==1
    assert any(e["stage"]=="reap" and e["code"]==0 for e in done["events"])
    assert version(snapshot(project))==done["version"]
    print("restart verified",done["id"])

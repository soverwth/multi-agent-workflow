"""Live EXEC acceptance. Requires Docker Desktop and a pinned Python image."""
import json
import os
import sys
import time
import threading
import urllib.request
import urllib.error
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend import exec_policy as policy
from backend.repair_job import execute,ROOT,RepairState,snapshot,version

REPAIR_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "repair"
from backend.app import RequestHandler,ApplicationService,B02HTTPServer
from multiagent_quality.runner import run_case,ContractError
from live_repair_validation import create


@pytest.mark.parametrize("msg,stage,send,action",[
    ("syntax","build",None,"repair"),("import","runtime",None,"repair"),
    ("assertion","test",None,"repair"),("dependency","dependency",None,"wait"),
    ("quota","model",None,"pause"),("Docker unavailable","start",None,"pause"),
    ("outside scope","patch",None,"confirm"),("timeout","model","unknown","reconcile"),
    ("connect","model","unsent","retry")])
def test_classification(msg,stage,send,action):
    f=policy.classify(msg,stage,"evidence",send)
    assert f["action"]==action and f["stage"]==stage and f["evidence_ref"]=="evidence"


def test_repeated_patch_after_unrelated_change():
    a=policy.patch_id({"x":b"one\nbad"},{"x":"one\ngood"})
    b=policy.patch_id({"x":b"other\none\nbad"},{"x":"other\none\ngood"})
    assert a==b and a!=policy.patch_id({"y":b"bad"},{"y":"good"})


def test_sqlite_authorization(tmp_path):
    db=RepairState(tmp_path)
    j=dict(id="test",project="a",binding="run/task",version="v1",base="base",profile="plan",
           round=1,rev=0,events=[],pending={"files":{"a":"b"}},deadline=time.time()+300)
    policy.request(j)
    db.save(j)
    stale=db.read("test")
    for field in ("binding","profile","version","pending","project","base","round","expires"):
        changed=dict(j)
        changed[field]="changed"
        with pytest.raises(PermissionError):
            policy.decide(changed,j["token"],"approved",db.save)
    token=j["token"]
    policy.decide(j,token,"approved",db.save)
    with pytest.raises(RuntimeError):
        policy.decide(stale,token,"approved",db.save)
    assert len(RepairState(tmp_path).read("test")["events"])==1


@pytest.mark.parametrize("choice",["expired","rejected"])
def test_terminal_decision(tmp_path,choice):
    db=RepairState(tmp_path)
    j=dict(id="test",round=0,version="v",rev=0,events=[],deadline=time.time()+(-1 if choice=="expired" else 100))
    policy.request(j)
    db.save(j)
    if choice=="expired":
        with pytest.raises(PermissionError):
            policy.decide(j,j["token"],"approved",db.save)
    else:
        policy.decide(j,j["token"],choice,db.save)
    saved=db.read("test")
    assert saved["status"]=="BLOCKED" and saved["decision"]==choice and "token" not in saved


def test_no_host_fallback(tmp_path):
    before=dict(os.environ)
    try:
        for key in ("B06_DOCKER_IMAGE","B04_TEST_DOCKER_IMAGE"):
            os.environ.pop(key,None)
        with pytest.raises(ContractError):
            run_case(["python","-c","open('marker','w').close()"],cwd=tmp_path,log_file=tmp_path/"log",timeout_seconds=4)
        assert not (tmp_path/"marker").exists()
    finally:
        for k in ("B06_DOCKER_IMAGE","B04_TEST_DOCKER_IMAGE"):
            if k in before:os.environ[k]=before[k]


def test_generated_script_in_container(tmp_path):
    (tmp_path/"generated.py").write_text("import os; assert os.getuid()==10001; assert os.path.isfile('/.dockerenv'); open('marker','w').close(); print(os.getcwd())")
    result=run_case([sys.executable,"generated.py"],cwd=tmp_path,log_file=tmp_path/"log",timeout_seconds=15)
    assert result["exit_code"]==0 and not (tmp_path/"marker").exists()
    assert (tmp_path/"log").read_text().strip()=="/job"


def test_http_sqlite_and_one_time_approval(tmp_path):
    src=(REPAIR_FIXTURES/"temperature/server.py").read_text()
    src=src.replace("class Handler",'''import sqlite3
db=sqlite3.connect("/tmp/real.sqlite")
db.execute("CREATE TABLE readings (value REAL)")
class Handler''').replace("result = fahrenheit(number)",'''db.execute("INSERT INTO readings VALUES (?)",(number,))
        db.commit()
        stored=db.execute("SELECT value FROM readings ORDER BY rowid DESC LIMIT 1").fetchone()[0]
        result = farenheit(stored)''')
    cfg,p=create("exec-db",src,confirm=True)
    job=execute(cfg)
    assert job["status"]=="APPROVAL" and version(snapshot(p))==job["base"]
    (tmp_path/"data").mkdir()
    RequestHandler.service=ApplicationService(tmp_path,execution_mode="runner")
    with B02HTTPServer(("127.0.0.1",0),RequestHandler) as http:
        threading.Thread(target=http.serve_forever,daemon=True).start()
        try:
            base=f"http://127.0.0.1:{http.server_port}"
            def submit(op):
                data=dict(choice="approve",operation=op,id=job["id"],token=job["token"])
                req=urllib.request.Request(base+"/api/repairs/decision",json.dumps(data).encode(),{"Origin":base,"Content-Type":"application/json"})
                try:
                    with urllib.request.urlopen(req,timeout=120) as response:
                        return response.status
                except urllib.error.HTTPError as e:
                    return e.code
            assert submit("wrong")==409
            assert submit(job["operation"])==200
            assert submit(job["operation"])==409
            saved=RepairState(ROOT).read(job["id"])
            print(saved["id"])
            assert saved["status"]=="PASSED" and saved["round"]==1
            assert sum(e["stage"]=="publish" for e in saved["events"])==1
            assert any(e.get("gate")=="B06" and e["stage"]=="regression" and e["code"]==0 for e in saved["events"])
            assert version(snapshot(p))==saved["version"]
        finally:
            http.shutdown()

def test_real_connection_refused_is_unsent():
    import socket
    from backend.llm import OpenAICompatibleClient
    from backend.errors import AgentExecutionError
    with socket.socket() as closed:
        closed.bind(("127.0.0.1",0))
        client=OpenAICompatibleClient()
        client.configure(base_url="http://127.0.0.1:%d/v1"%closed.getsockname()[1],api_key="local-only",enabled=True,model="unreachable")
        with pytest.raises(AgentExecutionError) as caught:
            client.complete_json(system="network check",user="probe")
        assert caught.value.send_state=="unsent"


def test_ambiguous_connection_loss_does_not_resend():
    """Accept the real TCP connection, then drop it after receiving request bytes."""
    import socket
    from backend.llm import OpenAICompatibleClient
    src=(REPAIR_FIXTURES/"temperature/server.py").read_text()
    cfg,p=create("exec-network",src.replace("def fahrenheit(c):","def fahrenheit(c)"))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1",0))
        listener.listen()
        listener.settimeout(45)
        received=[]
        def interrupt():
            peer,_=listener.accept()
            with peer:
                received.append(len(peer.recv(4096)))
        worker=threading.Thread(target=interrupt,daemon=True)
        worker.start()
        client=OpenAICompatibleClient()
        client.configure(base_url="http://127.0.0.1:%d/v1"%listener.getsockname()[1],
                         model="connection-loss",api_key="loopback-only",enabled=True,timeout_seconds=5)
        binding="network/"+p.name
        job=execute(cfg,allow_model=True,model_client=client,binding=binding)
        worker.join(5)
        assert received and received[0]>0
        print(job["id"])
        assert job["status"]=="BLOCKED" and job["fault"]["action"]=="reconcile"
        assert job["calls"]==1
        again=execute(cfg,allow_model=True,model_client=client,binding=binding)
        assert again["rev"]==job["rev"] and again["id"]==job["id"]
        with pytest.raises(PermissionError):
            execute(cfg,allow_model=True,model_client=client,resume=job["id"])
        assert version(snapshot(p))==job["base"]
        listener.settimeout(.25)
        with pytest.raises(socket.timeout):
            listener.accept()


def test_concurrent_evidence_export(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import backend.repair_report as report
    # Never depend on a previous user's project or export real local history in a test.
    ROOT = tmp_path / "evidence"
    monkeypatch.setattr(report, "ROOT", ROOT)
    db = RepairState(ROOT)
    job = dict(id="test-job", rev=0, project="fixture", status="PASSED", round=1,
               events=[dict(stage="verdict", at=1, passed=True)], base="v1", version="v2",
               token="private", pending={"diff": "private"})
    (ROOT / job["id"]).mkdir()
    db.save(job)
    file=ROOT/job["id"]/("evidence-"+str(job["rev"])+".json")
    with ThreadPoolExecutor(3) as pool:
        futures=[pool.submit(report.export) for _ in range(3)]
        for f in futures:
            f.result()
    assert json.loads(file.read_bytes())=={k:v for k,v in job.items() if k not in ("pending","token")}

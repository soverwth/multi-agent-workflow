"""Run with python -m backend.repair_job OPERATOR_PROFILE [--resume ID]."""
import argparse
import difflib
import json
import os
import re
import time
import uuid
from pathlib import Path
from .task_api import _ensure_blocks_on_path, REPO_ROOT
from . import exec_policy as policy
from .llm import OpenAICompatibleClient

_ensure_blocks_on_path()
from b03_implementation.repair_state import RepairState
from b04.repair_model import detect, infer
from b04.repair import snapshot, version, digest, diagnose, pipeline, clean, recover_container
from multiagent_quality.repair_gate import verify

ROOT = REPO_ROOT/"work"/"repairs"


def write(root, files):
    for path,data in files.items():
        dst = root/path
        dst.parent.mkdir(exist_ok=True,parents=True)
        tmp = dst.with_name(".wf-"+uuid.uuid4().hex)
        stream=tmp.open("xb")
        try:
            with stream:
                stream.write(data)
            os.replace(tmp,dst)
        finally:
            tmp.unlink(missing_ok=True)


def execute(config, **kwargs):
    # OS lock is released automatically when the worker exits.
    ROOT.mkdir(parents=True,exist_ok=True)
    project=(config.parent/json.loads(config.read_bytes())["project"]).resolve(strict=True)
    with (ROOT/(digest(os.path.normcase(str(project)).encode())+".lock")).open("a+b") as lock:
        if os.name=="nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        return _execute(config,**kwargs)


def _execute(config, resume=None, approve=None, allow_model=False, pause_after=None, binding=None, limits=None, model_client=None, reject=None):
    store = RepairState(ROOT)
    raw = config.read_bytes()
    spec = json.loads(raw)
    project = (config.parent/spec["project"]).resolve(strict=True)
    if project in config.resolve().parents or project in ROOT.parents or project==ROOT:
        raise ValueError("use a separate operator profile and project directory")
    seconds,rounds=limits or (900,3)
    paths = spec["editable"]
    if any(re.search(r"(?i)(^|[/_.-])(tests?|spec|acceptance|fixtures?)([/_.-]|$)",p) for p in paths):
        raise ValueError("test files are protected")
    if binding:
        previous=store.bound(binding)
        if previous:
            if previous["profile"]!=digest(raw) or previous["project"]!=str(project):
                raise ValueError("binding changed")
            if previous.get("in_flight"):
                return previous
            if previous.get("decision") in ("expired","rejected") or previous["status"] in ("FAILED","PASSED","APPROVAL"):
                return previous
            resume=previous["id"]
    if reject and (approve or not resume):
        raise PermissionError("invalid decision")
    if approve and (not resume or store.read(resume)["status"]!="APPROVAL"):
        raise PermissionError("unexpected approval")
    if resume:
        job = store.read(resume)
        if job.get("model_required") and not approve and not reject and not allow_model:
            raise PermissionError("resume with model authorization required")
        if job["profile"]!=digest(raw) or job["project"]!=str(project) or job["status"] in ("PASSED","FAILED"):
            raise ValueError("profile or state mismatch")
        if job.get("in_flight"):
            # Do not replay an uncertain remote call. Check the durable response before continuing.
            last=next((e for e in reversed(job["events"]) if e["stage"] in ("model_dispatch","model")),None)
            if last and last["stage"]=="model" and last.get("status")=="response":
                raise PermissionError("response recorded; review journal before recovery")
            raise PermissionError("unknown call outcome; reconcile before retry")
        if job.get("decision") in ("expired","rejected"):
            raise PermissionError("blocked pending reconciliation or new authorization")
        if job["status"]=="APPROVAL":
            if version(snapshot(project))!=job["base"]:
                raise PermissionError("source changed since approval")
            policy.decide(job,approve or reject,"rejected" if reject else "approved",store.save)
            if reject:
                return job
        elif reject:
            raise PermissionError("no pending action")
        job.pop("token",None)
        if not approve:
            job.pop("pending",None)
        folder = ROOT/job["id"]
        original = snapshot(folder/"base")
        files = snapshot(folder/str(job["round"]))
        if version(original)!=job["base"] or version(files)!=job["version"]:
            raise ValueError("snapshot changed")
    else:
        original = files = snapshot(project)
        if not paths or not set(paths)<=files.keys():
            raise ValueError("invalid editable scope")
        job = dict(model_required=allow_model,config_path=str(config.resolve()),binding=binding,id=uuid.uuid4().hex,project=str(project),profile=digest(raw),rev=0,
                   base=version(files),version=version(files),status="NEW",round=0,
                   max_rounds=max(0,min(3,rounds)),deadline=time.time()+max(1,min(900,seconds,int(spec.get("seconds",900)))),events=[])
        folder = ROOT/job["id"]
        write(folder/"base",files)
        write(folder/"0",files)
    def event(item):
        job["events"].append(dict(item,at=time.time(),round=job["round"],version=job["version"]))
        store.save(job)
    def stop(status,reason):
        job["status"]=status
        if status in ("BLOCKED","FAILED","APPROVAL"):
            if status=="APPROVAL":
                reason="approval: "+reason
            job["fault"]=policy.classify(reason,job["events"][-1]["stage"],job["id"],"unknown" if job.get("in_flight") else None)
        event(dict(stage=status,log=reason,fault=job.get("fault"),remaining=job.get("max_rounds",3)-job["round"]))
        return job
    def check():
        if time.time()>=job["deadline"]:
            raise TimeoutError("repair deadline exhausted")
    publishing = job["status"]=="PUBLISHING"
    job["status"]="PUBLISHING" if publishing else "RUNNING"
    event(dict(stage="resume" if resume else "begin"))
    client = model_client if allow_model and model_client is not None else OpenAICompatibleClient()
    try:
        spec=detect(original,spec)
        event(dict(stage='discovery',log=json.dumps({k:spec[k] for k in ('stack','install','build','start','test')})))
        if resume:
            recover_container(job["events"],event)
        if publishing:
            current = snapshot(project)
            if any(current.get(p) not in (original[p],files[p]) for p in original):
                return stop("BLOCKED","concurrent edit")
            write(project,{p:original[p] for p in paths if current[p]!=original[p]})
        if version(snapshot(project))!=job["base"]:
            return stop("BLOCKED","source changed")
        job["status"]="RUNNING"
        while True:
            check()
            failure = pipeline(spec,files,job["deadline"],event)
            if not failure["code"]:
                failure = verify(spec,files,original,job["deadline"],event)
            check()
            if not failure:
                if version(snapshot(project))!=job["base"]:
                    return stop("BLOCKED","concurrent edit")
                changes = {p:files[p] for p in paths if original[p]!=files[p]}
                job["status"]="PUBLISHING"
                event(dict(stage="publish",paths=list(changes)))
                try:
                    for p,data in changes.items():
                        check()
                        if (project/p).read_bytes()!=original[p]:
                            raise ValueError("concurrent edit")
                        write(project,{p:data})
                    check()
                    if version(snapshot(project))!=version(files):
                        raise ValueError("publication mismatch")
                    return stop("PASSED","verified")
                except BaseException:
                    write(project,{p:original[p] for p in changes if (project/p).read_bytes()==changes[p]})
                    raise
            job["fault"]=policy.classify(failure["log"],failure["stage"],job["id"]+"/"+str(job["round"]))
            event(dict(stage="fault",fault=job["fault"],remaining=job.get("max_rounds",3)-job["round"]))
            if job.get("requires_reauth") and not allow_model:
                return stop("BLOCKED","model authorization required")
            if job["round"]>=job.get("max_rounds",3):
                return stop("FAILED",f"{job['round']} repairs exhausted; baseline retained")
            history = [e["cause"] for e in job["events"] if "cause" in e]
            if not allow_model:
                client.configure(enabled=False)
            if client.enabled() and time.time()+client.config.timeout_seconds+2>=job["deadline"]:
                raise TimeoutError("insufficient model budget")
            proposal=job.pop("pending",None)
            if proposal is None and allow_model:
                if not client.enabled():
                    return stop("BLOCKED","MODEL_DISABLED")
                if job.get("calls",0)>=3:
                    return stop("FAILED","model budget exhausted")
                job["calls"]=job.get("calls",0)+1
                job["in_flight"]=uuid.uuid4().hex
                event(dict(stage="model_dispatch",request_id=job["in_flight"]))
                try:
                    proposal=infer(client,job,files,paths,failure,event)
                except Exception as exc:
                    if getattr(exc,"send_state",None)=="unsent":
                        job.pop("in_flight",None)
                        event(dict(stage="not_sent",fault=policy.classify(str(exc),"model",job["id"],"unsent")))
                        if job["calls"]<3:
                            continue
                        return stop("FAILED","model budget exhausted")
                    if getattr(exc,"send_state",None)!="unknown" and (isinstance(exc,(ValueError,KeyError,PermissionError)) or "HTTP " in str(exc)):
                        job.pop("in_flight",None)
                    raise
                job.pop("in_flight")
            elif proposal is None:
                proposal=diagnose(files,paths,failure,client,history)
            check()
            edits = proposal.get("files",{})
            if not set(edits)<=set(paths):
                return stop("BLOCKED","outside approved profile; review new scope")
            sensitive = any(Path(p).name in ("package.json","pyproject.toml","requirements.txt","Dockerfile")
                            or "lock" in Path(p).name for p in edits)
            sensitive = sensitive or any(re.search(
                r"(?i)\b(drop\s+(table|database)|truncate\s+table|delete\s+from|rmtree|unlink|chmod|grant|sudo|requests\.(get|post)|urlopen|fetch|socket\.connect)\b",line)
                for p,v in edits.items() for line in set(v.splitlines())-set(files[p].decode().splitlines()))
            if (proposal.get("approval") or sensitive or spec.get("confirm") or
                    (not proposal.get("rule") and not spec.get("allow_auto_source"))) and not approve:
                job["pending"]=proposal
                policy.request(job)
                job["status"]="APPROVAL"
                event(dict(stage="proposal",cause=clean(proposal.get("cause","")),plan=clean(proposal.get("plan","")),
                           diff=clean("".join("".join(difflib.unified_diff(files[p].decode().splitlines(True),v.splitlines(True),p,p)) for p,v in edits.items()))))
                return stop("APPROVAL",clean(str(proposal.get("approval") or "需确认此版本的修改")))
            if approve and time.time()>=job["expires"]:
                job["decision"]="expired"
                return stop("BLOCKED","approval expired")
            if approve and job.get("model_required") and not allow_model:
                job["requires_reauth"]=True
            approve=None
            updated = dict(files)
            diff = ""
            for p,text in edits.items():
                updated[p]=text.encode()
                diff+="".join(difflib.unified_diff(files[p].decode().splitlines(True),text.splitlines(True),p,p))
            patch=policy.patch_id(files,edits)
            if any(e.get("patch_id")==patch for e in job["events"]):
                return stop("FAILED","repeated patch")
            if not diff or version(updated) in {e["version"] for e in job["events"]}:
                return stop("FAILED","no effective change or repeated candidate")
            write(folder/str(job["round"]+1),updated)
            job["round"]+=1
            files=updated
            job["version"]=version(files)
            event(dict(stage="patch",patch_id=patch,cause=clean(proposal["cause"]),plan=clean(proposal["plan"]),diff=clean(diff)))
            if pause_after==job["round"]:
                return stop("PAUSED","checkpoint")
    except TimeoutError as err:
        return stop("FAILED",str(err))
    except Exception as err:
        if time.time()>=job["deadline"]:
            return stop("FAILED","deadline: "+clean(str(err)))
        return stop("BLOCKED",clean(str(err)))


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("config",type=Path)
    ap.add_argument("--resume")
    ap.add_argument("--pause-after",type=int)
    ap.add_argument("--approve")
    ap.add_argument("--reject")
    ap.add_argument("--allow-model",action="store_true")
    args=ap.parse_args()
    if args.resume and not args.approve and not args.reject:
        saved=RepairState(ROOT).read(args.resume)
        if saved["status"]=="APPROVAL":
            print(saved["project"],saved["version"],saved["events"][-2].get("diff",""),sep="\n")
            print("Review exact diff before --approve",saved["token"])
            raise SystemExit(2)
    result=execute(**vars(args))
    print(result["id"],result["status"],result["round"],result["events"][-1]["log"],result.get("token",""))
    raise SystemExit(0 if result["status"]=="PASSED" else 1)

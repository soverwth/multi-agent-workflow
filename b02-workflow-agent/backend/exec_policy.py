"""Repair decisions are bound to durable job inputs, never model claims."""
import hashlib
import json
import time
import secrets


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def classify(reason,stage,ref,send=None):
    msg=str(reason).lower()
    category,code,action="execution","UNKNOWN","inspect"
    if send=="unknown" or any(x in msg for x in ("read timed out","timeout after send","结果未知")):
        category,code,action="network","RESULT_UNKNOWN","reconcile"
    elif send=="unsent":
        category,code,action="network","NOT_SENT","retry"
    elif msg.startswith("model_truncated:"):
        category,code,action="source","OUTPUT_TRUNCATED","retry"
    elif any(x in msg for x in ("quota","429","额度","budget","exhausted")):
        category,code,action="budget","LIMIT","pause"
    elif any(x in msg for x in ("permission","approval","scope","不可逆","需求变更","授权")):
        category,code,action="permission","APPROVAL_REQUIRED","confirm"
    elif any(x in msg for x in ("docker","model_disabled","environment","unavailable")):
        category,code,action="environment","UNAVAILABLE","pause"
    elif stage=="dependency":
        category,code,action="dependency","WAIT_UPSTREAM","wait"
    elif stage in ("test","regression","accept") or "checks_failed" in msg:
        category,code,action="test","CHECK_FAILED","repair"
    elif stage in ("install","build","runtime","health","start") or any(x in msg for x in ("syntax","import","语法","module","配置")):
        category,code,action="source","PROJECT_ERROR","repair"
    return dict(category=category,code=code,stage=stage,evidence_ref=ref,
                recoverable=action in ("retry","repair"),action=action)


def operation(job):
    return fingerprint([job.get(k) for k in ("id","project","binding","profile","base","version","round","pending","expires")])


def request(job):
    job["expires"]=min(job["deadline"],time.time()+300)
    job["token"]=secrets.token_hex(24)
    job["operation"]=operation(job)
    job["decision"]="pending"


def decide(job,token,choice,save):
    if job.get("decision")!="pending" or not token or not secrets.compare_digest(job["token"],token):
        raise PermissionError("invalid or consumed authorization")
    if operation(job)!=job["operation"]:
        raise PermissionError("operation changed")
    if time.time()>=min(job["deadline"],job["expires"]):
        choice="expired"
    job.pop("token")
    job["decision"]=choice
    job["status"]="RUNNING" if choice=="approved" else "BLOCKED"
    job["events"].append(dict(stage=choice,at=time.time(),version=job["version"],round=job["round"],operation=job["operation"]))
    save(job)
    if choice=="expired":
        raise PermissionError(choice)


def patch_id(files,edits):
    import difflib
    parts=[]
    for path,new in sorted(edits.items()):
        old=files[path].decode().splitlines()
        after=new.splitlines()
        for tag,i,j,k,l in difflib.SequenceMatcher(None,old,after,autojunk=False).get_opcodes():
            if tag!="equal":
                parts.append([path,old[i:j],after[k:l]])
    return fingerprint(parts)

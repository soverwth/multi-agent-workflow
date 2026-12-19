"""Rebuild from bytes in a new container, verify an operator-owned oracle."""
from b04.repair import pipeline, version


def verify(profile, files, original, deadline, emit):
    if set(files)!=set(original) or any(files[p]!=original[p] for p in original if p not in profile["editable"]):
        raise ValueError("protected input changed")
    stages={}
    def record(item):
        stages[item["stage"]]=item
        emit(dict(item,gate="B06"))
    result = pipeline(profile, files, deadline, record, acceptance=True)
    if result["stage"]=="accept" and any(stages.get(k,{}).get("code")!=0 for k in ("install","build","start","health","regression","integrity","cleanup")):
        raise RuntimeError("incomplete independent evidence")
    ok = result["stage"]=="accept" and result["code"]==0 and bool(profile["expected"]) and (
        result["log"].strip()==profile["expected"])
    emit(dict(stage="verdict",passed=ok,version=version(files),expected=profile["expected"]))
    if not ok:
        return dict(result,actual=result["log"],expected=profile["expected"],log=result["log"]+"\nExpected: "+profile["expected"])

from drive import *
import hashlib,os,shutil,subprocess as sp,secrets
project=out.parents[2]
sys.path.insert(0,str(project/'work/local-preview'))
import preview_docker
assert preview_docker.connect()
sys.path.insert(0,str(project/'b02-workflow-agent'))
from backend.task_api import TaskApi
from backend.repair_job import ROOT,snapshot,version,detect,pipeline,verify
from backend.llm import OpenAICompatibleClient
from backend.delivery import build_manifest
from b04.gateway_runner import assert_in_scope
from b04.evidence_bridge import build_evidence
from b03_implementation.repair_state import RepairState
rid=(out/'task.txt').read_text()
path='task-runs/'+rid
r=api(path)['run'];t=r['tasks'][-1]
assert rid=='TASK-RUN-0AAFEA66FB0D' and t['task_id']=='T23' and r['completed']==22
folder=ROOT.parent/'repair-bindings'/rid
root=ROOT.parent/'deliverables'/rid
v=out/'V1'
files=snapshot(v)
assert all(assert_in_scope(p,t['write_scope']) for p in files)
assert not set(files).intersection(snapshot(root))
build_manifest(v,run_id=rid)
test=['python','-B','backend/test_api.py']
health=["python","-c","import urllib.request as u;print(u.urlopen('http://127.0.0.1:8090/api/health').read().decode())"]
expected='{"status": "ok", "service": "LabFlow"}'
check=['python','-c',"""from pathlib import Path
import ast
for p in ['backend/app.py','backend/availability.py','backend/test_api.py']:
 ast.parse(Path(p).read_text('utf-8-sig'))
for p in ['README.md','frontend/index.html','frontend/ui.js','frontend/ui.css']:
 assert Path(p).stat().st_size>120
assert 'backend/app.py' in Path('README.md').read_text('utf-8-sig')
print('LabFlow delivery and startup instructions verified')
"""]
cases={'TC-DELIVERY-01':check,'TC-FULL-STACK-01':test,'TC-WEB-PREVIEW-01':test+['Web.test_08_frontend']}
assert set(t['required_test_ids'])==set(cases)
suite={'cases':[dict(test_id=i,command=cmd,timeout_seconds=90) for i,cmd in cases.items()]}
profile=dict(project=str(root),plan_version=r['plan_version'],image=os.environ['B06_DOCKER_IMAGE'],
 editable=['backend/app.py'],delivery_files=sorted(files),require_signed_evidence=True,
 case_ids={i:'test' for i in cases},install=['python','-m','pip','check'],build=['python','-m','compileall','-q','backend'],
 start=['python','-B','-c',"import os,runpy,sys,secrets;os.environ['LABFLOW_DEMO_CODE']=secrets.token_hex(12);sys.path.insert(0,'backend');sys.argv=['backend/app.py','--port','8090','--db','/tmp/lab.db'];runpy.run_path('backend/app.py',run_name='__main__')"],
 test=test,health=health,accept=health,expected=expected)
def dump(p,d):p.write_text(json.dumps(d,ensure_ascii=False,indent=2),'utf8')
os.environ['B06_EVIDENCE_KEY']=secrets.token_hex(32)
if 'preflight' in sys.argv:
 combined={**snapshot(root),**files}
 def record(e):
  if e.get('code') or e['stage'] in ('verdict','test','regression','accept'):log(e['stage'],e.get('code'),str(e.get('log') or e.get('passed'))[-450:])
 spec=detect(combined,profile)
 fail=verify(spec,combined,combined,time.time()+240,record)
 assert not fail,str(fail)[:120]
 dump(out/'preflight.json',dict(manifest=version(combined),profile=profile,suite=suite))
 log('preflight passed');sys.exit()
assert 'publish' in sys.argv
pre=json.loads((out/'preflight.json').read_text('utf8'))
assert pre==dict(manifest=version({**snapshot(root),**files}),profile=profile,suite=suite)
assert t['state']=='READY' and r['execution_mode']=='runner' and r['source_discussion_run_id']=='RUN-6C293CAD0E'
assert not (folder/'T23.json').exists()
folder.mkdir(exist_ok=True,parents=True)
dump(folder/'suite.json',suite)
os.environ['B06_EVIDENCE_SUITE']=str(folder/'suite.json')
dump(folder/'T23.json',profile)
for p,data in files.items():
 target=root/p
 target.parent.mkdir(exist_ok=True,parents=True)
 with target.open('xb') as f:f.write(data)
client=OpenAICompatibleClient()
client.configure(enabled=False)
svc=TaskApi(project/'b02-workflow-agent/data/task-state.db',execution_mode='runner',llm_client=client)
assert svc.deliverables_root/rid==root
assert (folder/'T23.json').is_file()
ack=svc.queue_execution_message(rid,dict(task_id='T23',text='两次远端请求均超时，已核对调用与22份上游文件。本次由 Codex 在原写入范围内接手集成，使用本地绑定及独立 Docker 复测，不代表远端模型单次自动生成。'))
log('operator',ack['queued'])
state=svc.orchestrator.step(rid)['run']
last=state['tasks'][-1]
log(state['status'],state['completed'],last.get('error'),last.get('blocked_reason'),str(last.get('review'))[:470])
job=RepairState(ROOT).bound(rid+'/T23')
if job:
 log('job',job['id'],job['status'])
 save('docker.json',dict(id=job['id'],status=job['status'],image=profile['image'],events=[{k:e[k] for k in ('stage','gate','code','passed','elapsed') if k in e} for e in job['events']]))
assert state['status']=='SUCCEEDED'
result=svc.store.get_task_state(rid,'T23')['result']
save('verified-tests.json',result['evidence']['report'])
print(api(path+'/acceptance')['review']['checks'])

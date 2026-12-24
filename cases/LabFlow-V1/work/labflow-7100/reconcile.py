"""Operator reconciliation of an expired, failed LabFlow model call. No dispatch or acceptance here."""
from drive import *
import hashlib
project=out.parents[1]
sys.path.insert(0,str(project/'b02-workflow-agent'))
from backend.task_api import TaskApi
rid='TASK-RUN-1B702DDF'
tid='T23'
assert (out/'task.txt').read_text()==rid
assert len(sys.argv)==2
call_id=sys.argv[1]
service=TaskApi(project/'b02-workflow-agent/data/task-state.db')
orch=service.orchestrator
store=service.store
root=service.deliverables_root/rid
run=store.get_run(rid)
t=store.get_task_state(rid,tid)
state=api('task-runs/'+rid)['run']
assert run['status']==state['status']=='BLOCKED' and run['execution_mode']=='runner'
assert state['completed']==22 and state['total']==23
assert state['source_discussion_run_id']=='RUN-6C293CAD0E'
assert t['state']=='BLOCKED' and not t.get('candidate_commit') and not t.get('artifacts')
a=state['tasks'][-1]['attempts'][-1]
assert a['state']=='BLOCKED' and a['attempt_id']==t['attempt_id'] and a['finished_at']
assert a['fault']['code']=='RESULT_UNKNOWN' and a['fault']['action']=='reconcile' and not a.get('repair_job')
assert a['reason'].startswith('MODEL_API_TIMEOUT') and [p['phase'] for p in a['progress']]==['prepare','model']
calls=[c for c in service.observation.list_model_calls(rid) if c['node_id']==tid and c['attempt_id']==t['attempt_id']]
assert len(calls)==1 and calls[0]['call_id']==call_id and calls[0]['status']=='failed' and not calls[0]['output_hash']
expected={f['path']:f['sha256'] for task in state['tasks'][:-1] if task['state']=='SUCCEEDED' for f in task['artifacts']}
assert len(expected)==22
actual={p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file()}
assert actual==expected and all(p.startswith(('src/','evidence/'))for p in actual)
assert not any((root/p).exists()for p in ['backend','frontend','README.md','docs'])
audit=dict(call_id=call_id,attempt=a,verified_upstream=actual,decision='Operator requested continuation after timeout. No response, commit or delivery files. Retry T23 only. Prior provider charge unknown.')
save('reconciled-'+call_id+'.json',audit)
assert store.get_task_state(rid,tid)['rev']==t['rev']
orch._transition(run,tid,'READY',event_type='TASK_READY',payload={'depends_on':['T22'],'technical_recovery':True,'previous_state':'BLOCKED','previous_error':a['reason'],'retry_count':t['retry_count'],'retry_budget':2,'reconciled_call':call_id,'reason':audit['decision']},started_at=None,finished_at=None,duration_seconds=None,error=None,blocked_reason=None,result=None,review=None)
orch._sync_run_status(run)
r=api('task-runs/'+rid)['run']
assert r['tasks'][-1]['state']=='READY'
print(r['status'],r['completed'],r['tasks'][-1]['state'])

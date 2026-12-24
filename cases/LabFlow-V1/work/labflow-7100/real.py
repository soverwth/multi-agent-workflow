from drive import *
import re
rid=(out/'run.txt').read_text()
seed=(out/'seed.txt').read_text()
plan=json.loads((out/'plan.json').read_text('utf8'))
assert plan['delivery_type']=='full-web-project'
p=out/'task.txt'
if p.exists():
 task=p.read_text()
 r=api('task-runs/'+task)['run']
 if r['status'] in ('FAILED','BLOCKED') and '--retry' in sys.argv:r=api('task-runs/'+task+'/program-run',{})['run']
else:
 r=api('task-runs/'+seed+'/program-run',{})['run']
 p.write_text(r['run_id'])
task=r['run_id']
assert task==p.read_text() and r['execution_mode']=='runner' and r['source_discussion_run_id']==rid and r['delivery_type']=='full-web-project'
path='task-runs/'+task
def stats(r):
 log(task,r['status'],r['completed'],'/',r['total'],[(t['task_id'],t['state'],str(t.get('error'))[:140])for t in r['tasks'] if t['state'] in ('BLOCKED','FAILED','RETRYING')][:3])
stats(r)
msg=out/'delivery-instructions.txt'
if msg.is_file() and not (out/'sent.txt').exists():
 delivery=next(t for t in r['tasks'] if 'backend/**' in t['write_scope'])
 ack=api(path+'/roundtable',dict(task_id=delivery['task_id'],text=msg.read_text('utf-8-sig').strip()))
 assert ack['queued'];(out/'sent.txt').write_text(delivery['task_id'])
 log('queued instructions',delivery['task_id'])
for _ in range(len(r['tasks'])+2):
 if r['status'] not in ('READY','RUNNING','PENDING','CREATED'):break
 d=api(path+'/run',dict(max_steps=6,max_parallel=2))
 r=d['run'];stats(r)
 if not d.get('steps'):break
ac=api(path+'/acceptance')['review']
save('initial-acceptance.json',ac)
log('review',ac['result'],ac['checks'],len(ac['files']))

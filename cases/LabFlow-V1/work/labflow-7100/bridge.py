from drive import *
rid=(out/'run.txt').read_text()
r=api('runs/'+rid)['run']
assert r['status']=='COMPLETED'
d=api('runs/'+rid+'/specification-review')
s=api('runs/'+rid+'/design-spec')['design_spec']
print([(k,type(v).__name__) for k,v in d.items()])
for name in ('brief','standard','requirements'):
 if isinstance(d[name],str): (out/(name+'.md')).write_text(d[name],'utf8')
save('R1.json',d['prd']);save('design.json',s)
log('release',d['prd']['generation_source'],d['prd']['status'],d['prd']['sha256'][:12],len(d['prd']['open_questions']))
log('design',s.get('generation_source'),len(s['design_entries']),len(s['contract']['operations']))
for t in s['requirements']:log(t['req_id'],t['title'],len(t['acceptance']))
log('ready',d['completion_check']['ready'],str(d['completion_check'].get('blockers'))[:500])
assert d['completion_check']['ready'] and d['prd']['sha256']==s['baseline']['r1_sha256']
if (out/'seed.txt').is_file():seed=(out/'seed.txt').read_text()
else:
 seed=api('task-runs/from-discussion',dict(discussion_run_id=rid,delivery_type='full-web-project',decomposition_mode='base',auto_run=False))['run']['run_id']
 (out/'seed.txt').write_text(seed)
run=api('task-runs/'+seed)['run']
plan=api('task-plans/'+run['plan_id'])['plan']['document']
save('plan.json',plan)
assert plan['phase1_source']['r1_sha256']==d['prd']['sha256'] and run['source_discussion_run_id']==rid
log('plan',seed,run['plan_id'],run['execution_mode'],run['total'],run['delivery_type'])

from drive import *
import zipfile,hashlib,io,subprocess as sp,os
tid=(out/'task.txt').read_text()
path='task-runs/'+tid
r=api(path)['run']
assert r['status']=='SUCCEEDED' and r['completed']==23
def sha(b):return hashlib.sha256(b).hexdigest()
pkg=api('delivery/'+tid+'/package',{})
data=urlopen('http://127.0.0.1:7100/api/delivery/'+tid+'/package').read()
(out/'LabFlow-V1-platform.zip').write_bytes(data)
zf=zipfile.ZipFile(io.BytesIO(data))
assert zf.testzip() is None
ac=api(path+'/acceptance')['review']
print(ac['result'],ac['checks'],len(ac['files']))
assert ac['usable'] and ac['checks']['signed'] and not ac['checks']['failed']
files=[]
base=out/'export-test'
with zipfile.ZipFile(out/'LabFlow-V1.zip','w',zipfile.ZIP_DEFLATED) as f:
 for t in r['tasks']:
  for a in t['artifacts']:
   p=a['path'];assert sha(zf.read(p))==a['sha256']==ac['files'][p]
   if t['task_id']=='T23':
    assert p.startswith(('backend/','frontend/')) or p=='README.md'
    f.writestr(p,zf.read(p));files.append(p)
print('verified',len(files),sha(data))
assert len(files)==7
with zipfile.ZipFile(out/'LabFlow-V1.zip') as z:z.extractall(base)
trace=out/'requests.jsonl'
trace.write_text('','utf8')
with (out/'exported-api.log').open('wb') as file:sp.run([sys.executable,'-X','utf8','-B','backend/test_api.py'],cwd=base,stdout=file,stderr=sp.STDOUT,env=dict(os.environ,LABFLOW_TRACE=str(trace)),check=True)
with (out/'exported-ui.log').open('wb') as file:sp.run(['node','browser.mjs',str(base)],cwd=out,stdout=file,stderr=sp.STDOUT,check=True)
print('export verified',len(trace.read_text('utf8').splitlines()))
save('review-before.json',ac)

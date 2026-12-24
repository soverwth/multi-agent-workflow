"""LabFlow V1 local acceptance helpers. Copy only runtime sources to a fresh temporary workspace."""
from pathlib import Path
import http.client, datetime as dt, hashlib, secrets, tempfile, json, time, socket, sys, shutil, os, subprocess, threading, contextlib
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode
here=Path(__file__).resolve().parent
src=here.parents[1]/'work/deliverables'/ (here/'task.txt').read_text().strip()
def checksum(p):return hashlib.sha256(p.read_bytes()).hexdigest()
class Lab:
 def __init__(self,src=src):
  self.folder=tempfile.TemporaryDirectory(prefix='labflow-acceptance-')
  self.cwd=Path(self.folder.name)
  self.checks=[]
  self.srv=None
  self.pwd=secrets.token_urlsafe(14)
  self.env={k:v for k,v in os.environ.items() if k.upper() in ('SYSTEMROOT','WINDIR','TEMP','TMP','PATH','LANG','SYSTEMDRIVE','COMSPEC')}
  self.digest={}
  for dn in ('backend','frontend'):
   for p in (src/dn).rglob('*'):
    if p.is_file() and p.suffix.lower() in ('.py','.js','.html','.css','.svg','.json') and not p.is_symlink():
     rel=p.relative_to(src)
     (self.cwd/rel).parent.mkdir(parents=True,exist_ok=True)
     shutil.copy2(p,self.cwd/rel)
     self.digest[rel.as_posix()]=checksum(p)
  with socket.socket() as s:s.bind(('127.0.0.1',0));self.port=s.getsockname()[1]
  self.base=f'http://127.0.0.1:{self.port}'
 def start(self):
  with (self.cwd/'tmp.log').open('ab') as f:
   self.srv=subprocess.Popen([sys.executable,'-E','-s','-X','utf8','-u','backend/app.py','--host','127.0.0.1','--port',str(self.port),'--db',str(self.cwd/'verify.db')],env=self.env,cwd=self.cwd,stdout=f,stderr=f)
  for _ in range(100):
   if self.srv.poll()!=None:break
   try:
    with socket.create_connection(('127.0.0.1',self.port),timeout=.2):return
   except OSError:time.sleep(.1)
  raise RuntimeError((self.cwd/'tmp.log').read_text('utf8',errors='replace')[-500:].replace(self.pwd,'*****'))
 def stop(self):
  if self.srv and self.srv.poll() is None:self.srv.terminate();self.srv.wait(timeout=8)
 def finish(self):
  self.stop()
  self.folder.cleanup()
 def send(self,method,path,body=None,headers=None):
  h=http.client.HTTPConnection('127.0.0.1',self.port,timeout=12)
  try:
   h.request(method,path,body=json.dumps(body).encode() if body is not None else None,headers={'Content-Type':'application/json',**(headers or {})})
   r=h.getresponse();raw=r.read().decode('utf8','replace')
   try:data=json.loads(raw)
   except ValueError:data=raw[:200]
   return r.status,data,dict(r.getheaders())
  finally:h.close()
 def expect(self,ref,name,actual,expected):
  ok=actual==expected
  self.checks.append(dict(criterion=ref,case=name,actual=actual,expected=expected,status='PASS' if ok else 'FAIL'))
  if not ok:print('FAIL',ref,name,str(actual)[:78],str(expected)[:78])
  return ok
 def record(self,name):
  d=dict(date=dt.datetime.now().isoformat(timespec='seconds'),source=self.digest,checks=self.checks)
  (here/(name+'.json')).write_text(json.dumps(d,ensure_ascii=False,indent=2),'utf8')
  print(name,sum(x['status']=='PASS' for x in self.checks),'/',len(self.checks))
def race(*jobs):
 b=threading.Barrier(len(jobs))
 def run(f):b.wait(6);return f()
 with ThreadPoolExecutor(max_workers=len(jobs)) as pool:return list(pool.map(run,jobs))


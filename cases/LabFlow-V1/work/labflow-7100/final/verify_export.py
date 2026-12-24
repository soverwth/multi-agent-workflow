import subprocess as sp,os,sys
from pathlib import Path
p=Path(__file__).resolve().parent
sp.run([sys.executable,'-X','utf8','-u','bundle.py'],check=True,cwd=p)
extra=p/'extra-requests.jsonl'
extra.write_text('','utf8')
with (p/'extra.log').open('wb') as dst:sp.run([sys.executable,'-X','utf8','-B','extra.py'],cwd=p,stdout=dst,stderr=sp.STDOUT,env=dict(os.environ,LABFLOW_TRACE=str(extra)),check=True)
print('supplement',len(extra.read_text('utf8').splitlines()))

from drive import *
import os,subprocess as sp,secrets,zipfile,socket,hashlib
demo=out/'demo'
folder=out/'final'
with socket.socket() as probe:probe.bind(('127.0.0.1',8090))
child=(out/'child.txt').read_text()
a=api('task-runs/'+child+'/acceptance')['review']
assert a['result']=='reviewed'
demo.mkdir(exist_ok=False)
with zipfile.ZipFile(folder/'LabFlow-V1.zip') as z:
 assert len(z.namelist())==7
 for name in z.namelist():
  assert hashlib.sha256(z.read(name)).hexdigest()==a['files'][name]
 z.extractall(demo)
env={k:v for k,v in os.environ.items() if k.upper() in ('PATH','SYSTEMROOT','WINDIR','TEMP','TMP','COMSPEC','SYSTEMDRIVE')}
code=secrets.token_hex(5)
env['LABFLOW_DEMO_CODE']=code
with (out/'demo.log').open('ab') as f:
 proc=sp.Popen([sys.executable,'-B','-X','utf8','-s','backend/app.py','--port','8090','--db','data/labflow.db'],cwd=demo,env=env,stdout=f,stderr=f,creationflags=sp.CREATE_NO_WINDOW)
for i in range(45):
 time.sleep(.15)
 if proc.poll()!=None:raise RuntimeError('startup failed')
 try:
  if json.load(urlopen('http://127.0.0.1:8090/api/health',timeout=2))['service']=='LabFlow':break
 except OSError:pass
else:proc.terminate();raise RuntimeError('health check failed')
(out/'demo.pid').write_text(str(proc.pid))
(out/'本机演示入口.md').write_text(f"""# LabFlow V1 本机演示

[打开 LabFlow](http://127.0.0.1:8090/)　·　[打开平台验收](http://127.0.0.1:7100/?review={child})

当前演示进程的共享测试口令为 `{code}`。仅供本机使用，不要随材料分发。

| 身份 | 登录账号 |
|---|---|
| 学生 | student1、student2 |
| 教师 | teacher |
| 实验室管理员 | lab |
| 系统管理员 | admin |

建议用两个学生提交同一实验室明天同一时段的申请，切换教师批准其中一笔，再批准另一笔查看冲突，最后用获批学生取消，检查日历释放。各浏览器标签页使用独立会话。

当前本机演示进程 PID 为 {proc.pid}，数据保存在 demo/data/labflow.db。重新启动请在 demo 文件夹执行 python backend/app.py --port 8090，使用启动终端生成的新口令。启动平台或项目不需要模型密钥。
""",'utf8')
print(proc.pid)

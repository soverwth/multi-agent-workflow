from drive import *
import sqlite3,hashlib,io,zipfile,collections,re
tid=(out/'task.txt').read_text()
rid=(out/'run.txt').read_text()
path='task-runs/'+tid
s=api(path+'/acceptance')['review']
v=s['version']
assert v==json.loads((out/'review-before.json').read_text('utf8'))['version'] and s['parent']=='TASK-RUN-1B702DDF'
assert s['usable'] and len(s['issues'])==1 and s['issues'][0]['id']=='FIX-B721A5CA' and s['checks']['signed']==1 and not s['checks']['failed']
assert s['mode']=='runner' and s['status']=='SUCCEEDED'
assert all(x['status']=='PASS' for x in json.loads((out/'verified-tests.json').read_text('utf8'))['cases'])
sha=lambda b:hashlib.sha256(b).hexdigest()
zf=zipfile.ZipFile(out/'LabFlow-V1.zip')
assert len(zf.namelist())==7
for p in zf.namelist():
 assert sha(zf.read(p))==s['files'][p]==sha((out/'export-test'/p).read_bytes())
ui=json.loads((out/'browser.json').read_text('utf8'))
assert ui['source']=='export-test' and len(ui['results'])==16
tests={}
for f,n in [('exported-api.log',8),('extra.log',4)]:
 logtext=(out/f).read_text('utf8')
 assert 'Ran '+str(n)+' tests' in logtext and logtext.strip().endswith('OK')
 for x in re.findall(r'^(test_(\d+)_[a-z_]+) .*? ok$',logtext,re.M):
  tests[int(x[1])]=x[0]
assert len(tests)==12
rows=[json.loads(l) for name in ['requests','extra-requests'] for l in (out/(name+'.jsonl')).read_text('utf8').splitlines()]
assert len(rows)==265 and all(not isinstance(x['expected'],int) or x['actual']==x['expected'] for x in rows)
notes=[
'01、09 · 四角色授权及越权、重复账号与非法角色、退出/停用/改角色撤销旧会话，401/403 后状态未变。重新登录后权限切换，重启后历史归属保留。浏览器四角色均已登录并执行实际操作。',
'02、10、12 · 维护与日历联动，已批准 8 人缩至 7 返回 409，缩至 8 成功。9 人待审不阻止缩容至 8，随后审批返回 409。停用拒绝新申请，无物理删除入口，重启配置一致。',
'02、03、10 · 待审不占用、获批占用、驳回或取消释放。相邻时段空闲，越界/跨日/非法日历输入 422。冲突变更未改变日历。浏览器刷新复核通过。',
'04、11、12 · 默认 1 人，超容、零、负数及小数被拒。相邻可申请，同一学生重叠并发申请 200/409。不同学生可同时待审，取消或驳回后可重提，重启记录保留。',
'05、09、11 · 非本人 403，重复/开始时刻及之后 409。双取消及审批与取消并发按事务先后复查，最终取消历史唯一，重启后无占用。开始时间边界采用临时库夹具。',
'02、06、10 · 空驳回原因 422。批准时重校验开放、停用、人数和冲突。两人重叠预约并发批准 200/409，重启后审批人、原因、日历及冲突状态一致。',
'01–12 · 临时 SQLite 与真实 HTTP 联调，265 条请求记录含 401、403、409、422，核对拒绝前后的数据库状态及重启一致性。16 项浏览器检查通过，覆盖申请、审批、占用、取消、维护、开户和普通刷新。逐项索引见 LabFlow-V1 验收矩阵。']
ids=[[(1,9),(1,9),(1,),(1,9),(1,9)],[(2,),(2,10),(2,),(2,10),(2,10)],[(3,),(3,6),(2,3),(3,)],[(4,),(4,),(4,11),(4,5,11),(4,12),(4,)],[(5,),(5,9),(5,6),(5,)],[(6,),(6,12),(2,6,10),(2,10),(6,),(6,11)],[(1,2,3,4,5,6),(4,5,6,7,12),(1,6,7,9,11),(8,),tuple(range(1,13))]]
items=[]
for req,refs in zip(s['requirements'],ids,strict=True):
 assert len(req['criteria'])==len(refs)
 for ix,(criterion,ref) in enumerate(zip(req['criteria'],refs),1):
  item=req['id']+'.'+str(ix)
  proof=' / '.join(tests[i] for i in ref)
  if item=='REQ-V1-007.4':proof+=' + browser.json'
  if item=='REQ-V1-007.5':proof+=' + HTTP记录.json + 本表'
  items.append('| '+item+' | '+criterion.replace('|','／')+' | '+proof+' | 通过 |')
assert len(items)==35
report=['# LabFlow V1 验收矩阵','', '交付版本 '+v+'。本次按相同系统时钟在临时 SQLite 中验收。条目与测试为多对多关联，35 条条件不等于 35 份独立测试。','',
 '执行 python -X utf8 backend/test_api.py 运行 01 至 08。补充测试使用 python -X utf8 extra.py 解压后的项目根目录。编号对应文件中的 test_XX 方法。每个 HTTP 断言及 SQLite 复查步骤见同名方法。HTTP记录.json 按方法保留 265 条业务请求的身份、路径、预期和结果，不含口令与会话。并发测试以一组响应和最终数据库状态联合断言，DELETE 探测、健康检查、静态资源及浏览器请求另计。','',
 '成功 200，未认证 401，越权 403，冲突 409，参数无效 422。denied 方法比较拒绝前后五张表，restart 方法核对重启前后完整快照。历史及已开始时间边界以临时数据库准备测试数据。','',
 '| 需求与条件 | 原验收条件 | 复测证据 | 结论 |','|---|---|---|---|',*items,'','## 数据库与浏览器复核','',*['- '+x for x in notes], '', '## 页面检查','',*['- '+x for x in ui['results']]]
(out/'验收矩阵.md').write_text('\n'.join(report),'utf8')
save('HTTP记录.json',rows)
assert len(s['requirements'])==7
for i,req in enumerate(s['requirements']):
 note='Codex 外部行为复测，非平台自动判定。源码包 SHA-256 '+sha((out/'LabFlow-V1.zip').read_bytes())[:16]+'。测试 '+notes[i]
 if req['status']=='pass' and req.get('evidence')==note:continue
 assert req['id']==f'REQ-V1-{i+1:03d}' and req['status']=='pending' and not req.get('evidence')
 s=api(path+'/acceptance',dict(action='review',req=req['id'],revision=s['revision'],verdict='pass',evidence=note))['review']
 assert s['version']==v
 print(req['id'],s['result'],flush=True)
if not s['issues'][0].get('closed'):
 assert not s['checks']['pending'] and not s['checks']['failed'] and all(x['status']=='pass' for x in s['requirements'])
 s=api(path+'/acceptance',dict(revision=s['revision'],action='resolve',ref='FIX-B721A5CA',evidence='原 T23 两次远端生成超时均无文件返回。复用 T01 至 T22，Codex 在本地绑定执行器重跑 T23，独立容器与 3 条签名用例通过，下载后复测 12 组 HTTP 场景及 16 项浏览器检查。原始模型的 300 秒超时仍是已知限制。'))['review']
save('验收记录.json',s)
save('回放核对.json',api(path+'/replay',{})['replay'])
assert s['result']=='reviewed'
b=urlopen('http://127.0.0.1:7100/api/'+path+'/project-records?revision='+s['revision']).read()
z=zipfile.ZipFile(io.BytesIO(b));assert z.testzip()==None
for l in z.read('SHA256SUMS.txt').decode().splitlines():
 k,n=l.split('  ',1);assert sha(z.read(n))==k
(out/'LabFlow-V1-项目档案.zip').write_bytes(b)
print(len(b),len(z.namelist()),s['automatic'])

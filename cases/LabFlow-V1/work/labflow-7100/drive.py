from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
import json,sys,time
out=Path(__file__).resolve().parent
def api(path,body=None,method=None):
 try:
  req=Request('http://127.0.0.1:7100/api/'+path,data=None if body is None else json.dumps(body,ensure_ascii=False).encode(),headers={'Content-Type':'application/json'},method=method)
  with urlopen(req,timeout=2000) as r:return json.load(r)
 except HTTPError as e:
  print(e.code,e.read().decode()[:480],flush=True);raise
def save(name,d): (out/name).write_text(json.dumps(d,indent=2,ensure_ascii=False),'utf8')
def log(*args):print(time.strftime('%H:%M:%S'),*args,flush=True)
def progress(r):
 log(r['run_id'],r['status'],r['stage'],r['round'],r['events'][-1]['event_id'],r['budget']['stop_reason'],str(r.get('failure'))[:220])
def drive():
 if not (out/'run.txt').exists():
  d=dict(idea="""LabFlow 高校实验室综合管理平台。学校实验室现在靠微信群和人工登记预约、借用、归还、报修和审批，常有预约冲突、设备去向不明和统计困难。建设本地可独立运行的 Web 系统，为学生、教师、实验室管理员和系统管理员提供分角色的工作台。完整需求分三期。
V1 基础版：本地账户登录退出、用户和角色权限、实验室信息和开放时间与容量管理、日历查询空闲时段、预约申请与取消、并发冲突检测、统一审批中心（同意、驳回、原因和历史）。学生提交自己的预约，教师审批，实验室管理员维护实验室，系统管理员管理账户。审批通过后同一实验室同一时段只能有一笔有效预约。支持异常输入、权限越界、重复提交和服务重启后的数据一致性。
V2 标准版：设备档案、分类、库存状态、借还审批、逾期管理、故障上报、维修分配及工单进度、消息通知与个人待办。
V3 完整版：实验室使用率、预约趋势、设备借用排行与维修图表、操作日志、预约规则及借用期限等系统设置。
界面采用现代化中文后台风格，侧边导航、数据概览、表格搜索筛选分页、表单弹窗，模块视觉统一。""",
 constraints="""本轮讨论完整三期范围及衔接。按用户决定，本次只为 V1 定稿可开发的需求条目、设计、任务与验收用例，V2、V3 明确列在后续路线图，不混入当前任务。以 5 至 8 条紧凑的 V1 业务需求覆盖正常、异常和权限场景，提供可执行的正反验收条件，不把调研或文档评测当功能。前后端分离，HTML/CSS/JS 通过真实 HTTP API 访问 Python 后端和 SQLite 持久化数据库，优先仅用标准库。交付完整 frontend/index.html、backend/app.py、初始化演示数据与四角色测试账户、接口说明、启动文档、自动化测试与验收报告。禁止静态模拟成功，不接校园统一认证、短信支付或第三方付费接口。根据上述范围自主采用可验证的本地演示默认值，记录假设。""",mode="full",scenario="normal",max_rounds=5)
  save("input.json",d)
  r=api("runs",d)['run'];(out/'run.txt').write_text(r['run_id'])
 rid=(out/'run.txt').read_text();path='runs/'+rid
 r=api(path)['run'];progress(r)
 for i in range(35):
  if r['status'] in ['BLOCKED','FAILED','COMPLETED','PAUSED','ABORTED','NEEDS_HUMAN','WAITING_HUMAN']:break
  prev=r['events'][-1]['event_id']
  r=api(path+'/step',dict(expected_event_id=prev,decision='PROPOSAL_REVIEW' if r['stage']=='PROPOSAL_REVIEW' else None))['run'];progress(r)
  if prev==r['events'][-1]['event_id']:break
if __name__=='__main__':drive()

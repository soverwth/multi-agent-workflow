"""LabFlow V1 • local teaching demo. Web API and static site share a loopback origin."""
import argparse, contextlib, hashlib, json, os, re, secrets, sqlite3, time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
if __package__:
    from .availability import query_calendar, QueryError
else:
    from availability import query_calendar, QueryError

SITE = Path(__file__).resolve().parents[1] / "frontend"
ROLES = ("student", "teacher", "lab", "admin")
SEED = [("student1","林言","student"), ("student2","江宁","student"), ("teacher","周老师","teacher"),
        ("lab","方管理员","lab"), ("admin","陈管理员","admin")]
def init(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(path)) as c, c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE COLLATE NOCASE,
            name TEXT NOT NULL, role TEXT NOT NULL, enabled INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY, uid INTEGER, expires INTEGER);
        CREATE TABLE IF NOT EXISTS labs(id INTEGER PRIMARY KEY, name TEXT UNIQUE, opens TEXT, closes TEXT,
            capacity INTEGER, enabled INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS bookings(id INTEGER PRIMARY KEY, student_id INTEGER, lab_id INTEGER,
            date TEXT,start TEXT,end TEXT,people INTEGER,reason TEXT,status TEXT);
        CREATE INDEX IF NOT EXISTS slots ON bookings(lab_id,date,status,start,end);
        CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, booking INTEGER, actor INTEGER,
            status TEXT, note TEXT, created TEXT DEFAULT (datetime('now','localtime')));
        """)
        if not c.execute("SELECT 1 FROM users").fetchone():
            c.executemany("INSERT INTO users(username,name,role) VALUES(?,?,?)",SEED)
            c.executemany("INSERT INTO labs(name,opens,closes,capacity) VALUES(?,?,?,?)",[
                ("A301 · 嵌入式系统","08:00","21:00",10),("B205 · 机器视觉","09:00","18:00",18),
                ("C108 · 智能制造","08:30","20:00",24)])

class Issue(Exception):
    def __init__(self,status,msg):
        self.status=status
        super().__init__(msg)

def need(value,code=422,msg="参数无效"):
    if not value: raise Issue(code,msg)

def text(v,n=80,optional=False):
    need(isinstance(v,str) and len(v.strip())<=n and (optional or v.strip()))
    return v.strip()

def future(day,start):
    return day+" "+start>datetime.now().strftime("%Y-%m-%d %H:%M")

def dispatch(db,method,p,q,d,session,access):
    def sql(stmt,*args):return db.execute(stmt,args)
    def one(stmt,*args):
        row=sql(stmt,*args).fetchone()
        need(row,404,"记录不存在")
        return dict(row)
    def rows(stmt,*args):return [dict(r) for r in sql(stmt,*args)]
    def guard(role):need(user['role']==role,403,"当前角色无此权限")
    write=method=="POST"
    # Serialize writes before session, overlap, capacity and state checks (T04–T06).
    sql("BEGIN IMMEDIATE" if write else "BEGIN")
    if p=="/api/login" and write:
        u=sql("SELECT * FROM users WHERE username=? AND enabled=1",text(d.get('username'))).fetchone()
        attempt=text(d.get('password'),200)
        need(u and secrets.compare_digest(attempt.encode(),access.encode()),401,"账号、演示口令错误或账户已停用")
        raw=secrets.token_urlsafe(32)
        sql("DELETE FROM sessions WHERE expires<=?",time.time())
        sql("INSERT INTO sessions VALUES(?,?,?)",hashlib.sha256(raw.encode()).hexdigest(),u['id'],time.time()+28800)
        return dict(user=dict(u),session=raw)
    key=hashlib.sha256(session.encode()).hexdigest()
    user=sql("SELECT u.* FROM users u JOIN sessions s ON u.id=s.uid WHERE s.hash=? AND u.enabled=1 AND s.expires>?",key,time.time()).fetchone()
    need(user,401,"请重新登录")
    uid=user['id']
    if p=="/api/logout" and write:
        sql("DELETE FROM sessions WHERE hash=?",key)
        return {"ok":True}
    if p=="/api/me" and not write:return dict(user)
    if p=="/api/users":
        guard('admin')
        if not write:return rows("SELECT * FROM users ORDER BY id")
        role=d.get('role')
        need(role in ROLES)
        if 'id' in d:
            ident=d["id"]
            need(type(ident) is int and type(d.get('enabled')) is bool)
            need(ident!=uid,409,"不能在当前会话修改自己")
            old=one("SELECT * FROM users WHERE id=?",ident)
            if old['role']!=role or old['enabled']!=d['enabled']:
                sql("UPDATE users SET role=?,enabled=? WHERE id=?",role,d['enabled'],ident)
                sql("DELETE FROM sessions WHERE uid=?",ident)
        else:
            username=text(d.get('username'),32)
            need(re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{2,31}",username))
            ident=sql("INSERT INTO users(username,name,role) VALUES(?,?,?)",username,text(d.get('name'),32),role).lastrowid
        return one("SELECT * FROM users WHERE id=?",ident)
    if p=="/api/labs":
        if not write:return rows("SELECT * FROM labs ORDER BY id")
        guard('lab')
        name=text(d.get('name'))
        op,cl=(text(d.get(k)) for k in ('opens','closes'))
        cap,en=d.get('capacity'),d.get('enabled',True)
        need(type(cap) is int and 1<=cap<=999 and type(en) is bool)
        need(all(re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",x) for x in (op,cl)) and op<cl)
        if 'id' in d:
            ident=d['id']
            need(type(ident) is int)
            old=one("SELECT * FROM labs WHERE id=?",ident)
            clash=sql("""SELECT 1 FROM bookings WHERE lab_id=? AND status='approved'
                AND date||' '||end>strftime('%Y-%m-%d %H:%M','now','localtime')
                AND (?=0 OR start<? OR end>? OR people>?)""",ident,en,op,cl,cap).fetchone()
            need(not clash,409,"变更与已批准的预约冲突")
            sql("UPDATE labs SET name=?,opens=?,closes=?,capacity=?,enabled=? WHERE id=?",name,op,cl,cap,en,ident)
        else:
            ident=sql("INSERT INTO labs(name,opens,closes,capacity,enabled) VALUES(?,?,?,?,?)",name,op,cl,cap,en).lastrowid
        return one("SELECT * FROM labs WHERE id=?",ident)

    def calendar(lab,day,a=None,b=None):
        ident=str(lab['id'])
        occupied=rows("SELECT CAST(lab_id AS TEXT) lab_id,date,start,end,status FROM bookings WHERE lab_id=? AND date=? AND status='approved'",ident,day)
        store={'labs':{ident:{'open_time':lab['opens'],'close_time':lab['closes']}},'reservations':occupied}
        return query_calendar(store,ident,day,a,b,authenticated=True)
    if p=="/api/calendar" and not write:
        need(set(q)<={'lab_id','date','start','end'} and q.get('lab_id','').isdigit())
        lab=one("SELECT * FROM labs WHERE id=?",q['lab_id'])
        need(lab['enabled'],409,"实验室已停用")
        return calendar(lab,q.get('date'),q.get('start'),q.get('end'))
    if p=="/api/bookings":
        if not write:
            need(user['role'] in ('teacher','student'),403,"无权查看预约")
            records=rows("""SELECT b.*, l.name lab, u.name student FROM bookings b JOIN users u ON b.student_id=u.id
                JOIN labs l ON l.id=b.lab_id WHERE ?='teacher' OR b.student_id=? ORDER BY b.id DESC""",user['role'],uid)
            for row in records:
                row["history"]=rows("SELECT h.*,u.name actor_name FROM history h JOIN users u ON h.actor=u.id WHERE booking=? ORDER BY h.id",row['id'])
            return records
        guard('student')
        need(d.get('student_id',uid)==uid,403,"不能代他人申请")
        need(set(d)<={'lab_id','student_id','date','start','end','people','reason'} and type(d.get('lab_id')) is int)
        lab=one("SELECT * FROM labs WHERE id=?",d['lab_id'])
        need(lab['enabled'],409,"实验室已停用")
        day,a,b=[text(d.get(k)) for k in ('date','start','end')]
        count=d.get('people',1)
        need(type(count) is int and 1<=count<=lab['capacity'],422,"人数超出允许范围")
        slots=calendar(lab,day,a,b)
        need(future(day,a),422,"请选择未来的时段")
        clash=sql("""SELECT 1 FROM bookings WHERE student_id=? AND lab_id=? AND date=?
                      AND status IN ('pending','approved') AND start<? AND end>?""",uid,lab['id'],day,b,a).fetchone()
        need(not clash and not slots['busy'],409,"该时段已占用或申请重复")
        note=text(d.get('reason',''),200,True)
        status='pending'
        ident=sql("INSERT INTO bookings(student_id,lab_id,date,start,end,people,reason,status) VALUES(?,?,?,?,?,?,?,?)",uid,lab['id'],day,a,b,count,note,status).lastrowid
    elif write and (m:=re.fullmatch('/api/bookings/([0-9]+)/([a-z]+)',p)):
        ident,action=int(m[1]),m[2]
        need(action in ('cancel','approve','reject'))
        guard('student' if action=='cancel' else 'teacher')
        r=one("SELECT * FROM bookings WHERE id=?",ident)
        note=text(d.get('reason',''),200,action!='reject')
        if action=='cancel':
            need(r['student_id']==uid,403,"只能取消本人的预约")
            need(r['status'] in ('pending','approved') and future(r['date'],r['start']),409,"当前不可取消")
            status='cancelled'
        else:
            need(r['status']=='pending',409,"预约已经处理")
            status='approved' if action=='approve' else 'rejected'
            if action=='approve':
                lab=one("SELECT * FROM labs WHERE id=?",r['lab_id'])
                need(lab['enabled'] and r['people']<=lab['capacity'] and lab['opens']<=r['start']<r['end']<=lab['closes']
                     and future(r['date'],r['start']),409,"时段、开放状态或容量已改变")
                need(not calendar(lab,r['date'],r['start'],r['end'])['busy'],409,"已有重叠的批准记录")
        sql("UPDATE bookings SET status=? WHERE id=?",status,ident)
    else:raise Issue(404,"没有这个接口")
    sql("INSERT INTO history(booking,actor,status,note) VALUES(?,?,?,?)",ident,uid,status,note)
    return one("SELECT * FROM bookings WHERE id=?",ident)

class Handler(BaseHTTPRequestHandler):
    def reply(self,status,data,kind="application/json"):
        raw=data if isinstance(data,bytes) else json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",kind+"; charset=utf-8")
        self.send_header("Content-Length",str(len(raw)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.end_headers()
        self.wfile.write(raw)
    def handle_api(self):
        try:
            u=urlsplit(self.path)
            if self.command=='GET' and u.path in ('/','/index.html','/ui.js','/ui.css'):
                page=SITE/('index.html' if u.path=='/' else u.path[1:])
                return self.reply(200,page.read_bytes(),{'.html':'text/html','.css':'text/css','.js':'text/javascript'}[page.suffix])
            if u.path=='/api/health' and self.command=='GET':return self.reply(200,{'status':'ok','service':'LabFlow'})
            d={}
            if self.command=='POST':
                need(self.headers.get_content_type()=='application/json')
                n=int(self.headers.get('Content-Length',0))
                need(0<=n<=16384)
                d=json.loads(self.rfile.read(n) or b'{}')
                need(isinstance(d,dict))
            q=parse_qs(u.query,keep_blank_values=True,max_num_fields=12)
            need(all(len(v)==1 for v in q.values()))
            with contextlib.closing(sqlite3.connect(self.server.db,timeout=8)) as db, db:
                db.row_factory=sqlite3.Row
                data=dispatch(db,self.command,u.path,{k:v[0] for k,v in q.items()},d,self.headers.get("X-Lab-Session",""),self.server.access)
            self.reply(200,data)
        except (QueryError,Issue) as e:self.reply(e.status,{'error':str(e)})
        except (ValueError,OverflowError):self.reply(422,{'error':'参数格式错误'})
        except sqlite3.IntegrityError:self.reply(409,{'error':'名称或账号已存在'})
    do_GET=do_POST=handle_api

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--host',choices=['127.0.0.1','localhost'],default='127.0.0.1')
    ap.add_argument('--port',type=int,default=8090)
    ap.add_argument('--db',default='data/labflow.db')
    ap.add_argument('--frontend-dir',default=str(SITE))
    args=ap.parse_args()
    SITE=Path(args.frontend_dir).resolve()
    init(args.db)
    server=ThreadingHTTPServer((args.host,args.port),Handler)
    server.db=args.db
    server.access=os.environ.get('LABFLOW_DEMO_CODE') or secrets.token_urlsafe(9)
    print(f'LabFlow http://{args.host}:{server.server_port}/',flush=True)
    if not os.environ.get('LABFLOW_DEMO_CODE'):print('Local demo code:',server.access,flush=True)
    server.serve_forever()

import contextlib
"""Real HTTP regression suite. Fresh database per test; no campus or provider credentials."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import http.client, json, os, secrets, socket, sqlite3, subprocess, sys, tempfile, threading, time, unittest
BASE=Path(__file__).resolve().parents[1]

def race(*jobs):
    barrier=threading.Barrier(len(jobs))
    def launch(f):
        barrier.wait(5)
        return f()
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return list(pool.map(launch,jobs))

class Web(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db=str(Path(temp.name)/'t.db')
        self.code=secrets.token_urlsafe(12)
        self.day=(date.today()+timedelta(days=3)).isoformat()
        self.s={}
        self.proc=None
        self.addCleanup(self.stop)
        self.start()
        for user in ['admin','student1','student2','lab','teacher']:self.login(user)
        self.req={'date':self.day,'lab_id':1,'start':'10:00','end':'11:00'}
        self.lab=self.get('lab','labs')[0]
        self.cal='calendar?lab_id=1&date='+self.day
    def start(self):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            self.port=sock.getsockname()[1]
        self.proc=subprocess.Popen([sys.executable,'backend/app.py','--port',str(self.port),'--db',self.db],
            cwd=BASE,env=dict(os.environ,LABFLOW_DEMO_CODE=self.code),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        for _ in range(80):
            try:
                if self.get('','health')['status']=='ok':return
            except OSError:time.sleep(.05)
        self.fail('service unavailable')
    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=4)
    def snapshot(self):
        c=sqlite3.connect(self.db)
        try:return [c.execute('SELECT * FROM '+table+' ORDER BY rowid').fetchall() for table in ['users','labs','bookings','history','sessions']]
        finally:c.close()
    def restart(self):
        old=self.snapshot()
        self.stop()
        self.start()
        self.assertTrue(self.snapshot()==old,'database changed after restart')
    def send(self,user,path,data=None,expected=200):
        h=http.client.HTTPConnection('127.0.0.1',self.port,timeout=8)
        try:
            method='GET' if data is None else 'POST'
            h.request(method,'/api/'+path,json.dumps(data).encode() if data is not None else None,
                      {'Content-Type':'application/json','X-Lab-Session':self.s.get(user,'')})
            r=h.getresponse()
            body=json.loads(r.read())
            if os.environ.get('LABFLOW_TRACE') and path!='health':
                line=dict(test=self._testMethodName,method=method,path=path,role=user or 'anonymous',expected=expected if expected is not None else 'race: checked as group',actual=r.status)
                with open(os.environ['LABFLOW_TRACE'],'a',encoding='utf8') as f:f.write(json.dumps(line,ensure_ascii=False)+chr(10))
            if expected is not None:self.assertEqual(r.status,expected,(method,path,r.status,body.get('error') if isinstance(body,dict) else ''))
            return r.status,body
        finally:h.close()
    def login(self,user):
        self.s[user]=self.send('','login',{'username':user,'password':self.code})[1]['session']
    def get(self,user,path):return self.send(user,path)[1]
    def post(self,user,path,d):return self.send(user,path,d)[1]
    def denied(self,user,path,d,status):
        before=self.snapshot()
        self.send(user,path,d,status)
        self.assertTrue(self.snapshot()==before,'rejected request changed data')
    def book(self,u='student1',**changes):return self.post(u,'bookings',dict(self.req,**changes))['id']
    def act(self,i,a='approve',who='teacher',reason=''):
        return self.post(who,f'bookings/{i}/{a}',dict(reason=reason))
    def change(self,**kw):return self.post('lab','labs',dict(self.lab,enabled=True,**kw))
    def test_01_roles_sessions(self):
        self.denied('','bookings',None,401)
        self.denied('student1','users',None,403)
        self.denied('teacher','labs',{},403)
        self.denied('lab','bookings',self.req,403)
        self.denied('admin','bookings/1/approve',{},403)
        u=self.post('admin','users',dict(name='New',username='newuser',role='student'))
        self.assertIn(u,self.get('admin','users'))
        self.denied('admin','users',dict(name='New',username='newuser',role='student'),409)
        self.denied('admin','users',dict(name='?',username='baduser',role='badrole'),422)
        self.denied('admin','users',dict(name=' ',username='sample',role='student'),422)
        self.login('newuser')
        i=self.book('newuser')
        self.act(i)
        self.post('admin','users',dict(id=u['id'],role='teacher',enabled=True))
        self.denied('newuser','me',None,401)
        self.login('newuser')
        self.denied('newuser','bookings',self.req,403)
        self.assertEqual(self.get('newuser','bookings')[0]['student_id'],u['id'])
        self.post('admin','users',dict(id=u['id'],role='teacher',enabled=False))
        self.denied('newuser','me',None,401)
        self.denied('','login',dict(username='newuser',password=self.code),401)
        self.restart()
        self.denied('newuser','me',None,401)
        self.assertEqual(self.get('teacher','bookings')[0]['student_id'],u['id'])
        self.assertEqual(self.get('admin','users')[-1]['enabled'],0)
        self.post('student1','logout',{})
        self.denied('student1','me',None,401)
    def test_02_maintenance(self):
        r=self.change(name='Updated',opens='09:00',closes='18:00',capacity=12)
        self.assertEqual(self.get('lab','labs')[0],r)
        self.assertEqual(self.get('student1',self.cal)['open_time'],'09:00')
        self.denied('student1','bookings',dict(self.req,start='08:30'),422)
        i=self.book(people=8)
        self.act(i)
        cal=self.get('student1',self.cal)
        for bad in [dict(capacity=7),dict(opens='10:30'),dict(enabled=False)]:
            self.denied('lab','labs',{**self.lab,'enabled':True,**bad},409)
            self.assertEqual(self.get('student1',self.cal),cal)
        self.assertEqual(self.change(capacity=8)['capacity'],8)
        self.act(i,'cancel','student1')
        self.change(capacity=10)
        j=self.book(people=9)
        self.change(capacity=8)
        self.denied('teacher',f'bookings/{j}/approve',{},409)
        self.assertEqual(self.get('teacher','bookings')[0]['status'],'pending')
        self.change(opens='10:30')
        self.denied('teacher',f'bookings/{j}/approve',{},409)
        self.post('lab','labs',dict(self.lab,enabled=False))
        self.denied('student2','bookings',self.req,409)
        self.denied('teacher',f'bookings/{j}/approve',{},409)
        self.restart()
        self.assertEqual(self.get('lab','labs')[0]['enabled'],0)
        self.assertEqual(self.get('teacher','bookings')[0]['status'],'pending')
    def test_03_calendar(self):
        i=self.book()
        self.assertFalse(self.get('student1',self.cal)['busy'])
        self.act(i)
        self.assertEqual(self.get('student2',self.cal)['busy'],[dict(start='10:00',end='11:00')])
        self.assertFalse(self.get('student2',self.cal+'&start=11:00&end=12:00')['busy'])
        self.act(i,'cancel','student1')
        self.assertFalse(self.get('student2',self.cal)['busy'])
        for q in ['&start=22:00&end=01:00','&start=04:00&end=09:00','&start=00:00','&extra=1']:
            self.denied('student1',self.cal+q,None,422)
        self.denied('student1','calendar?lab_id=1&date=2027-02-31',None,422)
    def test_04_create(self):
        for v in [0,-1,1.5,'1',11,True]:
            self.denied('student1','bookings',dict(self.req,people=v),422)
        for a,b in [('09:00','09:00'),('14:00','11:00'),('20:00','01:00'),('03:30','07:15'),('xx','18:00')]:
            self.denied('student1','bookings',dict(self.req,start=a,end=b),422)
        self.denied('student1','bookings',dict(self.req,date='2027-02-31'),422)
        self.denied('student1','bookings',dict(self.req,student_id=2),403)
        self.denied('','bookings',self.req,401)
        self.denied('teacher','bookings',self.req,403)
        create=lambda:self.send('student1','bookings',self.req,None)[0]
        self.assertEqual(sorted(race(create,create)),[200,409])
        row=self.get('student1','bookings')[0]
        self.assertEqual((row['people'],row['status']),(1,'pending'))
        self.book('student2')
        for approved in (False,True):
            if approved:self.act(row['id'])
            for a,b in [('10:00','11:00'),('10:30','11:30'),('09:00','12:00')]:
                self.denied('student1','bookings',dict(self.req,start=a,end=b),409)
        self.book(start='11:00',end='12:00',people=3)
        self.restart()
        self.assertEqual(len(self.get('student1','bookings')),2)
    def test_05_cancel(self):
        i=self.book()
        self.denied('student2',f'bookings/{i}/cancel',{},403)
        cancel=lambda:self.send('student1',f'bookings/{i}/cancel',{},None)[0]
        self.assertEqual(sorted(race(cancel,cancel)),[200,409])
        self.denied('teacher',f'bookings/{i}/approve',{},409)
        self.denied('student1',f'bookings/{i}/cancel',{},409)
        j=self.book()
        results=race(lambda:self.send('teacher',f'bookings/{j}/approve',{},None)[0],
                     lambda:self.send('student1',f'bookings/{j}/cancel',{},None)[0])
        self.assertIn(results,[[200,200],[409,200]])
        self.restart()
        for row in self.get('student1','bookings'):
            self.assertEqual(row['status'],'cancelled')
            self.assertEqual(sum(h['status']=='cancelled' for h in row['history']),1)
        self.assertFalse(self.get('student2',self.cal)['busy'])
        k=self.book()
        with contextlib.closing(sqlite3.connect(self.db)) as db,db:
            db.execute("UPDATE bookings SET date=date('now','localtime'),start=strftime('%H:%M','now','localtime') WHERE id=?",(k,))
        self.denied('student1',f'bookings/{k}/cancel',{},409)
        with contextlib.closing(sqlite3.connect(self.db)) as db,db:db.execute("UPDATE bookings SET date='2001-01-01' WHERE id=?",(k,))
        self.denied('student1',f'bookings/{k}/cancel',{},409)
    def test_06_decisions(self):
        i=self.book()
        self.denied('teacher',f'bookings/{i}/reject',{'reason':' '},422)
        self.act(i,'reject',reason='maintenance')
        self.denied('teacher',f'bookings/{i}/approve',{},409)
        self.denied('student1',f'bookings/{i}/cancel',{},409)
        self.assertFalse(self.get('student1',self.cal)['busy'])
        j,k=self.book(),self.book('student2',start='10:30')
        def approve(n):return self.send('teacher',f'bookings/{n}/approve',{},None)[0]
        pair=race(lambda:approve(j),lambda:approve(k))
        self.assertEqual(sorted(pair),[200,409])
        saved=self.get('teacher','bookings')
        self.assertEqual(saved[-1]['history'][-1]['note'],'maintenance')
        self.assertEqual(sum(r['status']=='approved' for r in saved),1)
        cal=self.get('student1',self.cal)
        self.restart()
        self.assertEqual(saved,self.get('teacher','bookings'))
        self.assertEqual(cal,self.get('student1',self.cal))
        for n in [j,k]:self.denied('teacher',f'bookings/{n}/approve',{},409)
    def test_07_consistency(self):
        i=self.book(people=9)
        result=race(lambda:self.send('teacher',f'bookings/{i}/approve',{},None)[0],
                    lambda:self.send('lab','labs',dict(self.lab,enabled=True,capacity=8),None)[0])
        self.assertEqual(sorted(result),[200,409])
        self.restart()
        row=self.get('teacher','bookings')[0]
        lab=self.get('lab','labs')[0]
        self.assertIn((row['status'],lab['capacity']),[('approved',10),('pending',8)])
        self.assertEqual(len(row['history']),2 if row['status']=='approved' else 1)
    def test_08_frontend(self):
        for path,expected in [('/',b'LabFlow'),('/ui.js',b"api('bookings'"),('/ui.css',b'.shell')]:
            h=http.client.HTTPConnection('127.0.0.1',self.port,timeout=4)
            h.request('GET',path)
            r=h.getresponse()
            self.assertEqual(r.status,200)
            self.assertIn(expected,r.read())
            h.close()
if __name__=='__main__':unittest.main(verbosity=2)

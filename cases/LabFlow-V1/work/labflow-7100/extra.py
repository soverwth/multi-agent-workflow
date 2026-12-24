"""Boundary checks against the exported LabFlow build. Pass extracted project root as argv[1]."""
import sys,os,unittest,sqlite3,contextlib,datetime,http.client
from pathlib import Path
here=Path(__file__).resolve().parent
base=Path(sys.argv[1] if len(sys.argv)>1 else here/'export-test').resolve()
sys.path.insert(0,str(base/'backend'))
import test_api as suite
class Extra(suite.Web):
 def test_09_ownership(self):
    self.denied('teacher','users',None,403)
    self.denied('admin','labs',{},403)
    self.denied('student1','labs',{},403)
    self.denied('lab','users',{},403)
    self.denied('admin','bookings',None,403)
    self.denied('lab','bookings/1/approve',{},403)
    i=self.book()
    self.denied('student1',f'bookings/{i}/approve',{},403)
    self.denied('student2',f'bookings/{i}/cancel',{},403)
    self.denied('student2',f'bookings/{i}/reject',{},403)
    self.assertEqual(self.get('student2','bookings'),[])
    self.act(i)
    rows=self.get('teacher','bookings')
    j=next(u for u in self.get('admin','users') if u['username']=='teacher')
    self.post('admin','users',dict(id=j['id'],role='lab',enabled=True))
    self.denied('teacher','bookings',None,401)
    self.restart()
    self.denied('teacher','me',None,401)
    self.login('teacher')
    self.denied('teacher','bookings',None,403)
    self.change(capacity=10)
    self.assertEqual(rows,self.get('student1','bookings'))
    self.assertEqual(rows[0]['history'][-1]['actor'],j['id'])
 def test_10_old_and_pending(self):
    i=self.book()
    self.act(i)
    with contextlib.closing(sqlite3.connect(self.db)) as db,db:
        db.execute("UPDATE bookings SET date='2020-01-01' WHERE id=?",(i,))
    self.change(opens='11:00')
    self.change(opens='08:00')
    j=self.book()
    self.post('lab','labs',dict(self.lab,enabled=False))
    self.denied('teacher',f'bookings/{j}/approve',{},409)
    self.change()
    self.act(j)
    k=self.book('student2',start='14:00',end='15:00',people=9)
    self.change(capacity=8)
    self.denied('teacher',f'bookings/{k}/approve',{},409)
    self.assertEqual(self.get('student2','bookings')[0]['status'],'pending')
    self.change()
    self.act(k)
    for bad in [dict(capacity=8),dict(closes='14:30'),dict(enabled=False)]:
        self.denied('lab','labs',{**self.lab,'enabled':True,**bad},409)
    self.restart()
    self.assertEqual(len(self.get('student2',self.cal)['busy']),2)
    for path in ('/api/labs','/api/users'):
        h=http.client.HTTPConnection('127.0.0.1',self.port,timeout=4)
        h.request('DELETE',path,headers={'X-Lab-Session':self.s['admin']})
        self.assertEqual(h.getresponse().status,501)
        h.close()
 def test_11_overlap_conflict(self):
    self.act(self.book(),'cancel','student1')
    i=self.book()
    self.act(i,'reject',reason='change')
    j=self.book()
    for s,e in [('10:00','11:00'),('09:59','10:01'),('09:30','11:30')]:
        self.denied('student1','bookings',dict(self.req,start=s,end=e),409)
    self.act(j)
    self.book(start='09:00',end='10:00')
    self.book(start='11:00',end='12:00')
    self.denied('student2','bookings',dict(self.req,start='10:30'),409)
    self.restart()
    self.denied('student2','bookings',self.req,409)
    self.denied('teacher',f'bookings/{j}/approve',{},409)
    self.assertEqual(len(self.get('student1','bookings')),5)
 def test_12_parallel(self):
    def create(s,e):return self.send('student1','bookings',dict(self.req,start=s,end=e),None)[0]
    self.assertEqual(sorted(suite.race(lambda:create('10:00','11:00'),lambda:create('10:30','11:30'))),[200,409])
    i=self.get('teacher','bookings')[0]['id']
    reject=lambda:self.send('teacher',f'bookings/{i}/reject',{'reason':'reschedule'},None)[0]
    self.assertEqual(sorted(suite.race(reject,reject)),[200,409])
    self.assertEqual(len(self.get('student1','bookings')[0]['history']),2)
    changes=lambda:self.send('lab','labs',dict(self.lab,enabled=True,capacity=12),None)[0]
    self.assertEqual(suite.race(changes,changes),[200,200])
    self.restart()
    self.assertEqual(self.get('lab','labs')[0]['capacity'],12)
    self.assertEqual(len(self.get('teacher','bookings')),1)
if __name__=='__main__':
 tests=unittest.TestSuite(Extra(n) for n in vars(Extra) if n.startswith('test_'))
 if not unittest.TextTestRunner(verbosity=2).run(tests).wasSuccessful():sys.exit(1)

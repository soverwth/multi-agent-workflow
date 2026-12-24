import sqlite3

class E(Exception):
 def __init__(self,code,message):
  super().__init__(message);self.code=code

class ApprovalService:
 def __init__(self,db):
  self.db=db;db.row_factory=sqlite3.Row
 def _teacher(self,user):
  if not user:raise E(401,'login required')
  if user.get('role')!='teacher':raise E(403,'teacher required')
 def pending(self,user):
  self._teacher(user)
  return self.db.execute("SELECT * FROM reservations WHERE status='pending' ORDER BY id").fetchall()
 def detail(self,user,rid):
  if not user:raise E(401,'login required')
  r=self.db.execute('SELECT * FROM reservations WHERE id=?',(rid,)).fetchone()
  if not r:raise E(404,'not found')
  if user.get('role')!='teacher' and not user.get('can_view') and not (user.get('role')=='student' and user.get('id')==r['student_id']):raise E(403,'forbidden')
  h=self.db.execute('SELECT * FROM approval_history WHERE reservation_id=? ORDER BY id',(rid,)).fetchall()
  return {'reservation':dict(r),'history':[dict(x) for x in h]}
 def decide(self,user,rid,approve,reason=None):
  self._teacher(user)
  reason=str(reason or '').strip()
  if not approve and (not reason or not any(c.isalnum() for c in reason)):raise E(422,'valid rejection reason required')
  try:
   self.db.execute('BEGIN IMMEDIATE')
   r=self.db.execute('SELECT * FROM reservations WHERE id=?',(rid,)).fetchone()
   if not r:raise E(404,'not found')
   if r['status']!='pending':raise E(409,'invalid state')
   if approve:
    l=self.db.execute('SELECT * FROM labs WHERE id=?',(r['lab_id'],)).fetchone()
    valid=l and l['enabled'] and r['people']<=l['capacity'] and r['start_at']<r['end_at'] and l['open_start']<=r['start_at'][11:19] and r['end_at'][11:19]<=l['open_end']
    if not valid:raise E(409,'laboratory constraints changed')
    clash=self.db.execute("SELECT 1 FROM reservations WHERE lab_id=? AND id<>? AND status='approved' AND start_at<? AND end_at>? LIMIT 1",(r['lab_id'],rid,r['end_at'],r['start_at'])).fetchone()
    if clash:raise E(409,'approved reservation overlap')
    status='approved'
   else:status='rejected'
   cur=self.db.execute("UPDATE reservations SET status=?,approval_reason=? WHERE id=? AND status='pending'",(status,reason,rid))
   if cur.rowcount!=1:raise E(409,'invalid state')
   self.db.execute('INSERT INTO approval_history(reservation_id,action,reason,actor_id) VALUES(?,?,?,?)',(rid,status,reason,user['id']))
   self.db.commit()
  except:
   self.db.rollback();raise
  return self.detail(user,rid)
 def calendar(self,user,lab_id,start,end):
  if not user:raise E(401,'login required')
  return self.db.execute("SELECT * FROM reservations WHERE lab_id=? AND status='approved' AND start_at<? AND end_at>? ORDER BY start_at",(lab_id,end,start)).fetchall()

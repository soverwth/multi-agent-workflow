import sqlite3
from datetime import datetime

class BookingError(Exception):
 def __init__(self,status,message):
  super().__init__(message)
  self.status=status

class BookingService:
 def __init__(self,db):
  self.db=db
  self.db.row_factory=sqlite3.Row

 def create(self,actor,data):
  data=data or {}
  if not actor:
   raise BookingError(401,'login required')
  if actor.get('role')!='student' or data.get('student_id')!=actor.get('id'):
   raise BookingError(403,'students may only apply for themselves')
  people=data.get('people',1)
  if type(people) is not int or people<1:
   raise BookingError(422,'people must be a positive integer')
  try:
   lab_id=data['lab_id']
   day,start,end=(data[k] for k in ('date','start','end'))
   formats=((day,'%Y-%m-%d'),(start,'%H:%M'),(end,'%H:%M'))
   if any(datetime.strptime(v,f).strftime(f)!=v for v,f in formats):
    raise ValueError
   if start>=end:
    raise ValueError
  except (KeyError,TypeError,ValueError):
   raise BookingError(422,'invalid date, time or parameters') from None
  db=self.db
  try:
   db.execute('BEGIN IMMEDIATE')
   lab=db.execute('SELECT enabled,capacity,opens,closes FROM labs WHERE id=?',(lab_id,)).fetchone()
   if lab is None:
    raise BookingError(422,'unknown lab')
   if not lab['enabled']:
    raise BookingError(409,'lab disabled')
   if people>lab['capacity']:
    raise BookingError(422,'people exceed current capacity')
   if start<lab['opens'] or end>lab['closes']:
    raise BookingError(422,'outside opening hours')
   clash=db.execute("SELECT 1 FROM bookings WHERE student_id=? AND lab_id=? AND date=? AND status IN ('pending','approved') AND start<? AND end>? LIMIT 1",(actor['id'],lab_id,day,end,start)).fetchone()
   if clash:
    raise BookingError(409,'overlapping active booking')
   cur=db.execute("INSERT INTO bookings(student_id,lab_id,date,start,end,people,reason,status) VALUES(?,?,?,?,?,?,?,'pending')",(actor['id'],lab_id,day,start,end,people,data.get('reason','')))
   row=db.execute('SELECT * FROM bookings WHERE id=?',(cur.lastrowid,)).fetchone()
   db.commit()
   return dict(row)
  except:
   db.rollback()
   raise

 def mine(self,actor):
  if not actor:
   raise BookingError(401,'login required')
  if actor.get('role')!='student':
   raise BookingError(403,'student required')
  rows=self.db.execute('SELECT * FROM bookings WHERE student_id=? ORDER BY date,start,id',(actor['id'],)).fetchall()
  return [dict(row) for row in rows]

 def approved_occupancy(self,lab_id,day):
  rows=self.db.execute("SELECT * FROM bookings WHERE lab_id=? AND date=? AND status='approved' ORDER BY start",(lab_id,day)).fetchall()
  return [dict(row) for row in rows]

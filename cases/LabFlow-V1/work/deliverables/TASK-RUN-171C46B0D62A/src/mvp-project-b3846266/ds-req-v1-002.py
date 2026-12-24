from datetime import datetime as D

class E(Exception):
 def __init__(self,code,message):
  super().__init__(message);self.code=code

def dt(value):
 try:return D.fromisoformat(value)
 except (TypeError,ValueError):raise E(422,"invalid datetime")

def capacity_ok(bookings,limit):
 events=[]
 for b in bookings:events += [(b["start"],b["seats"]),(b["end"],-b["seats"])]
 used=0
 for _,change in sorted(events):
  used+=change
  if used>limit:return False
 return True

class Labs:
 def __init__(self,persist=lambda kind,value:None):
  self.labs={};self.bookings=[];self.persist=persist
 def configure(self,actor,lab,name,enabled,opens,closes,capacity,now):
  if actor!="lab_admin":raise E(403,"lab admin required")
  if lab not in self.labs:raise E(422,"unknown lab")
  try:
   start=D.strptime(opens,"%H:%M");end=D.strptime(closes,"%H:%M")
   valid=isinstance(name,str) and bool(name.strip()) and type(enabled) is bool and type(capacity) is int and capacity>0
  except (TypeError,ValueError):raise E(422,"invalid configuration")
  if not valid or start>=end:raise E(422,"invalid configuration")
  now=dt(now)
  future=[b for b in self.bookings if b["lab"]==lab and b["status"]=="approved" and dt(b["start"])>=now]
  for b in future:
   s,e=dt(b["start"]),dt(b["end"])
   if not enabled or s.strftime("%H:%M")<opens or e.strftime("%H:%M")>closes:
    raise E(409,"approved booking conflict")
  if not capacity_ok(future,capacity):raise E(409,"approved booking conflict")
  cfg={"id":lab,"name":name,"enabled":enabled,"opens":opens,"closes":closes,"capacity":capacity}
  self.persist("lab",cfg)
  self.labs[lab]=cfg
  return cfg
 def validate(self,c,b,now):
  s,e=dt(b["start"]),dt(b["end"]);now=dt(now)
  if s<now or e<=s or s.date()!=e.date() or type(b["seats"]) is not int or b["seats"]<1:
   raise E(422,"invalid booking")
  if not c["enabled"]:raise E(409,"lab disabled")
  if s.strftime("%H:%M")<c["opens"] or e.strftime("%H:%M")>c["closes"] or b["seats"]>c["capacity"]:
   raise E(409,"booking conflicts with configuration")
 def request(self,lab,start,end,seats,now):
  c=self.labs[lab]
  b={"id":str(len(self.bookings)+1),"lab":lab,"start":start,"end":end,"seats":seats,"status":"pending"}
  self.validate(c,b,now)
  approved=[x for x in self.bookings if x["lab"]==lab and x["status"]=="approved"]
  if not capacity_ok(approved+[b],c["capacity"]):raise E(409,"capacity exceeded")
  self.persist("booking",b);self.bookings.append(b);return b
 def approve(self,booking_id,now):
  b=next(x for x in self.bookings if x["id"]==booking_id)
  if b["status"]!="pending":return False
  c=self.labs[b["lab"]]
  try:
   self.validate(c,b,now)
   approved=[x for x in self.bookings if x["lab"]==b["lab"] and x["status"]=="approved"]
   if not capacity_ok(approved+[b],c["capacity"]):raise E(409,"capacity exceeded")
  except E:return False
  changed=dict(b,status="approved");self.persist("booking",changed)
  self.bookings[self.bookings.index(b)]=changed;return True
 def calendar(self,lab):
  return {"lab":self.labs[lab],"bookings":[b for b in self.bookings if b["lab"]==lab]}
 def history(self,lab):
  return [b for b in self.bookings if b["lab"]==lab]

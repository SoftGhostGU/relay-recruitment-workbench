import datetime as dt
import os,time,uuid
import jwt
from app import db,init
def token():
 n=int(time.time())
 return jwt.encode({'sub':'DEMO-017','name':'Alex Rivera','role':'manager','aud':'workbench','iss':'recruitment-demo','iat':n,'exp':n+3600},os.environ['EMPLOYEE_JWT_SECRET'],algorithm='HS256')
def seed():
 init()
 with db() as c:
  for index,n in enumerate(['Cedar Gate','North Dock','Loft Park']):
   sid=uuid.uuid5(uuid.NAMESPACE_DNS,'relay-fixture:'+n)
   c.execute('INSERT INTO stations VALUES(%s,%s,%s,%s,%s,14) ON CONFLICT DO NOTHING',(sid,n,['north','east','west'][index],33.0+index*.1,121.0))
   for day in [1,2,4]:
    when=(dt.datetime.now(dt.timezone.utc)+dt.timedelta(days=day)).replace(hour=9+index,minute=0,second=0,microsecond=0)
    c.execute('INSERT INTO slots VALUES(%s,%s,5,5) ON CONFLICT DO NOTHING',(sid,when))
   for i in range(4):
    ident=f'fixture-{index:02d}{i:03d}'
    c.execute('INSERT INTO candidates(id,name_token,phone_token,area_text,source_channel,station_id,status,summary,interest,screening) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',(uuid.uuid5(uuid.NAMESPACE_DNS,ident),ident,ident,['North','East','West'][index],['QR poster','Referral','Open day'][i%3],sid,['complete','collecting','handoff','new'][i],['Available on weekday mornings. Asked about the next interview slot.','Has started registration. Availability is not yet confirmed.','Requested a human callback about the application.','New lead awaiting first contact.'][i],['hot','warm','warm','cold'][i],['pass','review','review','review'][i]))
if __name__=='__main__':seed()

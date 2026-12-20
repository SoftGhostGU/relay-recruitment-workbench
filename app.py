import os, csv, io, json, hashlib, hmac, math, uuid, datetime as dt
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
import httpx, jwt, psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from fastapi import FastAPI, HTTPException, Depends, Body, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ConfigDict
from openpyxl import load_workbook

ROOT=Path(__file__).parent
STATES=('new','collecting','complete','booked','interviewed','hired','rejected','handoff')
MOVES={'new':{'collecting','handoff','rejected'},'collecting':{'complete','handoff','rejected'},'complete':{'booked','handoff','rejected'},'booked':{'complete','interviewed','handoff','rejected'},'interviewed':{'hired','rejected','handoff'},'hired':set(),'rejected':set(),'handoff':{'collecting','complete','rejected'}}
def uid():return uuid.uuid4()
def db(): return psycopg.connect(os.environ['DATABASE_URL'],row_factory=dict_row)
def fail(status,code,message): raise HTTPException(status,{'code':code,'message':message})
def require_transition(src,dst):
 if dst not in MOVES.get(src,()): fail(409,'invalid_transition',f'{src} cannot change to {dst}')
def init():
 with db() as c:c.execute((ROOT/'schema.sql').read_text())
@asynccontextmanager
async def startup(app):
 init()
 yield
app=FastAPI(title='Rider Operations Workbench',version='0.1.0',lifespan=startup)
@app.exception_handler(HTTPException)
async def http_error(req,e):return JSONResponse(status_code=e.status_code,content=e.detail if isinstance(e.detail,dict) else {'code':'request_denied','message':str(e.detail)})
from fastapi.exceptions import RequestValidationError
@app.exception_handler(RequestValidationError)
async def validation(req,e):return JSONResponse(status_code=422,content={'code':'invalid_request','message':'; '.join('.'.join(map(str,x['loc']))+': '+x['msg'] for x in e.errors())})
bearer=HTTPBearer(auto_error=False)
def employee(creds:HTTPAuthorizationCredentials|None=Depends(bearer)):
 if not creds: fail(401,'token_required','Sign in with an employee token')
 try:
  p=jwt.decode(creds.credentials,os.environ['EMPLOYEE_JWT_SECRET'],algorithms=['HS256'],audience='workbench',issuer='recruitment-demo',options={'require':['sub','exp','iat']})
 except jwt.PyJWTError:fail(401,'invalid_token','Invalid or expired employee token')
 if p.get('role') not in ('recruiter','manager'):fail(403,'forbidden','Employee role required')
 return p
def event(c,kind,**payload):
 eid=uid();c.execute('INSERT INTO outbox(id,kind,payload) VALUES(%s,%s,%s)',(eid,kind,Jsonb(payload)));return eid
def record(c,e,cid,action,**detail):c.execute('INSERT INTO audit(actor,candidate_id,action,detail) VALUES(%s,%s,%s,%s)',(e['sub'],cid,action,Jsonb(detail)))
def mask(row):
 # Integrate with Task 5's masked-display output; the fixture never stores real contact details.
 return {**row,'name':'Candidate '+row['name_token'][-5:], 'phone':'***-***-'+hashlib.sha256(row['phone_token'].encode()).hexdigest()[-4:]}
def locked(c,cid):
 r=c.execute('SELECT * FROM candidates WHERE id=%s FOR UPDATE',(cid,)).fetchone()
 if not r:fail(404,'not_found','Candidate not found')
 return r
class Lead(BaseModel):
 model_config=ConfigDict(extra='forbid')
 name_token:str=Field(min_length=4,max_length=120)
 phone_token:str=Field(min_length=4,max_length=120)
 area_text:str=Field(default='',max_length=100)
 source_channel:str=Field(default='fixture',max_length=80)
 birth_ym:str|None=Field(default=None,pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
 job_type:Literal['fulltime','parttime','undecided']='undecided'
 has_ebike:bool|None=None
 start_text:str|None=None
 experience_text:str|None=None
 health_cert:Literal['none','holding','processing','unknown']='unknown'
 consent_version:str|None=None
 consent_at:dt.datetime|None=None
 retention_until:dt.datetime|None=None
 station_id:uuid.UUID|None=None
class ImportRequest(BaseModel):
 leads:list[Lead]=Field(min_length=1,max_length=500)
 rule:Literal['station','region','round_robin']='round_robin'
def import_leads(body):
 count=0
 with db() as c:
  stations=c.execute('SELECT * FROM stations ORDER BY name,id').fetchall()
  if not stations:fail(409,'stations_required','Create at least one station')
  for l in body.leads:
   d=l.model_dump()
   if body.rule=='station':
    chosen=next((s for s in stations if s['id']==l.station_id),None)
    if not chosen:fail(422,'invalid_station','Station rule requires a known station')
   elif body.rule=='region':
    chosen=next((s for s in stations if s['region'].lower()==l.area_text.lower()),None)
    if not chosen: fail(422,'invalid_region','No station matches lead region')
   else:
    n=c.execute("INSERT INTO assignments VALUES ('round_robin',0) ON CONFLICT(key) DO UPDATE SET n=assignments.n+1 RETURNING n").fetchone()['n']
    chosen=stations[n%len(stations)]
   d.update(id=uid(),station_id=chosen['id'],assignee='desk-'+chosen['region'].lower())
   keys=list(d)
   saved=c.execute('INSERT INTO candidates('+','.join(keys)+') VALUES('+','.join(['%s']*len(keys))+') ON CONFLICT(phone_token) DO NOTHING RETURNING id',list(d.values())).fetchone()
   if saved:
    count+=1;event(c,'candidate.created',candidate_id=str(saved['id']))
 return {'inserted':count,'duplicates':len(body.leads)-count}
@app.get('/health')
def health():
 with db() as c:return {'status':'ok','database':c.execute('SHOW server_version').fetchone()['server_version']}
api='/api/v1'
@app.get(api+'/me')
def me(e=Depends(employee)):return {'name':e.get('name',e['sub']),'employee_id':e['sub'],'role':e['role']}
@app.post(api+'/leads/import')
def leads(body:ImportRequest,e=Depends(employee)):return import_leads(body)
@app.post(api+'/leads/import-file')
def lead_file(file:bytes=Body(media_type='application/octet-stream',max_length=5_000_000),kind:Literal['csv','xlsx']='csv',rule:Literal['station','region','round_robin']='round_robin',e=Depends(employee)):
 try:
  if kind=='csv':rows=list(csv.DictReader(io.StringIO(file.decode('utf-8-sig'))))
  else:
   book=load_workbook(io.BytesIO(file),read_only=True,data_only=True);it=book.active.values;headers=next(it);rows=[dict(zip(headers,row)) for row in it];book.close()
  data=ImportRequest(leads=[{k:v for k,v in row.items() if k is not None and v not in ('',None)} for row in rows],rule=rule)
 except (ValueError,KeyError,LookupError,OSError,TypeError) as err:fail(422,'bad_import','Could not read or validate the import')
 return import_leads(data)
@app.get(api+'/candidates')
def candidates(status:Literal[*STATES]|None=None,q:str='',station_id:uuid.UUID|None=None,e=Depends(employee)):
 with db() as c:
  rows=c.execute("SELECT * FROM candidates WHERE (%s::text IS NULL OR status=%s) AND (%s::uuid IS NULL OR station_id=%s) AND (source_channel ILIKE %s OR area_text ILIKE %s OR right(name_token,5) ILIKE %s) ORDER BY created_at DESC,id LIMIT 200",(status,status,station_id,station_id,*(['%'+q[:100]+'%']*3))).fetchall()
 return [mask(r) for r in rows]
@app.get(api+'/candidates/{cid}')
def candidate(cid:uuid.UUID,e=Depends(employee)):
 with db() as c:
  row=locked(c,cid)
  history=c.execute("SELECT actor,action,detail,created_at FROM audit WHERE candidate_id=%s ORDER BY id DESC LIMIT 30",(cid,)).fetchall()
 return {**mask(row),'history':history}
class Profile(BaseModel):
 area_text:str|None=None
 experience_text:str|None=None
 summary:str|None=None
 interest:Literal['hot','warm','cold']|None=None
 screening:Literal['pass','review']|None=None
@app.patch(api+'/candidates/{cid}')
def profile(cid:uuid.UUID,body:Profile,e=Depends(employee)):
 edits=body.model_dump(exclude_none=True)
 with db() as c:
  locked(c,cid)
  if edits:
   c.execute('UPDATE candidates SET '+','.join(k+'=%s' for k in edits)+',updated_at=now() WHERE id=%s',[*edits.values(),cid]);record(c,e,cid,'profile_update',fields=list(edits));event(c,'candidate.updated',candidate_id=str(cid),fields=list(edits))
 return candidate(cid,e)
class StatusChange(BaseModel):
 status:Literal[*STATES]
 reason:str=''
def set_state(c,e,row,dst,reason=''):
 require_transition(row['status'],dst)
 if dst=='rejected' and not reason.strip():fail(422,'reason_required','Enter a rejection reason')
 cid=row['id'];c.execute('UPDATE candidates SET status=%s,updated_at=now() WHERE id=%s',(dst,cid));record(c,e,cid,'status',previous=row['status'],status=dst,reason=reason.strip())
 event(c,'candidate.updated',candidate_id=str(cid),status=dst)
 if dst=='complete':event(c,'candidate.completed',candidate_id=str(cid))
 if dst=='handoff':event(c,'handoff.requested',candidate_id=str(cid))
@app.post(api+'/candidates/{cid}/status')
def status(cid:uuid.UUID,body:StatusChange,e=Depends(employee)):
 if body.status=='booked':fail(409,'booking_required','Use the booking endpoint')
 with db() as c:
  r=locked(c,cid)
  if r['status']=='booked' and body.status in ('complete','handoff','rejected'):fail(409,'cancel_first','Cancel the live booking first')
  set_state(c,e,r,body.status,body.reason)
  if body.status=='interviewed':c.execute("UPDATE bookings SET status='done' WHERE candidate_id=%s AND status='booked'",(cid,))
 return {'id':cid,'status':body.status}
class Reason(BaseModel):
 reason:str=Field(min_length=3,max_length=240)
@app.post(api+'/candidates/{cid}/phone')
def phone(cid:uuid.UUID,body:Reason,e=Depends(employee)):
 if not body.reason.strip() or len(body.reason.strip())<3:fail(422,'reason_required','Enter a reason')
 with db() as c:
  row=locked(c,cid);record(c,e,cid,'fixture_vault_detokenize',reason=body.reason)
 # Local-only Task 5 fixture. No real telephone number is displayed or cached.
 if os.environ.get('ENABLE_SYNTHETIC_VAULT')!='1':fail(503,'vault_not_configured','Configure the approved vault adapter before enabling reveal')
 suffix=hashlib.sha256(row['phone_token'].encode()).hexdigest()[-4:]
 return JSONResponse({'value':'FIXTURE-'+suffix},headers={'Cache-Control':'no-store, max-age=0','Pragma':'no-cache'})
class Station(BaseModel):
 id:uuid.UUID=Field(default_factory=uid)
 name:str
 region:str
 lat:float=Field(ge=-90,le=90)
 lng:float=Field(ge=-180,le=180)
 open_quota:int=Field(ge=0)
class Slot(BaseModel):
 slot_start:dt.datetime
 capacity:int=Field(ge=1,le=1000)
@app.put(api+'/stations')
def station_put(body:Station,e=Depends(employee)):
 if e['role']!='manager':fail(403,'manager_required','Manager permission required')
 with db() as c:c.execute('INSERT INTO stations VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO UPDATE SET name=EXCLUDED.name,region=EXCLUDED.region,lat=EXCLUDED.lat,lng=EXCLUDED.lng,open_quota=EXCLUDED.open_quota',tuple(body.model_dump().values()))
 return body
@app.put(api+'/stations/{sid}/slots')
def slot_put(sid:uuid.UUID,body:Slot,e=Depends(employee)):
 if e['role']!='manager':fail(403,'manager_required','Manager permission required')
 with db() as c:
  if not c.execute('SELECT id FROM stations WHERE id=%s',(sid,)).fetchone():fail(404,'not_found','Station not found')
  row=c.execute('SELECT * FROM slots WHERE station_id=%s AND slot_start=%s FOR UPDATE',(sid,body.slot_start)).fetchone()
  used=row['capacity']-row['remaining'] if row else 0
  if body.capacity<used:fail(409,'already_booked','Capacity cannot fall below existing use')
  c.execute('INSERT INTO slots VALUES(%s,%s,%s,%s) ON CONFLICT(station_id,slot_start) DO UPDATE SET capacity=EXCLUDED.capacity,remaining=EXCLUDED.remaining',(sid,body.slot_start,body.capacity,body.capacity-used))
 return {'remaining':body.capacity-used}
@app.get(api+'/stations')
def stations(e=Depends(employee),lat:float=0,lng:float=0):
 with db() as c:
  ss=c.execute('SELECT * FROM stations').fetchall()
  for s in ss:
   s['slots']=c.execute('SELECT slot_start,capacity,remaining FROM slots WHERE station_id=%s AND slot_start>=now() ORDER BY slot_start',(s['id'],)).fetchall()
   ds=math.sin(math.radians(s['lat']-lat)/2)**2+math.cos(math.radians(lat))*math.cos(math.radians(s['lat']))*math.sin(math.radians(s['lng']-lng)/2)**2
   s['distance_km']=round(12742*math.asin(math.sqrt(max(0,min(1,ds)))),2)
  return sorted(ss,key=lambda s:(not bool(s['open_quota'] and any(x['remaining'] for x in s['slots'])),s['distance_km'],-s['open_quota'],s['name']))
class Book(BaseModel):
 candidate_id:uuid.UUID
 station_id:uuid.UUID
 slot_start:dt.datetime
def reserve(c,sid,when):
 if when.tzinfo is None or when<=dt.datetime.now(dt.timezone.utc):fail(422,'invalid_time','Slot requires a future timestamp with timezone')
 if not c.execute('UPDATE stations SET open_quota=open_quota-1 WHERE id=%s AND open_quota>0 RETURNING id',(sid,)).fetchone():fail(409,'quota_full','No station quota remains')
 if not c.execute('UPDATE slots SET remaining=remaining-1 WHERE station_id=%s AND slot_start=%s AND remaining>0 RETURNING remaining',(sid,when)).fetchone():fail(409,'slot_full','No place remains in the slot')
def release(c,sid,when):
 c.execute('UPDATE stations SET open_quota=open_quota+1 WHERE id=%s',(sid,));c.execute('UPDATE slots SET remaining=remaining+1 WHERE station_id=%s AND slot_start=%s',(sid,when))
@app.post(api+'/bookings',status_code=201)
def book(body:Book,e=Depends(employee)):
 with db() as c:
  cand=locked(c,body.candidate_id);require_transition(cand['status'],'booked')
  reserve(c,body.station_id,body.slot_start);bid=uid()
  c.execute('INSERT INTO bookings(id,candidate_id,station_id,slot_start) VALUES(%s,%s,%s,%s)',(bid,body.candidate_id,body.station_id,body.slot_start))
  c.execute('UPDATE candidates SET station_id=%s WHERE id=%s',(body.station_id,body.candidate_id))
  set_state(c,e,cand,'booked');event(c,'booking.created',booking_id=str(bid),candidate_id=str(body.candidate_id))
 return {'id':bid,**body.model_dump(),'status':'booked'}
class ChangeSlot(BaseModel):
 station_id:uuid.UUID
 slot_start:dt.datetime
def find_booking(c,bid):
 b=c.execute('SELECT * FROM bookings WHERE id=%s',(bid,)).fetchone()
 if not b:fail(404,'not_found','Booking not found')
 cand=locked(c,b['candidate_id'])
 b=c.execute('SELECT * FROM bookings WHERE id=%s FOR UPDATE',(bid,)).fetchone()
 if b['status']!='booked':fail(409,'inactive_booking','Booking is no longer active')
 return b,cand
@app.delete(api+'/bookings/{bid}')
def cancel(bid:uuid.UUID,e=Depends(employee)):
 with db() as c:
  b,cand=find_booking(c,bid);release(c,b['station_id'],b['slot_start']);c.execute("UPDATE bookings SET status='cancelled' WHERE id=%s",(bid,))
  set_state(c,e,cand,'complete');event(c,'booking.cancelled',booking_id=str(bid),candidate_id=str(cand['id']))
 return {'id':bid,'status':'cancelled'}
@app.patch(api+'/bookings/{bid}')
def reschedule(bid:uuid.UUID,body:ChangeSlot,e=Depends(employee)):
 with db() as c:
  b,cand=find_booking(c,bid)
  if (b['station_id'],b['slot_start'])==(body.station_id,body.slot_start):return b
  for x in sorted({body.station_id,b['station_id']}):c.execute('SELECT id FROM stations WHERE id=%s FOR UPDATE',(x,))
  release(c,b['station_id'],b['slot_start']);reserve(c,body.station_id,body.slot_start)
  c.execute('UPDATE bookings SET station_id=%s,slot_start=%s WHERE id=%s',(body.station_id,body.slot_start,bid))
  c.execute('UPDATE candidates SET station_id=%s,updated_at=now() WHERE id=%s',(body.station_id,cand['id']))
  record(c,e,cand['id'],'reschedule',booking_id=str(bid));event(c,'booking.cancelled',booking_id=str(bid),candidate_id=str(cand['id']),reason='reschedule');event(c,'booking.created',booking_id=str(bid),candidate_id=str(cand['id']),reason='reschedule')
 return {**b,**body.model_dump()}
@app.get(api+'/bookings')
def bookings(start:dt.datetime,end:dt.datetime,e=Depends(employee)):
 with db() as c:return c.execute('SELECT * FROM bookings WHERE slot_start>=%s AND slot_start<%s ORDER BY slot_start,id LIMIT 500',(start,end)).fetchall()
def send_outbox(url,key,client):
 with db() as c:
  row=c.execute('SELECT * FROM outbox WHERE sent_at IS NULL AND available_at<=now() ORDER BY available_at,id FOR UPDATE SKIP LOCKED LIMIT 1').fetchone()
  if not row:return None
  eid=str(row['id']); body=json.dumps({'id':eid,'type':row['kind'],'data':row['payload']},sort_keys=True,separators=(',',':')).encode()
  headers={'Content-Type':'application/json','X-Event-Id':eid,'Idempotency-Key':eid,'X-Webhook-Signature':'sha256='+hmac.new(key.encode(),body,hashlib.sha256).hexdigest()}
  try:ok=client.post(url,content=body,headers=headers,timeout=4).is_success
  except httpx.HTTPError:ok=False
  c.execute('UPDATE outbox SET attempts=attempts+1,sent_at=CASE WHEN %s THEN now() ELSE NULL END,available_at=now()+%s*interval \'1 second\' WHERE id=%s',(ok,min(300,2**min(8,row['attempts']+1)),row['id']))
  return ok

@app.post('/fixture-session')
def fixture_session():
 if os.getenv('ENABLE_SYNTHETIC_VAULT')!='1':fail(404,'not_found','Fixture session is disabled')
 from fixture import seed,token
 seed()
 return JSONResponse({'token':token()},headers={'Cache-Control':'no-store'})
from fastapi.staticfiles import StaticFiles
if (ROOT/'dist').is_dir():
 app.mount('/',StaticFiles(directory=ROOT/'dist',html=True),name='workbench')

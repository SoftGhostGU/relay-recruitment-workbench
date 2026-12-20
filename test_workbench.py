import csv,datetime as dt,hashlib,hmac,io,os,tempfile,uuid
from concurrent.futures import ThreadPoolExecutor
import httpx, pytest,psycopg
from psycopg.conninfo import make_conninfo
from fastapi.testclient import TestClient
from fastapi import HTTPException
from openpyxl import Workbook
from app import app,db,init,require_transition,STATES,event,send_outbox
from fixture import token

expected={
 'new':{'collecting','handoff','rejected'},'collecting':{'complete','handoff','rejected'},
 'complete':{'booked','handoff','rejected'},'booked':{'complete','interviewed','handoff','rejected'},
 'interviewed':{'hired','rejected','handoff'},'hired':set(),'rejected':set(),
 'handoff':{'collecting','complete','rejected'}}
@pytest.mark.parametrize('a,b',[(a,b) for a in STATES for b in STATES])
def test_all_state_pairs(a,b):
 if b in expected[a]: require_transition(a,b)
 else:
  with pytest.raises(HTTPException) as e: require_transition(a,b)
  assert e.value.status_code==409

@pytest.fixture(scope='session')
def base_db():
 dsn=os.getenv('DATABASE_URL')
 if dsn:yield dsn
 else:
  import pgserver
  with tempfile.TemporaryDirectory(prefix='relay-test-pg-') as temp:
   s=pgserver.get_server(temp,cleanup_mode='stop')
   try:yield s.get_uri()
   finally:s.cleanup()
@pytest.fixture()
def api(base_db,monkeypatch):
 sch='test_'+uuid.uuid4().hex
 with psycopg.connect(base_db,autocommit=True) as c:c.execute('CREATE SCHEMA '+sch)
 monkeypatch.setenv('DATABASE_URL',make_conninfo(base_db,options='-c search_path='+sch))
 monkeypatch.setenv('EMPLOYEE_JWT_SECRET','test-fixture-signing-secret-1234567890')
 monkeypatch.setenv('ENABLE_SYNTHETIC_VAULT','1')
 try:
  with TestClient(app) as c:
   c.headers['Authorization']='Bearer '+token();yield c
 finally:
  with psycopg.connect(base_db,autocommit=True) as c:c.execute('DROP SCHEMA '+sch+' CASCADE')

def station(api,name='Cedar',region='north',quota=5):
 res=api.put('/api/v1/stations',json=dict(name=name,region=region,lat=32,lng=121,open_quota=quota))
 assert res.status_code==200,res.text
 return res.json()['id']
def when(day=1): return (dt.datetime.now(dt.timezone.utc)+dt.timedelta(days=day)).replace(minute=0,second=0,microsecond=0).isoformat()
def lead(i):return {'name_token':f'name-{i:04d}','phone_token':f'contact-{i:04d}','area_text':'north','source_channel':'test'}
def import_rows(api,rows,rule='round_robin'):
 r=api.post('/api/v1/leads/import',json={'leads':rows,'rule':rule})
 assert r.status_code==200,r.text
 return r.json()
def test_import_and_assignment(api):
 a=station(api);b=station(api,'Wood','west')
 r=import_rows(api,[lead(i) for i in range(80)]+[lead(i) for i in range(20)])
 assert r=={'inserted':80,'duplicates':20}
 data=api.get('/api/v1/candidates').json()
 assert len(data)==80 and sum(x['station_id']==a for x in data)==40 and sum(x['station_id']==b for x in data)==40
 assert import_rows(api,[lead(211)],'region')['inserted']==1
 assert api.get('/api/v1/candidates?q=0211').json()[0]['station_id']==a
 assert import_rows(api,[{**lead(212),'station_id':b}],'station')['inserted']==1
 assert api.get('/api/v1/candidates?q=0212').json()[0]['station_id']==b
 print('100 imported rows: 80 distinct / 20 duplicates; station, region and round-robin verified.')
def test_file_imports(api):
 station(api)
 csv_file=b'name_token,phone_token,area_text\nname-csv,phone-csv,north\n'
 assert api.post('/api/v1/leads/import-file?kind=csv',content=csv_file,headers={'Content-Type':'application/octet-stream'}).json()['inserted']==1
 book=Workbook();ws=book.active;ws.append(['name_token','phone_token','area_text']);ws.append(['name-xlsx','phone-xlsx','north']);buf=io.BytesIO();book.save(buf)
 assert api.post('/api/v1/leads/import-file?kind=xlsx',content=buf.getvalue(),headers={'Content-Type':'application/octet-stream'}).json()['inserted']==1
def test_concurrent_booking_and_cancel(api):
 s=station(api);t=when()
 assert api.put(f'/api/v1/stations/{s}/slots',json={'slot_start':t,'capacity':5}).is_success
 assert import_rows(api,[lead(i) for i in range(50)])['inserted']==50
 with db() as c:c.execute("UPDATE candidates SET status='complete'")
 xs=[x['id'] for x in api.get('/api/v1/candidates').json()]
 from threading import Barrier
 gate=Barrier(50)
 def reserve(cid):
  gate.wait(15)
  return api.post('/api/v1/bookings',json={'candidate_id':cid,'station_id':s,'slot_start':t})
 with ThreadPoolExecutor(50) as ex:results=list(ex.map(reserve,xs))
 codes=[r.status_code for r in results]
 assert codes.count(201)==5 and codes.count(409)==45,codes
 best=next(r.json() for r in results if r.status_code==201);bid=best['id']
 # Full reschedule is rolled back without releasing an existing booking.
 assert api.patch(f'/api/v1/bookings/{bid}',json={'station_id':s,'slot_start':when(3)}).status_code==409
 with db() as c:
  assert c.execute("SELECT count(*) AS n FROM bookings WHERE status='booked'").fetchone()['n']==5
  assert c.execute('SELECT remaining FROM slots').fetchone()['remaining']==0
 assert api.delete('/api/v1/bookings/'+bid).is_success
 with db() as c:assert c.execute('SELECT remaining FROM slots').fetchone()['remaining']==1
 print('Concurrency: 50 simultaneous requests → 5 created / 45 conflicts; cancellation restored one slot.')
def test_profile_privacy_and_contract(api):
 station(api);import_rows(api,[lead(1)])
 c=api.get('/api/v1/candidates').json()[0];ident=c['id']
 assert c['phone'].startswith('***') and 'contact-0001' not in c['phone']
 p=f'/api/v1/candidates/{ident}'
 r=api.post(p+'/phone',json={'reason':'x'});assert r.status_code==422 and set(r.json())=={'code','message'}
 r=api.post(p+'/phone',json={'reason':'Candidate asked for a fixture callback'})
 assert r.json()['value'].startswith('FIXTURE-') and 'no-store' in r.headers['Cache-Control']
 assert api.patch(p,json={'summary':'Synthetic profile revised'}).json()['summary']=='Synthetic profile revised'
 assert api.post(p+'/status',json={'status':'rejected'}).json()['code']=='reason_required'
 assert api.post(p+'/status',json={'status':'rejected','reason':'Fictional candidate unavailable'}).is_success
 assert any(x['action']=='fixture_vault_detokenize' for x in api.get(p).json()['history'])
 assert TestClient(app).get('/api/v1/candidates').status_code==401
 doc=api.get('/openapi.json').json();assert '/api/v1/bookings' in doc['paths'] and doc['components']['securitySchemes']['HTTPBearer']['scheme']=='bearer'
def test_webhook_retries_same_event(api):
 with db() as c:eid=str(event(c,'candidate.completed',candidate_id='fixture-id'))
 deliveries=[]
 def target(req):
  assert req.headers['X-Webhook-Signature']=='sha256='+hmac.new(b'fixture-sink-key',req.content,hashlib.sha256).hexdigest()
  deliveries.append(req.headers['Idempotency-Key'])
  return httpx.Response(503 if len(deliveries)==1 else 200)
 with httpx.Client(transport=httpx.MockTransport(target)) as c:
  assert send_outbox('https://receiver.example','fixture-sink-key',c) is False
  assert send_outbox('https://receiver.example','fixture-sink-key',c) is None
  with db() as con:con.execute('UPDATE outbox SET available_at=now()')
  assert send_outbox('https://receiver.example','fixture-sink-key',c) is True
  assert send_outbox('https://receiver.example','fixture-sink-key',c) is None
 assert deliveries==[eid,eid]

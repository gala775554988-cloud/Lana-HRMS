import hashlib,hmac,json,os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
import core,integration_hub as hub,privacy,production_guard,api_schema
from test_enterprise_security import keys

class EnterpriseIntegrationTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.path=Path(self.tmp.name)/'db'
  self.patch=patch.dict(os.environ,{**keys(),'SYNTHETIC_WEBHOOK_KEY':'synthetic-integration-secret-length-37','MADAR_INTEGRATION_CLIENTS':json.dumps({'device':{'org':1,'enabled':True,'secret_env':'SYNTHETIC_WEBHOOK_KEY','inbound_kinds':['attendance.summary'],'outbound_kinds':['test.synthetic'],'export_approved':True,'url':'https://receiver.example.invalid/events','allowed_hosts':['receiver.example.invalid']}})});self.patch.start();self.addCleanup(self.patch.stop)
  core.bootstrap(self.path,'operator','synthetic-password');self.c=core.connect(self.path);self.addCleanup(self.c.close);self.u=self.c.execute('SELECT * FROM users').fetchone();self.body=b'{"kind":"attendance.summary","data":{"synthetic":true}}';self.stamp=str(int(time.time()));self.event='event-37'
 def signature(self,body=None):return hmac.new(os.environ['SYNTHETIC_WEBHOOK_KEY'].encode(),b'device.1.'+self.stamp.encode()+b'.'+self.event.encode()+b'.'+(body or self.body),hashlib.sha256).hexdigest()
 def accept(self,**changes):
  args={'client':'device','event_id':self.event,'timestamp':self.stamp,'signature':self.signature(),'body':self.body};args.update(changes);return hub.accept(self.c,**args)
 def test_idempotent_authenticated_inbox(self):
  one=self.accept();two=self.accept();self.assertEqual(one['id'],two['id']);self.assertTrue(two['duplicate']);self.assertEqual(self.c.execute('SELECT count(*) FROM integration_events').fetchone()[0],1);self.assertEqual(self.c.execute('SELECT count(*) FROM attendance').fetchone()[0],0)
 def test_bad_signature_denied(self):
  with self.assertRaises(core.Error):self.accept(signature='0'*64)
 def test_expired_timestamp_denied(self):
  with self.assertRaises(core.Error):self.accept(timestamp='1')
 def test_conflicting_duplicate_denied(self):
  self.accept();other=b'{"kind":"attendance.summary","data":{}}'
  with self.assertRaises(core.Error):self.accept(body=other,signature=self.signature(other))
 def test_unapproved_event_denied(self):
  body=b'{"kind":"bank.transfer"}'
  with self.assertRaises(core.Error):self.accept(body=body,signature=self.signature(body))
 def test_outbox_stable_retry_and_sanitized_error(self):
  i=hub.enqueue(self.c,self.u,{'client':'device','kind':'test.synthetic','data':{'synthetic':True}})
  with patch('egress_guard.open_https',side_effect=OSError('private credential')):self.assertEqual(hub.deliver(self.c),0)
  row=self.c.execute('SELECT * FROM integration_events WHERE id=?',(i,)).fetchone();self.assertEqual(row['attempts'],1);self.assertEqual(row['last_error'],'OSError');self.assertEqual(row['status'],'pending')
 def test_worker_releases_database_lock_during_external_delivery(self):
  i=hub.enqueue(self.c,self.u,{'client':'device','kind':'test.synthetic','data':{}});self.c.commit()
  def send(row,now):
   with core.connect(self.path) as other:
    other.execute('BEGIN IMMEDIATE');other.execute('UPDATE organizations SET name=name WHERE id=?',(self.u['org'],))
  with patch('integration_hub.send',side_effect=send):self.assertEqual(hub.deliver_ready(self.path),1)
  row=self.c.execute('SELECT status,attempts FROM integration_events WHERE id=?',(i,)).fetchone();self.assertEqual(tuple(row),('delivered',1))
 def test_worker_lease_failure_is_retryable_without_message_leak(self):
  i=hub.enqueue(self.c,self.u,{'client':'device','kind':'test.synthetic'});self.c.commit()
  with patch('integration_hub.send',side_effect=OSError('sensitive secret')):self.assertEqual(hub.deliver_ready(self.path),0)
  row=self.c.execute('SELECT status,attempts,last_error FROM integration_events WHERE id=?',(i,)).fetchone();self.assertEqual(tuple(row),('pending',1,'OSError'))
 def test_export_wrong_tenant_denied(self):
  u=dict(self.u);u['org']=999
  with self.assertRaises(core.Error):hub.enqueue(self.c,u,{'client':'device','kind':'test.synthetic'})
 def test_privacy_request_preserves_financial_records(self):
  i=privacy.request(self.c,self.u,{'kind':'erasure','note':'synthetic request'})
  with self.assertRaises(core.Error):privacy.resolve(self.c,self.u,{'id':i,'status':'resolved','resolution':'self review'})
  self.assertEqual(self.c.execute('SELECT status FROM privacy_requests').fetchone()[0],'pending')
 def test_processing_activity_requires_independent_review(self):
  i=privacy.activity(self.c,self.u,{'purpose':'HR service','legal_basis':'Requires legal review','categories':'synthetic HR','location':'Saudi Arabia','transfer_review':'No external transfer configured','retention_days':90})
  with self.assertRaises(core.Error):privacy.review_activity(self.c,self.u,{'id':i})
 def test_openapi_matches_real_new_routes(self):
  spec=api_schema.spec(self.c,self.u);self.assertIn('/api/it/status',spec['paths']);self.assertIn('/api/private-fields/read',spec['paths']);self.assertEqual(spec['openapi'],'3.1.0')
 def test_production_sqlite_denied(self):
  with patch.dict(os.environ,{'MADAR_ENV':'production'}):
   with self.assertRaises(core.Error):production_guard.check(self.path)
 def test_production_unverified_tls_denied(self):
  with patch.dict(os.environ,{'MADAR_ENV':'production'}):
   with self.assertRaises(core.Error):production_guard.check('postgresql://example.invalid/madar?sslmode=require')

import base64, hashlib, json, os, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
import jwt
import core, data_crypto as dc, enterprise_security as es, backup_jobs as bj, backup, sso, observability

def keys():return {'MADAR_DATA_KEYS':json.dumps({'k1':base64.b64encode(os.urandom(32)).decode()}),'MADAR_DATA_ACTIVE_KEY':'k1','MADAR_AUDIT_KEYS':json.dumps({'a1':base64.b64encode(os.urandom(32)).decode()}),'MADAR_AUDIT_ACTIVE_KEY':'a1','MADAR_BACKUP_KEY':Fernet.generate_key().decode()}
class EnterpriseSecurityTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.path=self.root/'db';self.env=keys();self.patch=patch.dict(os.environ,self.env);self.patch.start();self.addCleanup(self.patch.stop)
  core.bootstrap(self.path,'operator','synthetic-password');self.c=core.connect(self.path);self.addCleanup(self.c.close);self.a=self.c.execute('SELECT * FROM users').fetchone();self.e=core.add_employee(self.c,self.a,dict(number='S1',name='synthetic',department='HR',base=100,balance=20));self.c.commit()
 def test_argon2id_and_legacy_passwords(self):
  self.assertTrue(self.a['password'].startswith('$argon2id$'));self.assertTrue(core.verify('synthetic-password',self.a['password']));self.assertFalse(core.verify('bad',self.a['password']))
  salt='12'*16;old=salt+':'+hashlib.scrypt(b'legacy-password',salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex();self.assertTrue(core.verify('legacy-password',old));self.assertFalse(core.verify('other',old))
 def test_login_verifies_both_algorithms_for_unknown_and_existing_users(self):
  import security
  for encoded in (None,self.a['password']):
   with patch('core.verify',wraps=core.verify) as verifier:
    self.assertFalse(security.verify_login('wrong-password',encoded));self.assertEqual(verifier.call_count,2)
    self.assertTrue(verifier.call_args_list[0].args[1].startswith('$argon2id$'));self.assertIn(':',verifier.call_args_list[1].args[1])
  self.assertTrue(security.verify_login('synthetic-password',self.a['password']))
 def test_encryption_binds_tenant_and_detects_tamper(self):
  blob=dc.seal(b'synthetic-personal-number','org/1',required=True);self.assertNotIn(b'synthetic-personal-number',blob);self.assertEqual(dc.open_envelope(blob,'org/1'),b'synthetic-personal-number')
  with self.assertRaises(core.Error):dc.open_envelope(blob,'org/2')
  with self.assertRaises(core.Error):dc.open_envelope(blob[:-1]+bytes([blob[-1]^1]),'org/1')
 def test_rotation_keeps_old_key_readable(self):
  blob=dc.seal(b'value','ctx');ring=json.loads(self.env['MADAR_DATA_KEYS']);ring['k2']=base64.b64encode(os.urandom(32)).decode()
  with patch.dict(os.environ,{'MADAR_DATA_KEYS':json.dumps(ring),'MADAR_DATA_ACTIVE_KEY':'k2'}):
   self.assertEqual(dc.open_envelope(blob,'ctx'),b'value');self.assertTrue(dc.seal(b'value','ctx').startswith(dc.PREFIX+b'k2:'))
 def test_missing_key_fails_closed_for_sensitive_data(self):
  with patch.dict(os.environ,{'MADAR_DATA_KEYS':''}):
   with self.assertRaises(core.Error):dc.seal(b'value','ctx',required=True)
 def test_sensitive_fields_encrypted_and_not_in_snapshot(self):
  es.private_set(self.c,self.a,{'employee':self.e,'kind':'national_id','value':'synthetic-identity-37'})
  self.assertNotIn(b'synthetic-identity-37',self.c.execute('SELECT cipher FROM private_employee_fields').fetchone()[0]);self.assertEqual(es.private_read(self.c,self.a,{'employee':self.e,'kind':'national_id'})['value'],'synthetic-identity-37');self.assertNotIn('synthetic-identity-37',json.dumps(core.snapshot(self.c,self.a)))
 def test_sensitive_fields_cross_tenant_denied(self):
  other=dict(self.a);other['org']=999
  with self.assertRaises(core.Error):es.private_read(self.c,other,{'employee':self.e,'kind':'national_id'})
 def test_audit_detects_modified_details(self):
  core.audit(self.c,self.a,'test.synthetic',{'ok':True});self.assertTrue(es.verify_audit(self.c,self.a['org'])['valid']);self.c.execute("UPDATE audit SET details='{}' WHERE event='test.synthetic'");self.assertFalse(es.verify_audit(self.c,self.a['org'])['valid'])
 def test_audit_detects_missing_proof(self):
  core.audit(self.c,self.a,'test.synthetic',{});self.c.execute('DELETE FROM audit_proofs WHERE audit_id=(SELECT max(id) FROM audit)');self.assertFalse(es.verify_audit(self.c,self.a['org'])['valid'])
 def test_encrypted_document_storage_and_restore(self):
  import documents
  pdf=b'%PDF-1.4\nsynthetic\n%%EOF';i=documents.upload(self.c,self.a,{'employee':self.e,'kind':'other','reference':'fixture','content':base64.b64encode(pdf).decode()});stored=self.c.execute('SELECT content FROM documents WHERE id=?',(i,)).fetchone()[0]
  self.assertTrue(stored.startswith(dc.PREFIX));self.assertEqual(documents.download(self.c,self.a,i),pdf);dc.rotate(self.c);self.assertEqual(documents.download(self.c,self.a,i),pdf)
 def test_scheduled_backup_three_tiers_no_overwrite_and_restore(self):
  local=self.root/'local';offsite=self.root/'offsite';local.mkdir();offsite.mkdir();runs=bj.run(self.path,'operator',local,offsite);self.assertEqual(len(runs),3);self.assertTrue(all(r['status']=='succeeded' for r in runs));self.assertEqual(bj.run(self.path,'operator',local,offsite),[])
  first=next(local.iterdir());self.assertEqual(first.read_bytes(),(offsite/first.name).read_bytes());dest=self.root/'restored.db';bj.restore(first,dest)
  with core.connect(dest) as c:self.assertEqual(c.execute('SELECT count(*) FROM employees').fetchone()[0],1)
  with self.assertRaises(FileExistsError):bj.restore(first,dest)
 def test_failed_backup_is_visible_without_error_secrets(self):
  local=self.root/'local';offsite=self.root/'offsite';local.mkdir();offsite.mkdir()
  with patch('backup.encrypted_backup',side_effect=ValueError('sensitive secret must not appear')):runs=bj.run(self.path,'operator',local,offsite)
  self.assertTrue(all(x['status']=='failed' for x in runs));self.assertNotIn('sensitive secret',json.dumps(observability.status(self.c,self.a)))
 def test_it_status_denies_other_roles(self):
  u=dict(self.a);u['role']='hr'
  with self.assertRaises(core.Error):observability.status(self.c,u)
 def test_metrics_do_not_contain_sensitive_route_parameters(self):
  observability.observe('GET','/api/sso/callback?code=secret-code&state=private',400,.01);self.assertNotIn('secret-code',observability.metrics());self.assertNotIn('private',observability.metrics())

class OIDCTokenTest(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.key=rsa.generate_private_key(public_exponent=65537,key_size=2048);jwk=json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(cls.key.public_key()));jwk.update(kid='test-key',use='sig');cls.jwks={'keys':[jwk]};cls.provider={'issuer':'https://identity.example.invalid/tenant','client_id':'madar-test','require_mfa':True}
 def token(self,**changes):
  now=int(time.time());claims={'iss':self.provider['issuer'],'aud':'madar-test','sub':'subject-1','nonce':'nonce-1','iat':now,'exp':now+300,'amr':['mfa']};claims.update(changes);return jwt.encode(claims,self.key,algorithm='RS256',headers={'kid':'test-key'})
 def test_signed_token_verified(self):self.assertEqual(sso.validate_token(self.token(),self.jwks,self.provider,'nonce-1')['sub'],'subject-1')
 def test_wrong_audience(self):
  with self.assertRaises(jwt.InvalidAudienceError):sso.validate_token(self.token(aud='other'),self.jwks,self.provider,'nonce-1')
 def test_wrong_issuer(self):
  with self.assertRaises(jwt.InvalidIssuerError):sso.validate_token(self.token(iss='https://other.invalid'),self.jwks,self.provider,'nonce-1')
 def test_expired_token(self):
  with self.assertRaises(jwt.ExpiredSignatureError):sso.validate_token(self.token(exp=int(time.time())-100),self.jwks,self.provider,'nonce-1')
 def test_nonce_mismatch(self):
  with self.assertRaises(core.Error):sso.validate_token(self.token(),self.jwks,self.provider,'other-nonce')
 def test_missing_mfa(self):
  with self.assertRaises(core.Error):sso.validate_token(self.token(amr=['pwd']),self.jwks,self.provider,'nonce-1')
 def test_unsigned_token_rejected(self):
  with self.assertRaises(core.Error):sso.validate_token(jwt.encode({'sub':'subject-1'},key='',algorithm='none'),self.jwks,self.provider,'nonce-1')
 def test_unknown_signing_key(self):
  with self.assertRaises(core.Error):sso.validate_token(self.token(),{'keys':[]},self.provider,'nonce-1')

class OIDCFlowTest(EnterpriseSecurityTest):
 # Reuse the encryption/tenant fixture, but select only the flow cases in this class.
 def test_browser_bound_code_flow_and_replay_rejected(self):
  provider={'issuer':'https://identity.example.invalid/tenant','client_id':'madar-test','redirect_uri':'https://hr.example.invalid/api/sso/callback','org':self.a['org'],'require_mfa':True}
  info={'issuer':provider['issuer'],'authorization_endpoint':provider['issuer']+'/authorize','token_endpoint':provider['issuer']+'/token','jwks_uri':provider['issuer']+'/jwks'}
  key=rsa.generate_private_key(public_exponent=65537,key_size=2048);jwk=json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()));jwk.update(kid='flow-key',use='sig')
  with patch.dict(os.environ,{'MADAR_OIDC_PROVIDERS':json.dumps({'corp':provider})}),patch('sso.discovery',return_value=info):
   url,state=sso.start(self.c,'corp','127.0.0.1');self.assertIn('code_challenge_method=S256',url)
   row=self.c.execute('SELECT * FROM sso_flows').fetchone();secret=json.loads(dc.open_envelope(row['secret'],'sso/'+row['state_hash'],required=True))
   self.c.execute('INSERT INTO sso_identities VALUES (?,?,?,?)',(self.a['org'],'corp','subject-37',self.a['id']))
   now=int(time.time());token=jwt.encode({'iss':provider['issuer'],'aud':provider['client_id'],'sub':'subject-37','nonce':secret['nonce'],'iat':now,'exp':now+300,'amr':['mfa']},key,algorithm='RS256',headers={'kid':'flow-key'})
   self.c.commit()
   def request(url,**kw):
    with core.connect(self.path) as other:
     other.execute('BEGIN IMMEDIATE');other.execute('UPDATE organizations SET name=name WHERE id=?',(self.a['org'],))
    return {'id_token':token} if url==info['token_endpoint'] else {'keys':[jwk]}
   with patch('sso.request_json',side_effect=request):
    with self.assertRaises(core.Error):sso.complete(self.c,state,'wrong-browser','code','127.0.0.1')
    prepared=sso.prepare_complete(self.path,state,state,'code')
    self.c.execute('BEGIN IMMEDIATE');cookie=sso.complete(self.c,state,state,'code','127.0.0.1',prepared=prepared);self.assertTrue(cookie)
    with self.assertRaises(core.Error):sso.complete(self.c,state,state,'code','127.0.0.1')
   self.assertEqual(self.c.execute('SELECT count(*) FROM users').fetchone()[0],1)
 def test_prelinked_disabled_identity_cannot_sso(self):
  provider={'issuer':'https://identity.example.invalid/tenant','client_id':'madar-test','redirect_uri':'https://hr.example.invalid/api/sso/callback','org':self.a['org'],'require_mfa':True}
  with patch.dict(os.environ,{'MADAR_OIDC_PROVIDERS':json.dumps({'corp':provider})}),patch('sso.discovery',return_value={'authorization_endpoint':provider['issuer']+'/authorize'}):
   _,state=sso.start(self.c,'corp','127.0.0.1');self.c.execute('INSERT INTO sso_identities VALUES (?,?,?,?)',(self.a['org'],'corp','disabled-subject',self.a['id']));self.c.execute('INSERT INTO account_controls(user_id,org,disabled,changed_by,reason) VALUES (?,?,1,?,?)',(self.a['id'],self.a['org'],self.a['id'],'synthetic operator disable'))
   with patch('sso.exchange',return_value={'sub':'disabled-subject','amr':['mfa'],'exp':int(time.time())+300}):
    with self.assertRaises(core.Error):sso.complete(self.c,state,state,'valid-code','127.0.0.1')
   self.assertEqual(self.c.execute('SELECT count(*) FROM sessions').fetchone()[0],0)
# Avoid duplicating inherited tests in discovery; fixture reuse only.
for _name in list(EnterpriseSecurityTest.__dict__):
 if _name.startswith('test_'):setattr(OIDCFlowTest,_name,None)

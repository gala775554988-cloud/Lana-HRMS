import os,tempfile,time,unittest,threading,http.client,json
from pathlib import Path
from unittest.mock import patch
from cryptography.fernet import Fernet
import core,mfa,security,server
os.environ.setdefault('MADAR_MFA_ENFORCEMENT','off')  # legacy fixtures; RC56 enforcement in test_rc56_security.py

class MFA(unittest.TestCase):
 def setUp(self):
  self.env=patch.dict(os.environ,{'MADAR_MFA_KEY':Fernet.generate_key().decode()});self.env.start();self.tmp=tempfile.TemporaryDirectory();self.db=Path(self.tmp.name)/'db';core.bootstrap(self.db,'admin','long-test-password');self.c=core.connect(self.db);self.u=self.c.execute('select * from users').fetchone();self.p={'password':'long-test-password'}
 def tearDown(self):self.c.close();self.tmp.cleanup();self.env.stop()
 def enroll(self):
  s=mfa.start(self.c,self.u,self.p)['secret'];codes=mfa.confirm(self.c,self.u,{**self.p,'code':mfa.totp(s,int(time.time())//30)})['codes'];return s,codes
 def test_encrypted_and_replay(self):
  s,codes=self.enroll();r=mfa.get(self.c,self.u);self.assertNotIn(s,r['secret']);self.assertFalse(mfa.verify_factor(self.c,self.u,mfa.totp(s,r['last_step']),r['last_step']*30));self.assertTrue(mfa.verify_factor(self.c,self.u,mfa.totp(s,r['last_step']+1),(r['last_step']+1)*30));self.assertFalse(mfa.verify_factor(self.c,self.u,'wrong'))
 def test_code_normalization_arabic_digits_and_grouping(self):
  s=mfa.start(self.c,self.u,self.p)['secret'];code=mfa.totp(s,int(time.time())//30)
  ar=code.translate(str.maketrans('0123456789','٠١٢٣٤٥٦٧٨٩'))
  codes=mfa.confirm(self.c,self.u,{**self.p,'code':ar[:3]+' '+ar[3:]})['codes']
  self.assertTrue(mfa.status(self.c,self.u)['enabled'])
  nxt=mfa.totp(s,mfa.get(self.c,self.u)['last_step']+1)
  self.assertTrue(mfa.verify_factor(self.c,self.u,' '+nxt[:3]+'-'+nxt[3:]+' ',(mfa.get(self.c,self.u)['last_step'])*30))
  self.assertEqual(mfa.normalize_code('١٢٣ ٤٥٦'),'123456')
 def test_password_eye_delegated_early(self):
  js=(Path(__file__).parent/'static/app.js').read_text()
  self.assertLess(js.index("closest('.toggle-password')"),js.index("$('loginForm').onsubmit"))
  self.assertIn('addEyeButtons',js)
 def test_single_use_codes(self):
  _,codes=self.enroll();self.assertEqual(mfa.status(self.c,self.u)['recovery_remaining'],8);self.assertTrue(mfa.verify_factor(self.c,self.u,codes[0]));self.assertFalse(mfa.verify_factor(self.c,self.u,codes[0]));self.assertEqual(mfa.status(self.c,self.u)['recovery_remaining'],7);self.assertNotEqual(self.c.execute('select digest from mfa_recovery').fetchone()[0],codes[1])
 def test_enrollment_password_and_expiry(self):
  with self.assertRaises(core.Error):mfa.start(self.c,self.u,{'password':'wrong'})
  s=mfa.start(self.c,self.u,self.p)['secret'];self.c.execute('update mfa_accounts set pending_until=0');self.assertFalse(mfa.status(self.c,self.u)['enabled']);self.assertRaises(core.Error,mfa.confirm,self.c,self.u,{**self.p,'code':mfa.totp(s,int(time.time())//30)})
 def test_start_returns_otpauth_uri_and_qr(self):
  r=mfa.start(self.c,self.u,self.p);self.assertTrue(r['uri'].startswith('otpauth://totp/'));self.assertIn('%3Aadmin?secret='+r['secret'],r['uri']);self.assertIn('&issuer=',r['uri']);self.assertNotIn('MADAR',r['uri']);self.assertTrue(r['qr'].startswith('data:image/svg+xml'))
 def test_setup_ui_is_device_aware(self):
  js=(Path(__file__).parent/'static/app.js').read_text();css=(Path(__file__).parent/'static/app.css').read_text()
  for marker in ('isPhone','أدخل كلمة المرور لعرض الباركود','عرض الباركود','أدخل كلمة المرور لبدء الربط','mfa-qr-large','mfa-open','الباركود (للمسح من جهاز آخر)','startPw.focus()'):self.assertIn(marker,js)
  self.assertIn('.mfa-qr-large img{width:min(320px,80vw)}',css)
 def test_key_missing(self):
  with patch.dict(os.environ,{'MADAR_MFA_KEY':'invalid'}):self.assertRaises(core.Error,mfa.start,self.c,self.u,self.p)
 def test_reset_preserves_mfa(self):
  self.enroll();security.opened(self.c,self.u,'token','csrf',int(time.time()),'admin','ip');mfa.operator_reset(self.c,'admin','new-long-password');self.assertTrue(mfa.status(self.c,self.u)['enabled']);self.assertEqual(self.c.execute('select count(*) from sessions').fetchone()[0],0);self.assertTrue(core.verify('new-long-password',self.c.execute('select password from users').fetchone()[0]))
 def test_change_disable_and_rotate(self):
  _,codes=self.enroll();self.assertRaises(core.Error,mfa.change_password,self.c,self.u,{**self.p,'new_password':'new-long-password','code':'bad'});new=mfa.regenerate(self.c,self.u,{**self.p,'code':codes[0]})['codes'];self.assertFalse(mfa.verify_factor(self.c,self.u,codes[1]));mfa.change_password(self.c,self.u,{**self.p,'new_password':'new-long-password','code':new[0]});u=self.c.execute('select * from users').fetchone();mfa.disable(self.c,u,{'password':'new-long-password','code':new[1]});self.assertFalse(mfa.status(self.c,u)['enabled']);self.assertEqual(mfa.status(self.c,u)['recovery_remaining'],0)
 def test_http_login(self):
  _,codes=self.enroll();self.c.commit();old=server.DB;server.DB=str(self.db);httpd=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler);t=threading.Thread(target=httpd.serve_forever,daemon=True);t.start();conn=http.client.HTTPConnection('127.0.0.1',httpd.server_port,timeout=5)
  def req(path,data=None,headers=None):
   conn.request('GET' if data is None else 'POST',path,None if data is None else json.dumps(data),{**(headers or {}),**({'Content-Type':'application/json'} if data is not None else {})});r=conn.getresponse();return r.status,r.getheader('Set-Cookie'),json.loads(r.read())
  try:
   p={'username':'admin',**self.p};self.assertEqual(req('/api/login',p)[0],401);status,cookie,_=req('/api/login',{**p,'code':codes[0]});self.assertEqual(status,200);self.assertEqual(req('/api/login',{**p,'code':codes[0]})[0],401);h={'Cookie':cookie.split(';')[0]};st,_,s=req('/api/state',headers=h);self.assertEqual(st,200);self.assertTrue(s['account_security']['enabled']);self.assertNotIn('secret',s['account_security']);self.assertEqual(req('/api/account/mfa/disable',{**self.p,'code':codes[1]},h)[0],403)
  finally:conn.close();httpd.shutdown();httpd.server_close();t.join();server.DB=old

"""Authorized DAST-style negative probes on an isolated, synthetic HTTP server."""
import os
import http.client,json,os,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
import core,server
from runtime import BoundedHTTPServer
from test_enterprise_security import keys
os.environ.setdefault('MADAR_MFA_ENFORCEMENT','off')  # RC56: legacy HTTP fixtures; enforcement covered in test_rc56_security.py
class EnterpriseHTTPTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.path=Path(self.tmp.name)/'db';self.env=patch.dict(os.environ,{**keys(),'MADAR_METRICS_TOKEN':'synthetic-metrics-token-37'});self.env.start();self.addCleanup(self.env.stop)
  core.bootstrap(self.path,'admin','synthetic-password')
  with core.connect(self.path) as c:
   a=c.execute('SELECT * FROM users').fetchone();self.e=core.add_employee(c,a,dict(number='S1',name='Synthetic',department='HR',base=100));core.add_user(c,a,{'username':'hr','role':'hr','password':'synthetic-password'});c.execute('UPDATE users SET must_change_password=0')
  self.old=server.DB;server.DB=str(self.path);self.http=BoundedHTTPServer(('127.0.0.1',0),server.Handler);self.t=threading.Thread(target=self.http.serve_forever,daemon=True);self.t.start();self.conn=http.client.HTTPConnection('127.0.0.1',self.http.server_port,timeout=10)
 def tearDown(self):self.conn.close();self.http.shutdown();self.http.server_close();self.t.join();server.DB=self.old
 def request(self,path,data=None,headers=None):
  self.conn.request('GET' if data is None else 'POST',path,None if data is None else json.dumps(data),{**({'Content-Type':'application/json'} if data is not None else {}),**(headers or {})});r=self.conn.getresponse();body=r.read();return r.status,dict(r.getheaders()),body
 def login(self,name='admin'):
  status,h,_=self.request('/api/login',{'username':name,'password':'synthetic-password'});self.assertEqual(status,200);head={'Cookie':h['Set-Cookie'].split(';')[0]};status,_,body=self.request('/api/state',headers=head);head['X-CSRF-Token']=json.loads(body)['csrf'];return head
 def test_it_real_status_and_role_denial(self):
  h=self.login();status,_,b=self.request('/api/it/status',{},h);self.assertEqual(status,200);self.assertEqual(json.loads(b)['id']['database']['backend'],getattr(self,'expected_backend','sqlite'));self.assertNotIn(b'synthetic-password',b)
  h=self.login('hr');self.assertIn(self.request('/api/it/status',{},h)[0],(400,403))
 def test_sensitive_field_requires_csrf_and_never_leaks_in_state(self):
  h=self.login();d={'employee':self.e,'kind':'national_id','value':'synthetic-sensitive-id'};bad=dict(h);del bad['X-CSRF-Token'];self.assertEqual(self.request('/api/private-fields/set',d,bad)[0],403);self.assertEqual(self.request('/api/private-fields/set',d,h)[0],200)
  self.assertNotIn(b'synthetic-sensitive-id',self.request('/api/state',headers=h)[2]);self.assertEqual(self.request('/api/private-fields/read',{'employee':self.e,'kind':'national_id'},h)[0],200)
 def test_disabling_unlinked_account_revokes_sessions_and_restore_requires_new_login(self):
  admin=self.login();hr=self.login('hr')
  with core.connect(self.path) as c:uid=c.execute("SELECT id FROM users WHERE username='hr'").fetchone()[0]
  d={'user':uid,'disabled':True,'reason':'synthetic test','password':'synthetic-password'}
  status,headers,_=self.request('/api/account/users/status',d,admin);self.assertEqual(status,200);self.assertEqual(self.request('/api/state',headers=hr)[0],401);self.assertEqual(self.request('/api/state',headers=admin)[0],401)
  self.assertEqual(self.request('/api/login',{'username':'hr','password':'synthetic-password'})[0],401)
  fresh={'Cookie':headers['Set-Cookie'].split(';')[0]};status,_,body=self.request('/api/state',headers=fresh);self.assertEqual(status,200);fresh['X-CSRF-Token']=json.loads(body)['csrf']
  self.assertEqual(self.request('/api/account/users/status',{**d,'disabled':False},fresh)[0],200);self.assertEqual(self.request('/api/state',headers=hr)[0],401);self.login('hr')
 def test_account_status_rejects_self_and_wrong_password(self):
  admin=self.login()
  with core.connect(self.path) as c:me=c.execute("SELECT id FROM users WHERE username='admin'").fetchone()[0];other=c.execute("SELECT id FROM users WHERE username='hr'").fetchone()[0]
  self.assertEqual(self.request('/api/account/users/status',{'user':me,'disabled':True,'reason':'self','password':'synthetic-password'},admin)[0],400)
  self.assertEqual(self.request('/api/account/users/status',{'user':other,'disabled':True,'reason':'wrong','password':'wrong'},admin)[0],400)
  no_csrf=dict(admin);no_csrf.pop('X-CSRF-Token');self.assertEqual(self.request('/api/account/users/status',{'user':other,'disabled':True,'reason':'csrf','password':'synthetic-password'},no_csrf)[0],403)
  with core.connect(self.path) as c:
   org=c.execute('INSERT INTO organizations(name) VALUES (?)',('Synthetic other tenant',)).lastrowid;password=c.execute('SELECT password FROM users WHERE id=?',(me,)).fetchone()[0];foreign=c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(org,'foreign-account',password,'admin')).lastrowid
  self.assertEqual(self.request('/api/account/users/status',{'user':foreign,'disabled':True,'reason':'cross tenant','password':'synthetic-password'},admin)[0],400);self.assertEqual(self.request('/api/state',headers=admin)[0],200)
 def test_metrics_authentication(self):
  self.assertEqual(self.request('/metrics')[0],404);status,_,b=self.request('/metrics',headers={'Authorization':'Bearer synthetic-metrics-token-37'});self.assertEqual(status,200);self.assertIn(b'madar_database_up 1',b);self.assertNotIn(b'postgresql://',b)
 def test_security_headers(self):
  _,h,_=self.request('/');self.assertIn("script-src 'self'",h['Content-Security-Policy']);self.assertNotIn('unsafe-inline',h['Content-Security-Policy'].split('script-src')[1].split(';')[0]);self.assertEqual(h['X-Content-Type-Options'],'nosniff');self.assertEqual(h['Server'],'MADAR')
 def test_sql_injection_login_rejected(self):
  self.assertEqual(self.request('/api/login',{'username':"' OR 1=1 --",'password':'synthetic-password'})[0],401)
 def test_unconfigured_sso_start_fails_without_secrets(self):
  status,_,body=self.request('/api/sso/start?provider=unconfigured');self.assertEqual(status,400);self.assertNotIn(b'traceback',body.lower())
 def test_openapi_is_authenticated_and_current(self):
  self.assertEqual(self.request('/api/it/openapi',{})[0],401);status,_,b=self.request('/api/it/openapi',{},self.login());self.assertEqual(status,200);self.assertIn('/api/private-fields/read',json.loads(b)['id']['paths'])

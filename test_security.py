import os
import unittest,tempfile,time,sqlite3,threading,http.client,json
from pathlib import Path
import core,security,backup,server
os.environ.setdefault('MADAR_MFA_ENFORCEMENT','off')  # RC56: legacy HTTP fixtures; enforcement covered in test_rc56_security.py

class SecurityTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db';core.bootstrap(self.path,'admin','long-test-password');self.c=core.connect(self.path);self.u=self.c.execute('SELECT * FROM users').fetchone();self.now=int(time.time())
 def tearDown(self):self.c.close();self.tmp.cleanup()
 def open(self,token='token',u=None):
  security.opened(self.c,u or self.u,token,'secret-csrf',self.now,'admin','127.0.0.1');return self.c.execute('SELECT public_id FROM security_sessions WHERE token=?',(token,)).fetchone()[0]
 def test_throttle_expiry(self):
  for i in range(5):
   self.assertFalse(security.blocked(self.c,'admin','127.0.0.1',self.now));security.failed(self.c,'admin','127.0.0.1',self.now,self.u)
  self.assertTrue(security.blocked(self.c,'admin','127.0.0.1',self.now));self.assertFalse(security.blocked(self.c,'admin','127.0.0.1',self.now+901))
 def test_ip_limit(self):
  for i in range(30):security.failed(self.c,str(i),'127.0.0.1',self.now)
  self.assertTrue(security.blocked(self.c,'new','127.0.0.1',self.now))
  self.assertFalse(security.blocked(self.c,'new','127.0.0.2',self.now))
 def test_revoke_and_safe_snapshot(self):
  sid=self.open();s=security.snapshot(self.c,self.u);self.assertEqual(s['security_sessions'][0]['id'],sid);self.assertNotIn('token',s['security_sessions'][0]);self.assertNotIn('csrf',s['security_sessions'][0]);security.revoke(self.c,self.u,{'id':sid});self.assertEqual(self.c.execute('SELECT count(*) FROM sessions').fetchone()[0],0);self.assertEqual(self.c.execute('SELECT count(*) FROM security_sessions').fetchone()[0],0)
 def test_other_org(self):
  org=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('other',)).lastrowid;uid=self.c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(org,'other',self.u['password'],'admin')).lastrowid;other=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone();sid=self.open(u=other);self.assertEqual(security.snapshot(self.c,self.u)['security_sessions'],[]);self.assertEqual(security.snapshot(self.c,self.u)['security_audit'],[])
  with self.assertRaises(core.Error):security.revoke(self.c,self.u,{'id':sid})
 def test_backup_restore_and_no_overwrite(self):
  self.open();self.c.commit();dest=Path(self.tmp.name)/'backup';restore=Path(self.tmp.name)/'restore';backup.copy_database(self.path,dest);backup.copy_database(dest,restore)
  with core.connect(restore) as c:self.assertEqual(c.execute('SELECT count(*) FROM users').fetchone()[0],1);self.assertEqual(c.execute('SELECT count(*) FROM sessions').fetchone()[0],0);self.assertEqual(c.execute('SELECT count(*) FROM audit').fetchone()[0],1)
  self.assertEqual(self.c.execute('SELECT count(*) FROM sessions').fetchone()[0],1)
  with self.assertRaises(FileExistsError):backup.copy_database(dest,self.path)
 def test_http(self):
  self.c.commit();previous=server.DB;server.DB=str(self.path);httpd=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler);t=threading.Thread(target=httpd.serve_forever,daemon=True);t.start();conn=http.client.HTTPConnection('127.0.0.1',httpd.server_port,timeout=5)
  def req(path,data=None,headers=None):
   h=headers or {};conn.request('GET' if data is None else 'POST',path,None if data is None else json.dumps(data),{**h,**({'Content-Type':'application/json'} if data is not None else {})});r=conn.getresponse();return r.status,r.getheader('Set-Cookie'),json.loads(r.read())
  try:
   for _ in range(5):self.assertEqual(req('/api/login',{'username':'unknown','password':'bad'})[0],401)
   self.assertEqual(req('/api/login',{'username':'unknown','password':'bad'})[0],429)
   def login():
    status,cookie,_=req('/api/login',{'username':'admin','password':'long-test-password'});self.assertEqual(status,200);return {'Cookie':cookie.split(';')[0]}
   a,b=login(),login();st,_,s=req('/api/state',headers=a);self.assertEqual(st,200);a['X-CSRF-Token']=s['csrf'];sid=next(x['id'] for x in s['security_sessions'] if not x['current']);current=next(x['id'] for x in s['security_sessions'] if x['current']);self.assertEqual(req('/api/security/revoke',{'id':current},a)[0],400);self.assertEqual(req('/api/security/revoke',{'id':sid},a)[0],200);self.assertEqual(req('/api/state',headers=b)[0],401)
  finally:conn.close();httpd.shutdown();httpd.server_close();t.join();server.DB=previous

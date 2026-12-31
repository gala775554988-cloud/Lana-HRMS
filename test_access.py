import os
import tempfile,unittest,datetime as dt
from pathlib import Path
import core,access,structure,workforce
os.environ.setdefault('MADAR_MFA_ENFORCEMENT','off')  # RC56: legacy HTTP fixtures; enforcement covered in test_rc56_security.py
class AccessTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db';core.bootstrap(self.path,'admin','very-long-password');self.c=core.connect(self.path);self.a=self.c.execute('SELECT * FROM users').fetchone();self.hr=core.add_user(self.c,self.a,{'username':'hr','role':'hr','password':'very-long-password'});self.u=self.c.execute('SELECT * FROM users WHERE id=?',(self.hr,)).fetchone();self.b=[];self.d=[];self.e=[]
  for n in ['1','2']:
   b=structure.branch(self.c,self.a,{'code':n,'name':n,'city':'Riyadh'});d=structure.department(self.c,self.a,{'branch':b,'name':'HR'});p=structure.position(self.c,self.a,{'department':d,'title':'Employee'});e=core.add_employee(self.c,self.a,{'number':n,'name':n,'department':'HR','base':400000,'balance':10});structure.assign(self.c,self.a,{'employee':e,'position':p});self.b.append(b);self.d.append(d);self.e.append(e)
  self.p=access.save(self.c,self.a,{'name':'Limited','base_role':'hr','branch':self.b[0],'permissions':['directory.read','attendance.read','attendance.create','leave.read']});access.assign(self.c,self.a,{'user':self.hr,'profile':self.p});self.c.commit()
 def tearDown(self):self.c.close();self.tmp.cleanup()
 def test_directory_no_salary_or_other_branch(self):
  s=core.snapshot(self.c,self.u);self.assertEqual([e['id'] for e in s['employees']],[self.e[0]]);self.assertNotIn('base',s['employees'][0]);self.assertNotIn('payroll',s);self.assertNotIn('access_users',s)
 def test_scoped_write(self):
  d={'employee':self.e[0],'day':'2025-01-01','arrival':'08:00'};access.guard(self.c,self.u,'/api/attendance',d);workforce.attendance(self.c,self.u,d);self.assertEqual(len(core.snapshot(self.c,self.u)['attendance']),1)
  with self.assertRaises(access.Denied):access.guard(self.c,self.u,'/api/attendance',{**d,'employee':self.e[1]})
 def test_default_deny(self):
  for path in ['/api/payroll','/api/reports/run','/api/access/save','/api/leave/decide','/api/contracts','/api/users','/api/documents/download/1']:
   with self.assertRaises(access.Denied):access.guard(self.c,self.u,path,{})
 def test_no_admin_assignment(self):
  with self.assertRaises(core.Error):access.assign(self.c,self.a,{'user':self.a['id'],'profile':self.p})
 def test_no_role_elevation(self):
  with self.assertRaises(core.Error):access.save(self.c,self.a,{'name':'Bad','base_role':'finance','permissions':['directory.read','attendance.create']})
 def test_department_mismatch(self):
  with self.assertRaises(core.Error):access.save(self.c,self.a,{'name':'Bad','base_role':'hr','permissions':['directory.read'],'branch':self.b[0],'department':self.d[1]})
 def test_restore_requires_confirmation(self):
  with self.assertRaises(core.Error):access.restore(self.c,self.a,{'user':self.hr})
  access.restore(self.c,self.a,{'user':self.hr,'confirm':True});self.assertNotIn('restricted_access',core.snapshot(self.c,self.u));self.assertEqual(len(core.snapshot(self.c,self.u)['employees']),2)
 def test_position_scope_filters_read_and_write(self):
  position=self.c.execute('SELECT position FROM org_assignments WHERE employee=?',(self.e[0],)).fetchone()[0]
  second=structure.position(self.c,self.a,{'department':self.d[0],'title':'Different job'});structure.assign(self.c,self.a,{'employee':self.e[1],'position':second})
  access.save(self.c,self.a,{'id':self.p,'name':'Limited','base_role':'hr','branch':self.b[0],'department':self.d[0],'position':position,'permissions':['directory.read','attendance.read','attendance.create']})
  self.assertEqual([x['id'] for x in core.snapshot(self.c,self.u)['employees']],[self.e[0]])
  with self.assertRaises(access.Denied):access.guard(self.c,self.u,'/api/attendance',{'employee':self.e[1]})
 def test_position_scope_rejects_department_mismatch(self):
  position=self.c.execute('SELECT position FROM org_assignments WHERE employee=?',(self.e[1],)).fetchone()[0]
  with self.assertRaises(core.Error):access.save(self.c,self.a,{'name':'Bad job','base_role':'hr','branch':self.b[0],'position':position,'permissions':['directory.read']})
 def test_cross_tenant(self):
  org=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('other',)).lastrowid;id=self.c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(org,'other',self.a['password'],'hr')).lastrowid
  with self.assertRaises(core.Error):access.assign(self.c,self.a,{'user':id,'profile':self.p})
 def test_changes_immediate(self):
  access.save(self.c,self.a,{'id':self.p,'name':'Limited','base_role':'hr','department':self.d[1],'permissions':['directory.read']});self.assertEqual([e['id'] for e in core.snapshot(self.c,self.u)['employees']],[self.e[1]])
  with self.assertRaises(access.Denied):access.guard(self.c,self.u,'/api/attendance',{'employee':self.e[1]})
 def test_http_enforcement(self):
  import server, threading, http.client, json
  previous=server.DB;server.DB=str(self.path)
  httpd=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler);thread=threading.Thread(target=httpd.serve_forever,daemon=True);thread.start()
  conn=http.client.HTTPConnection('127.0.0.1',httpd.server_port,timeout=5)
  try:
   conn.request('POST','/api/login',json.dumps({'username':'hr','password':'very-long-password'}),{'Content-Type':'application/json'});r=conn.getresponse();self.assertEqual(r.status,200);cookie=r.getheader('Set-Cookie').split(';')[0];r.read()
   conn.request('GET','/api/state',headers={'Cookie':cookie});r=conn.getresponse();self.assertEqual(r.status,403);self.assertEqual(json.loads(r.read())['code'],'password_change_required')
   conn.request('GET','/api/state/bootstrap',headers={'Cookie':cookie});r=conn.getresponse();boot=json.loads(r.read());self.assertTrue(boot['account_security']['must_change_password'])
   conn.request('POST','/api/account/password',json.dumps({'password':'very-long-password','new_password':'hr-strong-new-password'}),{'Cookie':cookie,'X-CSRF-Token':boot['csrf'],'Content-Type':'application/json'});r=conn.getresponse();self.assertEqual(r.status,200);cookie=r.getheader('Set-Cookie').split(';')[0];r.read()
   conn.request('GET','/api/state',headers={'Cookie':cookie});r=conn.getresponse();self.assertEqual(r.status,200);s=json.loads(r.read());self.assertEqual(len(s['employees']),1);self.assertNotIn('payroll',s)
   headers={'Cookie':cookie,'X-CSRF-Token':s['csrf'],'Content-Type':'application/json'}
   for path,data,expected in [('/api/reports/run',{},403),('/api/attendance',{'employee':self.e[1],'day':'2025-01-01','arrival':'08:00'},403),('/api/attendance',{'employee':self.e[0],'day':'2025-01-01','arrival':'08:00'},200),('/api/access/restore',{'user':self.hr,'confirm':True},403)]:
    conn.request('POST',path,json.dumps(data),headers);r=conn.getresponse();self.assertEqual(r.status,expected);r.read()
   conn.request('GET','/api/documents/download/1',headers={'Cookie':cookie});r=conn.getresponse();self.assertEqual(r.status,403);r.read()
  finally:
   conn.close();httpd.shutdown();httpd.server_close();thread.join(timeout=5);server.DB=previous
if __name__=='__main__':unittest.main()

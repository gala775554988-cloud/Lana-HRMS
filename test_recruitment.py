import unittest,tempfile,datetime as dt,sqlite3
from pathlib import Path
import core,structure,recruitment as r
class RecruitmentTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db';core.bootstrap(self.path,'admin','very-long-password');self.c=core.connect(self.path);self.u=self.c.execute('SELECT * FROM users').fetchone();i=core.add_user(self.c,self.u,{'username':'hr','password':'very-long-password','role':'hr'});self.hr=self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone();b=structure.branch(self.c,self.u,{'code':'B','name':'B','city':'R'});d=structure.department(self.c,self.u,{'branch':b,'name':'D'});self.p=structure.position(self.c,self.u,{'department':d,'title':'Specialist'});self.v=r.vacancy(self.c,self.hr,{'position':self.p,'slots':1});self.a=r.candidate(self.c,self.hr,{'vacancy':self.v,'name':'Applicant','email':'a@example.test'})
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def interviewed(self):
        for stage in ('screening','interview'):r.stage(self.c,self.hr,{'id':self.a,'stage':stage})
        i=r.interview(self.c,self.hr,{'candidate':self.a,'scheduled':'2026-01-01T10:00','interviewer':self.hr['id']});r.interview_result(self.c,self.hr,{'id':i,'result':'passed','note':'OK'});return i
    def offer(self,start='2020-01-01'):
        self.interviewed();return r.offer(self.c,self.hr,{'candidate':self.a,'base':100000,'allowance':20000,'start':start})
    def accepted(self,start='2020-01-01'):
        i=self.offer(start);r.offer_status(self.c,self.u,{'id':i,'status':'issued','reference':'issue-1'});r.offer_status(self.c,self.hr,{'id':i,'status':'accepted','reference':'signed-1'});return i
    def test_hire(self):
        i=self.accepted();e=r.hire(self.c,self.u,{'id':i,'number':'001'});s=r.snapshot(self.c,self.hr);self.assertEqual(s['candidates'][0]['employee'],e);self.assertEqual(s['vacancies'][0]['status'],'closed');self.assertEqual(len(s['onboarding_tasks']),4);self.assertEqual(self.c.execute('SELECT base FROM employees WHERE id=?',(e,)).fetchone()[0],100000);self.assertEqual(len(structure.snapshot(self.c,self.hr)['org_assignments']),1)
        t=s['onboarding_tasks'][0]['id'];r.complete(self.c,self.hr,{'id':t});self.assertEqual(r.get(self.c,self.hr,'onboarding_tasks',t)['done'],1)
        with self.assertRaises(core.Error):r.hire(self.c,self.u,{'id':i,'number':'002'})
    def test_no_skipping(self):
        with self.assertRaises(core.Error):r.stage(self.c,self.hr,{'id':self.a,'stage':'interview'})
        with self.assertRaises(core.Error):r.offer(self.c,self.hr,{'candidate':self.a,'base':1,'allowance':0,'start':'2020-01-01'})
    def test_offer_permissions(self):
        i=self.offer()
        with self.assertRaises(core.Error):r.offer_status(self.c,self.hr,{'id':i,'status':'issued','reference':'x'})
        with self.assertRaises(core.Error):r.offer_status(self.c,self.u,{'id':i,'status':'accepted','reference':'x'})
        with self.assertRaises(core.Error):r.hire(self.c,self.u,{'id':i,'number':'001'})
    def test_duplicate_candidate(self):
        with self.assertRaises(sqlite3.IntegrityError):r.candidate(self.c,self.hr,{'vacancy':self.v,'name':'Another','email':'A@example.test'})
    def test_future_start(self):
        i=self.accepted('9999-01-01');
        with self.assertRaises(core.Error):r.hire(self.c,self.u,{'id':i,'number':'001'})
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM employees').fetchone()[0],0)
    def test_scope(self):
        o=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('Other',)).lastrowid;i=self.c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(o,'other',self.u['password'],'admin')).lastrowid;u=self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone();self.assertEqual(r.snapshot(self.c,u)['candidates'],[])
        with self.assertRaises(core.Error):r.stage(self.c,u,{'id':self.a,'stage':'screening'})
        i=core.add_user(self.c,self.u,{'username':'fin','password':'very-long-password','role':'finance'});u=self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone();self.assertEqual(core.snapshot(self.c,u)['candidates'],[])
        with self.assertRaises(core.Error):r.vacancy(self.c,u,{'position':self.p,'slots':1})
    def test_declined(self):
        i=self.offer();r.offer_status(self.c,self.u,{'id':i,'status':'issued','reference':'x'});r.offer_status(self.c,self.hr,{'id':i,'status':'declined','reference':'y'});self.assertEqual(r.snapshot(self.c,self.hr)['candidates'][0]['stage'],'rejected')

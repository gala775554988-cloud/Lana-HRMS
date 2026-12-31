import unittest,tempfile,datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo
import core, benefits as b, automation
class BenefitTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db';core.bootstrap(self.path,'admin','very-long-password');self.c=core.connect(self.path);self.a=self.c.execute('SELECT * FROM users').fetchone()
        def user(n,role='employee'):
            e=core.add_employee(self.c,self.a,dict(number=n,name=n,department='D',base=100));i=core.add_user(self.c,self.a,dict(username=n,password='very-long-password',role=role,employee=e));return self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone()
        self.e=user('employee');self.o=user('other');self.h=user('hr','hr');self.f=user('finance','finance');self.p=b.policy(self.c,self.a,dict(provider='Insurer',reference='P1',plan='A',start='2026-01-01',end='2026-12-31'));self.dep=b.dependent(self.c,self.a,dict(employee=self.e['employee'],name='Dependent',relationship='child'))
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def cov(self,**kw):return b.coverage(self.c,self.h,dict(employee=self.e['employee'],policy=self.p,member_ref='M1',start='2026-11-01',end='2026-12-01',**{})|kw)
    def test_coverage_and_dependents(self):
        self.cov();self.cov(dependent=self.dep,member_ref='M2');s=b.snapshot(self.c,self.e);self.assertEqual(len(s['insurance_coverage']),2);self.assertEqual(len(s['insurance_dependents']),1);self.assertEqual(len(s['insurance_policies']),1)
    def test_wrong_dependent(self):self.assertRaises(core.Error,self.cov,employee=self.o['employee'],dependent=self.dep)
    def test_bounds(self):self.assertRaises(core.Error,self.cov,end='2027-01-01')
    def test_overlap(self):
        self.cov();self.assertRaises(core.Error,self.cov,member_ref='M2')
    def test_end_and_renew(self):
        i=self.cov();b.end_record(self.c,self.h,dict(kind='coverage',id=i,end='2026-11-15'));self.cov(start='2026-11-16',member_ref='M2');self.assertRaises(core.Error,b.end_record,self.c,self.h,dict(kind='coverage',id=i,end='2026-11-20'))
    def test_privacy(self):
        self.cov(dependent=self.dep);self.assertFalse(b.snapshot(self.c,self.o)['insurance_coverage']);self.assertFalse(b.snapshot(self.c,self.f)['insurance_policies']);self.assertRaises(core.Error,b.dependent,self.c,self.e,dict(employee=self.e['employee'],name='X',relationship='child'));self.assertRaises(core.Error,b.coverage,self.c,self.f,{})
    def test_tenant(self):
        org=self.c.execute("INSERT INTO organizations(name) VALUES ('Other')").lastrowid;u=dict(self.a)|{'org':org};self.assertFalse(b.snapshot(self.c,u)['insurance_policies']);self.assertRaises(core.Error,b.coverage,self.c,u,dict(employee=self.e['employee'],policy=self.p))
    def test_benefit(self):
        t=b.benefit(self.c,self.h,dict(name='Benefit',description='Description'));d=dict(employee=self.e['employee'],benefit=t,start='2026-11-01',end='2026-12-01',reference='B');i=b.assign(self.c,self.h,d);self.assertRaises(core.Error,b.assign,self.c,self.h,d);self.assertEqual(len(b.snapshot(self.c,self.e)['benefit_assignments']),1);b.end_record(self.c,self.h,dict(kind='benefit',id=i,end='2026-11-15'));self.assertEqual(self.c.execute('SELECT base FROM employees WHERE id=?',(self.e['employee'],)).fetchone()[0],100)
    def test_reminder(self):
        self.cov();automation.configure(self.c,self.a,dict(kind='insurance_expiry',enabled=True,days=7,hour=9,repeat='once'));now=dt.datetime(2026,11,26,10,tzinfo=ZoneInfo('Asia/Riyadh'));self.assertEqual(automation.run_org(self.c,self.a['org'],now),3);self.assertEqual(automation.run_org(self.c,self.a['org'],now),0);self.assertFalse(automation.snapshot(self.c,self.o)['automation_notices']);self.assertEqual(len(automation.snapshot(self.c,self.e)['automation_notices']),1)

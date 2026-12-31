import unittest
import core, social_insurance as si, payroll_extra
from test_personnel_changes import PersonnelTest as Fixture
class InsuranceTest(unittest.TestCase):
 setUp=Fixture.setUp
 tearDown=Fixture.tearDown
 def submit(self,**kw):return si.submit(self.c,self.a,dict({'employee':self.e,'period':'2026-11','employee_amount':50000,'employer_amount':70000,'reference':'verified'},**kw))
 def approve(self,i):return si.decide(self.c,self.f,{'id':i,'status':'approved'})
 def test_review_and_payroll(self):
    i=self.submit();self.assertRaises(core.Error,core.draft,self.c,self.f,{'period':'2026-11'});self.assertRaises(core.Error,si.decide,self.c,self.a,{'id':i,'status':'approved'});self.approve(i);r=core.draft(self.c,self.f,{'period':'2026-11'});self.assertEqual(self.c.execute('SELECT net FROM payroll_lines WHERE run=?',(r,)).fetchone()[0],450000);self.assertEqual(si.snapshot(self.c,self.a)['insurance_run_costs'][0]['employer_amount'],70000)
 def test_duplicate(self):
    self.submit();self.assertRaises(core.Error,self.submit);self.assertRaises(core.Error,payroll_extra.create,self.c,self.a,{'employee':self.e,'period':'2026-11','kind':'insurance','amount':10,'reference':'other','note':'test'})
 def test_privacy(self):
    i=self.submit();self.assertFalse(si.snapshot(self.c,self.other)['insurance_monthly']);self.assertFalse(si.snapshot(self.c,self.h)['insurance_monthly']);self.assertRaises(core.Error,si.decide,self.c,self.other,{'id':i,'status':'approved'})
 def test_zero_employee(self):
    self.approve(self.submit(employee_amount=0));r=core.draft(self.c,self.f,{'period':'2026-11'});self.assertEqual(self.c.execute('SELECT net FROM payroll_lines WHERE run=?',(r,)).fetchone()[0],500000)
 def test_locked(self):
    core.draft(self.c,self.f,{'period':'2026-11'});self.assertRaises(core.Error,self.submit)

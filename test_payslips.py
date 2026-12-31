import unittest,core,payslips,payroll_final
from test_personnel_changes import PersonnelTest as Fixture
class PayslipTest(unittest.TestCase):
 setUp=Fixture.setUp
 tearDown=Fixture.tearDown
 def employee(self, eid=None):
    i=self.c.execute("INSERT INTO users(org,username,password,role,employee) VALUES (1,?,'unused','employee',?)",('emp'+str(eid or self.e),eid or self.e)).lastrowid
    return self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone()
 def final(self,r):
    uid=self.c.execute("INSERT INTO users(org,username,password,role) VALUES (1,?,'unused','finance')",('final'+str(r),)).lastrowid
    payroll_final.approve_final(self.c,self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone(),{'id':r})
 def runpay(self,review=True,final=True):
    r=core.draft(self.c,self.f,{'period':'2026-11'})
    if review:core.review(self.c,self.a,{'id':r})
    if review and final:self.final(r)
    return r
 def test_publish(self):
    e=self.employee();r=self.runpay(final=False);self.assertFalse(payslips.snapshot(self.c,e)['payslips'])
    with self.assertRaises(core.Error):payslips.publish(self.c,self.a,{'run':r})
    self.final(r);payslips.publish(self.c,self.a,{'run':r});self.assertEqual(payslips.snapshot(self.c,e)['payslips'][0]['net'],500000);self.assertEqual(self.c.execute("SELECT COUNT(*) FROM automation_notices WHERE kind='payslip'").fetchone()[0],1)
    with self.assertRaises(core.Error):payslips.publish(self.c,self.a,{'run':r})
 def test_draft(self):
    with self.assertRaises(core.Error):payslips.publish(self.c,self.a,{'run':self.runpay(False)})
 def test_scope(self):
    r=self.runpay();payslips.publish(self.c,self.a,{'run':r});self.assertFalse(payslips.snapshot(self.c,self.other)['payslips']);self.assertFalse(payslips.snapshot(self.c,self.h)['payslips'])
    with self.assertRaises(core.Error):payslips.publish(self.c,self.other,{'run':r})
 def test_employee_isolation(self):
    e=self.employee();eid=core.add_employee(self.c,self.a,{'number':'2','name':'Second','department':'D','base':100});other=self.employee(eid);r=self.runpay();payslips.publish(self.c,self.a,{'run':r});self.assertEqual([x['employee'] for x in payslips.snapshot(self.c,other)['payslips']],[eid]);self.assertEqual(len(payslips.snapshot(self.c,e)['payslips']),1)
 def test_certificate(self):
    e=self.employee();i=payslips.request(self.c,e,{'purpose':'Bank'});self.assertIsNone(payslips.snapshot(self.c,e)['salary_certificates'][0]['body']);payslips.decide(self.c,self.f,{'id':i,'status':'issued'});self.assertEqual(payslips.snapshot(self.c,e)['salary_certificates'][0]['body']['base'],500000)
    with self.assertRaises(core.Error):payslips.decide(self.c,self.f,{'id':i,'status':'issued'})
 def test_certificate_scope(self):
    e=self.employee();i=payslips.request(self.c,e,{'purpose':'Bank'})
    for u in (e,self.h,self.other):
      with self.assertRaises(core.Error):payslips.decide(self.c,u,{'id':i,'status':'issued'})
if __name__=='__main__':unittest.main()

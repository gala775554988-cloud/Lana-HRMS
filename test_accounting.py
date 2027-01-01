import unittest
import core, accounting, costing, payroll_extra, access, payroll_final
from test_personnel_changes import PersonnelTest as Fixture
class AccountingTest(unittest.TestCase):
 setUp=Fixture.setUp
 tearDown=Fixture.tearDown
 def accounts(self):
    return {k:accounting.create(self.c,self.a,{'code':str(i),'name':k,'kind':t}) for i,(k,t) in enumerate([('expense','expense'),('payable','liability'),('clearing','clearing')],1)}
 def final(self,r):
    uid=self.c.execute("INSERT INTO users(org,username,password,role) VALUES (1,?,'unused','finance')",('final'+str(r),)).lastrowid
    payroll_final.approve_final(self.c,self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone(),{'id':r})
 def run_payroll(self,review=True,final=True):
    r=core.draft(self.c,self.f,{'period':'2026-11'})
    if review:core.review(self.c,self.a,{'id':r})
    if review and final:self.final(r)
    return r
 def proposal(self,r,ac):return accounting.propose(self.c,self.a,{'run':r,'note':'Payroll',**ac})
 def test_balanced_and_duplicate(self):
    a=self.accounts();r=self.run_payroll(final=False)
    with self.assertRaises(core.Error):self.proposal(r,a)
    self.final(r);i=self.proposal(r,a);j=accounting.snapshot(self.c,self.f)['ledger_journals'][0];self.assertEqual(sum(l['debit'] for l in j['lines']),500000);self.assertEqual(sum(l['credit'] for l in j['lines']),500000)
    with self.assertRaises(core.Error):self.proposal(r,a)
    with self.assertRaises(core.Error):accounting.decide(self.c,self.a,{'id':i,'decision':'reviewed','note':'self'})
    accounting.decide(self.c,self.f,{'id':i,'decision':'reviewed','note':'ok'})
    self.assertEqual(self.c.execute('SELECT status FROM payroll WHERE id=?',(r,)).fetchone()[0],'approved')
    with self.assertRaises(core.Error):self.proposal(r,a)
 def test_discount_and_centers(self):
    a=self.accounts();ids=[costing.create(self.c,self.a,{'code':k,'name':k,'kind':'project'}) for k in ('P1','P2')];p=costing.propose(self.c,self.a,{'employee':self.e,'effective':'2026-11','note':'split','parts':[{'center':k,'bps':5000} for k in ids]});costing.decide(self.c,self.f,{'id':p,'decision':'approved','note':'ok'})
    adj=payroll_extra.create(self.c,self.a,{'employee':self.e,'period':'2026-11','kind':'deduction','reference':'D','note':'test','amount':123});payroll_extra.decide(self.c,self.f,{'id':adj,'status':'approved'})
    i=self.proposal(self.run_payroll(),a);lines=accounting.snapshot(self.c,self.a)['ledger_journals'][0]['lines'];self.assertEqual([l['debit'] for l in lines if l['debit']],[250000,250000]);self.assertEqual(sorted(l['credit'] for l in lines if l['credit']),[123,499877])
 def test_review_first(self):
    a=self.accounts();r=self.run_payroll(False)
    with self.assertRaises(core.Error):self.proposal(r,a)
 def test_privacy_and_scope(self):
    a=self.accounts();r=self.run_payroll();self.proposal(r,a);self.assertEqual(accounting.snapshot(self.c,self.h),{});self.assertEqual(accounting.snapshot(self.c,self.other)['ledger_journals'],[])
    with self.assertRaises(core.Error):accounting.propose(self.c,self.other,{'run':r,'note':'x',**a})
    with self.assertRaises(core.Error):accounting.create(self.c,self.h,{'code':'X','name':'X','kind':'expense'})
 def test_rejection_preserves_history(self):
    a=self.accounts();r=self.run_payroll();i=self.proposal(r,a);accounting.decide(self.c,self.f,{'id':i,'decision':'rejected','note':'retry'});self.assertNotEqual(i,self.proposal(r,a));self.assertEqual(len(accounting.snapshot(self.c,self.a)['ledger_journals']),2)
 def test_missing_costs(self):
    a=self.accounts();r=self.run_payroll();self.c.execute('DELETE FROM cost_run_parts WHERE run=?',(r,))
    with self.assertRaises(core.Error):self.proposal(r,a)
    self.assertEqual(self.c.execute('SELECT COUNT(*) FROM ledger_journals').fetchone()[0],0)
 def test_bad_mapping(self):
    a=self.accounts();r=self.run_payroll();a['clearing']=a['payable']
    with self.assertRaises(core.Error):self.proposal(r,a)
 def test_review_unbalanced(self):
    a=self.accounts();i=self.proposal(self.run_payroll(),a);self.c.execute('UPDATE ledger_lines SET credit=credit+1 WHERE journal=? AND credit>0',(i,))
    with self.assertRaises(core.Error):accounting.decide(self.c,self.f,{'id':i,'decision':'reviewed','note':'bad'})
if __name__=='__main__':unittest.main()

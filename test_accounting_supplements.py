import unittest
import core, accounting, loans, expenses, payroll_extra
from test_accounting import AccountingTest as Fixture
class SupplementTest(unittest.TestCase):
 setUp=Fixture.setUp
 tearDown=Fixture.tearDown
 accounts=Fixture.accounts
 run_payroll=Fixture.run_payroll
 final=Fixture.final
 proposal=Fixture.proposal
 def asset(self,code):return accounting.create(self.c,self.a,{'code':code,'name':code,'kind':'asset'})
 def loan(self):
    i=loans.request(self.c,self.a,{'employee':self.e,'principal':10000,'months':2,'first_period':'2026-11','reason':'test'});loans.decide(self.c,self.f,{'id':i,'status':'approved'});loans.disburse(self.c,self.a,{'id':i,'reference':'ref'});return i
 def review(self,i):accounting.supplement_decide(self.c,self.f,{'id':i,'decision':'reviewed','note':'ok'})
 def test_loan_and_recovery(self):
    a=self.accounts();r=self.asset('AR');cash=self.asset('CASH');l=self.loan();d={'kind':'loan','source':l,'receivable':r,'cash':cash,'note':'test'};i=accounting.supplement(self.c,self.a,d)
    with self.assertRaises(core.Error):accounting.supplement(self.c,self.a,d)
    with self.assertRaises(core.Error):accounting.supplement_decide(self.c,self.a,{'id':i,'decision':'reviewed','note':'self'})
    self.review(i);j=self.proposal(self.run_payroll(),a);accounting.decide(self.c,self.f,{'id':j,'decision':'reviewed','note':'ok'});k=accounting.supplement(self.c,self.a,{'kind':'settlement','source':j,'receivable':r,'note':'test'});x=accounting.snapshot(self.c,self.a)['ledger_supplements'][0];self.assertEqual(sum(z['debit'] for z in x['lines']),5000);self.assertEqual(sum(z['credit'] for z in x['lines']),5000);self.review(k)
    self.assertEqual(accounting.snapshot(self.c,self.h),{});self.assertEqual(accounting.snapshot(self.c,self.other)['ledger_supplements'],[])
 def test_claim_reclassification(self):
    a=self.accounts();ex=accounting.create(self.c,self.a,{'code':'EXP','name':'Claims','kind':'expense'});i=expenses.submit(self.c,self.h,{'employee':self.e,'kind':'expense','reference':'X','description':'Test','start':'2026-11-01','end':'2026-11-01','amount':1234});expenses.decide(self.c,self.f,{'id':i,'stage':1,'decision':'approved'});adj=expenses.handoff(self.c,self.a,{'id':i,'period':'2026-11'});payroll_extra.decide(self.c,self.f,{'id':adj,'status':'approved'});j=self.proposal(self.run_payroll(),a);accounting.decide(self.c,self.f,{'id':j,'decision':'reviewed','note':'ok'});k=accounting.supplement(self.c,self.a,{'kind':'settlement','source':j,'claim_expense':ex,'note':'test'});x=accounting.snapshot(self.c,self.a)['ledger_supplements'][0];self.assertEqual(sum(z['debit'] for z in x['lines']),1234);self.assertEqual(sum(z['credit'] for z in x['lines']),1234)
 def test_missing_source_review(self):
    a=self.accounts();r=self.asset('AR');self.loan();j=self.proposal(self.run_payroll(),a);d={'kind':'settlement','source':j,'receivable':r,'note':'test'}
    with self.assertRaises(core.Error):accounting.supplement(self.c,self.a,d)
    accounting.decide(self.c,self.f,{'id':j,'decision':'reviewed','note':'ok'})
    with self.assertRaises(core.Error):accounting.supplement(self.c,self.a,d)
    self.assertFalse(accounting.snapshot(self.c,self.a)['ledger_supplements'])

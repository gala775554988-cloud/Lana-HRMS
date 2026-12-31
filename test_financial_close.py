import unittest
import core, accounting, financial_close, integrations
from test_accounting import AccountingTest as Fixture
class CloseTest(unittest.TestCase):
 setUp=Fixture.setUp
 tearDown=Fixture.tearDown
 accounts=Fixture.accounts
 final=Fixture.final
 run_payroll=Fixture.run_payroll
 proposal=Fixture.proposal
 def ready(self):
    j=self.proposal(self.run_payroll(),self.accounts());accounting.decide(self.c,self.f,{'id':j,'decision':'reviewed','note':'ok'});return j
 def close_draft(self):return financial_close.propose(self.c,self.a,{'period':'2026-11','note':'review'})
 def test_close_and_guard(self):
    self.ready();i=self.close_draft()
    with self.assertRaises(core.Error):financial_close.decide(self.c,self.a,{'id':i,'decision':'closed','note':'self'})
    financial_close.decide(self.c,self.f,{'id':i,'decision':'closed','note':'ok'})
    self.assertEqual(financial_close.snapshot(self.c,self.a)['financial_closes'][0]['debit'],500000)
    with self.assertRaises(core.Error):financial_close.guard(self.c,self.a['org'],'2026-11')
    financial_close.guard(self.c,self.other['org'],'2026-11')
    with self.assertRaises(core.Error):self.close_draft()
 def test_missing_or_draft(self):
    with self.assertRaises(core.Error):self.close_draft()
    self.proposal(self.run_payroll(),self.accounts())
    with self.assertRaises(core.Error):self.close_draft()
 def test_changed_manifest(self):
    j=self.ready();i=self.close_draft();self.c.execute('UPDATE ledger_lines SET description=? WHERE journal=?',('changed',j))
    with self.assertRaises(core.Error):financial_close.decide(self.c,self.f,{'id':i,'decision':'closed','note':'ok'})
    financial_close.decide(self.c,self.f,{'id':i,'decision':'rejected','note':'retry'});self.assertNotEqual(i,self.close_draft())
 def test_privacy(self):
    self.ready();i=self.close_draft();self.assertEqual(financial_close.snapshot(self.c,self.h),{});self.assertEqual(financial_close.snapshot(self.c,self.other)['financial_closes'],[])
    with self.assertRaises(core.Error):financial_close.decide(self.c,self.other,{'id':i,'decision':'closed','note':'x'})
 def test_removed_provider(self):
    invalid='o'+'doo'
    with self.assertRaises(core.Error):integrations.configure(self.c,self.a,{'provider':invalid})
    with self.assertRaises(core.Error):integrations.preview(self.c,self.a,{'source':invalid,'csv':'x'})
    self.assertNotIn(invalid,[p['provider'] for p in integrations.snapshot(self.c,self.a)['integration_plans']])

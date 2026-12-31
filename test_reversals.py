import unittest
import core, accounting, financial_close
from test_accounting import AccountingTest as Fixture

class ReversalTest(unittest.TestCase):
    setUp=Fixture.setUp
    tearDown=Fixture.tearDown
    accounts=Fixture.accounts
    run_payroll=Fixture.run_payroll
    final=Fixture.final
    proposal=Fixture.proposal
    def source(self):
        i=self.proposal(self.run_payroll(),self.accounts())
        accounting.decide(self.c,self.f,{'id':i,'decision':'reviewed','note':'verified'})
        return i
    def data(self,i,**kw):return {'source_type':'payroll','source':i,'period':'2026-11','note':'correction',**kw}
    def test_exact_swap_and_preserved_original(self):
        i=self.source();before=[tuple(r) for r in self.c.execute('SELECT * FROM ledger_lines WHERE journal=?',(i,))]
        r=accounting.reverse(self.c,self.a,self.data(i))
        lines=self.c.execute('SELECT debit,credit FROM ledger_reversal_lines WHERE journal=?',(r,)).fetchall()
        self.assertEqual([tuple(x) for x in lines],[(x[-1],x[-2]) for x in before])
        with self.assertRaises(core.Error):accounting.reverse_decide(self.c,self.a,{'id':r,'decision':'reviewed','note':'self'})
        accounting.reverse_decide(self.c,self.f,{'id':r,'decision':'reviewed','note':'independent'})
        self.assertEqual([tuple(x) for x in self.c.execute('SELECT * FROM ledger_lines WHERE journal=?',(i,))],before)
        m=financial_close.reconcile(self.c,self.a,'2026-11');self.assertEqual(m['issues'],[])
        self.assertTrue(all(x['debit']==x['credit'] for x in m['accounts']))
    def test_duplicate_and_retry_rejected(self):
        i=self.source();r=accounting.reverse(self.c,self.a,self.data(i))
        with self.assertRaises(core.Error):accounting.reverse(self.c,self.a,self.data(i))
        accounting.reverse_decide(self.c,self.f,{'id':r,'decision':'rejected','note':'wrong'})
        self.assertNotEqual(accounting.reverse(self.c,self.a,self.data(i)),r)
    def test_cross_tenant_roles_and_earlier_period(self):
        i=self.source()
        for u in (self.other,self.h):
            with self.assertRaises(core.Error):accounting.reverse(self.c,u,self.data(i))
        self.assertEqual(accounting.snapshot(self.c,self.other)['ledger_reversals'],[])
        with self.assertRaises(core.Error):accounting.reverse(self.c,self.a,self.data(i,period='2026-10'))
    def test_closed_period_cannot_reverse_but_next_period_can(self):
        i=self.source();p=financial_close.propose(self.c,self.a,{'period':'2026-11','note':'close'})
        financial_close.decide(self.c,self.f,{'id':p,'decision':'closed','note':'verified'})
        with self.assertRaises(core.Error):accounting.reverse(self.c,self.a,self.data(i))
        self.assertTrue(accounting.reverse(self.c,self.a,self.data(i,period='2026-12')))
    def test_pending_reversal_blocks_closure_and_manifest_change(self):
        i=self.source();p=financial_close.propose(self.c,self.a,{'period':'2026-11','note':'close'})
        r=accounting.reverse(self.c,self.a,self.data(i))
        with self.assertRaises(core.Error):financial_close.decide(self.c,self.f,{'id':p,'decision':'closed','note':'stale'})
        self.assertTrue(financial_close.reconcile(self.c,self.a,'2026-11')['issues'])
        accounting.reverse_decide(self.c,self.f,{'id':r,'decision':'reviewed','note':'ok'})
        with self.assertRaises(core.Error):financial_close.decide(self.c,self.f,{'id':p,'decision':'closed','note':'still changed'})
    def test_atomic_balanced_replacement_with_account_snapshots(self):
        i=self.source()
        a=accounting.create(self.c,self.a,{'code':'CORRECTED','name':'Corrected expense','kind':'expense'})
        payable=self.c.execute("SELECT id FROM ledger_accounts WHERE kind='liability' AND org=?",(self.a['org'],)).fetchone()[0]
        replacement=[{'account':a,'debit':400000,'credit':0,'center':'P1'},{'account':payable,'debit':0,'credit':400000}]
        r=accounting.reverse(self.c,self.a,self.data(i,replacement=replacement))
        accounting.reverse_decide(self.c,self.f,{'id':r,'decision':'reviewed','note':'replacement verified'})
        m=financial_close.reconcile(self.c,self.a,'2026-11');self.assertEqual(m['issues'],[])
        self.assertEqual(next(x for x in m['accounts'] if x['code']=='CORRECTED')['debit'],400000)
        self.assertEqual(sum(x['debit']-x['credit'] for x in m['accounts']),0)
    def test_invalid_replacement_rolls_back_all_lines(self):
        i=self.source();account=self.c.execute('SELECT id FROM ledger_accounts LIMIT 1').fetchone()[0]
        for replacement in ([{'account':account,'debit':1}], [{'account':account,'debit':True}], [{'account':999999,'debit':1,'credit':0}], 'invalid'):
            with self.assertRaises(core.Error):accounting.reverse(self.c,self.a,self.data(i,replacement=replacement))
            self.assertEqual(self.c.execute('SELECT count(*) FROM ledger_reversals').fetchone()[0],0)
            self.assertEqual(self.c.execute('SELECT count(*) FROM ledger_reversal_lines').fetchone()[0],0)

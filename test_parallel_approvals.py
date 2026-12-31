import unittest
import test_approvals as fixtures
import core, approvals, custom_routes, loans, inbox

class ParallelApprovalsTest(unittest.TestCase):
    setUp=fixtures.ApprovalsTest.setUp
    tearDown=fixtures.ApprovalsTest.tearDown
    user=fixtures.ApprovalsTest.user
    leave=fixtures.ApprovalsTest.leave
    case=fixtures.ApprovalsTest.case
    decision=fixtures.ApprovalsTest.decision
    balance=fixtures.ApprovalsTest.balance
    def config(self,ids=None,kind='leave',last='hr'):
        return custom_routes.configure(self.c,self.admin,{'kind':kind,'steps':[{'type':'parallel','value':ids or [self.manager['id'],self.out['id']]},{'type':'role','value':last}]})
    def cases(self,u):return approvals.snapshot(self.c,u)['approval_cases']
    def test_all_reviewers_before_final(self):
        self.config();self.leave();i=self.case()
        self.decision(self.out,i);self.assertEqual(self.balance(),10);self.assertEqual(self.cases(self.emp)[0]['parallel_approved'],1)
        self.assertEqual(inbox.snapshot(self.c,self.out)['review_inbox'],[])
        for u in (self.out,self.hr,self.emp):
            with self.assertRaises(core.Error):self.decision(u,i)
        self.decision(self.manager,i);self.assertEqual(self.cases(self.emp)[0]['stage'],2)
        self.decision(self.hr,i);self.assertEqual(self.balance(),7)
    def test_parallel_rejection(self):
        self.config();self.leave();i=self.case();self.decision(self.manager,i);self.decision(self.out,i,'rejected','سبب')
        self.assertEqual(self.balance(),10);self.assertEqual(self.cases(self.emp)[0]['status'],'rejected')
        with self.assertRaises(core.Error):self.decision(self.hr,i)
    def test_no_parallel_final_or_duplicates(self):
        for steps in ([{'type':'parallel','value':[self.admin['id'],self.hr['id']]}],[{'type':'parallel','value':[self.manager['id']]*2},{'type':'role','value':'hr'}]):
            with self.assertRaises(core.Error):custom_routes.configure(self.c,self.admin,{'kind':'leave','steps':steps})
    def test_other_route_engines_reject_parallel(self):
        with self.assertRaises(core.Error):custom_routes.validate_steps(self.c,self.admin,'leave',[{'type':'parallel','value':[self.manager['id'],self.out['id']]},{'type':'role','value':'hr'}])
    def test_snapshot_unchanged(self):
        self.config();self.leave();i=self.case();custom_routes.configure(self.c,self.admin,{'kind':'leave','steps':[{'type':'role','value':'hr'}]})
        with self.assertRaises(core.Error):self.decision(self.hr,i)
        self.decision(self.manager,i);self.decision(self.out,i);self.decision(self.hr,i);self.assertEqual(self.balance(),7)
    def test_conflict_final_and_parallel(self):
        self.config([self.manager['id'],self.hr['id']]);
        with self.assertRaises(core.Error):self.leave()
        self.config([self.manager['id'],self.hr['id']],last='admin');self.leave();i=self.case();self.decision(self.hr,i);self.decision(self.manager,i)
        with self.assertRaises(core.Error):self.decision(self.hr,i)
        self.decision(self.admin,i);self.assertEqual(self.balance(),7)
    def test_creator_cannot_be_parallel(self):
        self.config([self.emp['id'],self.manager['id']]);
        with self.assertRaises(core.Error):self.leave()
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM requests').fetchone()[0],0)
    def make_two(self):
        self.leave();i=self.case();core.leave(self.c,self.emp,{'start':'2027-02-01','end':'2027-02-03'});j=self.c.execute('SELECT MAX(id) FROM approval_cases').fetchone()[0];return i,j
    def bulk(self,u,items,status='approved',note=''):
        return approvals.bulk_decide(self.c,u,{'items':[{'id':i,'stage':s} for i,s in items],'status':status,'note':note})
    def test_bulk_success_and_stale(self):
        i,j=self.make_two();self.assertEqual(self.bulk(self.manager,[(i,1),(j,1)]),2)
        with self.assertRaises(core.Error):self.bulk(self.hr,[(i,1),(j,2)])
        self.assertEqual(self.balance(),10);self.bulk(self.hr,[(i,2),(j,2)]);self.assertEqual(self.balance(),4)
    def test_bulk_rollback(self):
        i,j=self.make_two();self.bulk(self.manager,[(i,1),(j,1)]);self.c.execute('UPDATE balances SET days=4 WHERE employee=?',(self.e,))
        with self.assertRaises(core.Error):self.bulk(self.hr,[(i,2),(j,2)])
        self.assertEqual(self.balance(),4);self.assertEqual([r['status'] for r in self.cases(self.emp)],['pending','pending'])
    def test_bulk_invalid_and_unauthorized(self):
        i,j=self.make_two()
        for items in ([(i,1),(i,1)],[(i,1),(999999,1)],[]):
            with self.assertRaises(core.Error):self.bulk(self.manager,items)
        with self.assertRaises(core.Error):self.bulk(self.out,[(i,1),(j,1)])
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM approval_decisions').fetchone()[0],0)
    def test_bulk_parallel_vote(self):
        self.config();i,j=self.make_two();self.bulk(self.manager,[(i,1),(j,1)]);self.assertEqual(self.c.execute('SELECT COUNT(*) FROM parallel_approval_votes').fetchone()[0],2)
        self.bulk(self.out,[(i,1),(j,1)]);self.bulk(self.hr,[(i,2),(j,2)]);self.assertEqual(self.balance(),4)
if __name__=='__main__':unittest.main()

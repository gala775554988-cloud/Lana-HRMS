import unittest
import core, approvals, custom_routes, inbox
import test_approvals as fixtures

class ApprovalModesTest(unittest.TestCase):
    setUp=fixtures.ApprovalsTest.setUp
    tearDown=fixtures.ApprovalsTest.tearDown
    user=fixtures.ApprovalsTest.user
    leave=fixtures.ApprovalsTest.leave
    case=fixtures.ApprovalsTest.case
    decision=fixtures.ApprovalsTest.decision
    balance=fixtures.ApprovalsTest.balance
    def config(self,ids=None,mode='any'):
        custom_routes.configure(self.c,self.admin,{'kind':'leave','steps':[{'type':'parallel','value':ids or [self.manager['id'],self.out['id']],'mode':mode},{'type':'role','value':'hr'}]})
    def named(self):
        custom_routes.configure(self.c,self.admin,{'kind':'leave','steps':[{'type':'user','value':self.manager['id']},{'type':'role','value':'hr'}]})
    def transfer(self,u,uid,stage=1,reason='absence'):
        return approvals.delegate(self.c,u,{'id':self.case(),'stage':stage,'user':uid,'reason':reason})
    def test_any_vote_advances(self):
        self.config();self.leave();i=self.case();self.decision(self.out,i)
        self.assertEqual(self.balance(),10);self.assertEqual(approvals.snapshot(self.c,self.emp)['approval_cases'][0]['stage'],2)
        with self.assertRaises(core.Error):self.decision(self.manager,i)
        self.decision(self.hr,i);self.assertEqual(self.balance(),7)
    def test_any_rejection(self):
        self.config();self.leave();self.decision(self.manager,self.case(),'rejected','reason');self.assertEqual(self.balance(),10)
        with self.assertRaises(core.Error):self.decision(self.out,self.case())
    def test_independent_final(self):
        self.config([self.hr['id'],self.manager['id']]);self.leave();i=self.case()
        with self.assertRaises(core.Error):self.decision(self.hr,i)
        self.decision(self.manager,i);self.decision(self.hr,i);self.assertEqual(self.balance(),7)
    def test_invalid_mode(self):
        with self.assertRaises(core.Error):self.config(mode='unknown')
    def test_saved_route_mode(self):
        self.config();self.leave();self.config(mode='all');self.decision(self.manager,self.case());self.assertEqual(approvals.snapshot(self.c,self.emp)['approval_cases'][0]['stage'],2)
    def test_delegate(self):
        self.named();self.leave();self.transfer(self.admin,self.out['id']);i=self.case()
        with self.assertRaises(core.Error):self.decision(self.manager,i)
        self.assertEqual(inbox.snapshot(self.c,self.out)['review_inbox'][0]['id'],i)
        self.decision(self.out,i);self.decision(self.hr,i);self.assertEqual(self.balance(),7)
    def test_delegate_constraints(self):
        self.named();self.leave()
        for actor,uid in [(self.manager,self.out['id']),(self.admin,self.emp['id']),(self.admin,self.fin['id']),(self.admin,self.manager['id'])]:
            with self.assertRaises(core.Error):self.transfer(actor,uid)
        self.decision(self.manager,self.case())
        with self.assertRaises(core.Error):self.transfer(self.admin,self.out['id'],stage=2)
    def test_parallel_cannot_delegate(self):
        self.config();self.leave()
        with self.assertRaises(core.Error):self.transfer(self.admin,self.out['id'])
if __name__=='__main__':unittest.main()

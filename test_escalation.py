import unittest,datetime as dt
from unittest.mock import patch
import core, approvals, custom_routes, escalation, inbox, automation
import test_approval_modes as fixtures
import test_inbox
class TempTest(unittest.TestCase):
    setUp=fixtures.ApprovalModesTest.setUp
    tearDown=fixtures.ApprovalModesTest.tearDown
    user=fixtures.ApprovalModesTest.user
    leave=fixtures.ApprovalModesTest.leave
    case=fixtures.ApprovalModesTest.case
    decision=fixtures.ApprovalModesTest.decision
    balance=fixtures.ApprovalModesTest.balance
    named=fixtures.ApprovalModesTest.named
    def schedule(self,**kw):
        d={'id':self.case(),'stage':1,'user':self.out['id'],'start':'2026-12-01','end':'2026-12-05','reason':'absence',**kw}
        with patch('escalation.today',return_value='2026-11-26'):return escalation.schedule(self.c,self.admin,d)
    def test_timed_and_decision(self):
        self.named();self.leave();self.schedule();i=self.case()
        with patch('escalation.today',return_value='2026-11-30'):
            self.assertFalse(inbox.snapshot(self.c,self.out)['review_inbox'])
        with patch('escalation.today',return_value='2026-12-03'):
            self.assertTrue(inbox.snapshot(self.c,self.out)['review_inbox']);self.assertFalse(inbox.snapshot(self.c,self.manager)['review_inbox'])
            with self.assertRaises(core.Error):self.decision(self.manager,i)
            self.decision(self.out,i);self.assertEqual(self.balance(),10);self.decision(self.hr,i);self.assertEqual(self.balance(),7)
    def test_expiry(self):
        self.named();self.leave();self.schedule()
        with patch('escalation.today',return_value='2026-12-06'):
            self.assertFalse(inbox.snapshot(self.c,self.out)['review_inbox']);self.assertTrue(inbox.snapshot(self.c,self.manager)['review_inbox'])
    def test_overlap_and_revoke(self):
        self.named();self.leave();i=self.schedule()
        with self.assertRaises(core.Error):self.schedule(start='2026-12-05',end='2026-12-07')
        escalation.revoke(self.c,self.admin,{'id':i});self.schedule()
    def test_invalid_substitute(self):
        self.named();self.leave()
        for uid in (self.fin['id'],self.emp['id'],self.manager['id']):
            with self.assertRaises(core.Error):self.schedule(user=uid)
    def test_no_final(self):
        self.named();self.leave();self.decision(self.manager,self.case())
        with self.assertRaises(core.Error):self.schedule(stage=2)
    def test_manual_transfer_blocked(self):
        self.named();self.leave();self.schedule()
        with patch('escalation.today',return_value='2026-12-01'):
            with self.assertRaises(core.Error):approvals.delegate(self.c,self.admin,{'id':self.case(),'stage':1,'user':self.manager['id'],'reason':'test'})
    def test_snapshot_admin(self):
        self.named();self.leave();self.schedule();self.assertEqual(len(core.snapshot(self.c,self.admin)['temporary_reviewers']),1);self.assertNotIn('temporary_reviewers',core.snapshot(self.c,self.emp))
class LevelsTest(unittest.TestCase):
    setUp=test_inbox.InboxTest.setUp
    tearDown=test_inbox.InboxTest.tearDown
    submit=test_inbox.InboxTest.submit
    notices=test_inbox.InboxTest.notices
    def test_levels(self):
        self.submit();c=self.c
        c.execute("INSERT INTO users(id,org,username,password,role) VALUES(6,1,'second','unused','admin')")
        second=c.execute('SELECT * FROM users WHERE id=6').fetchone()
        escalation.configure(c,self.a,{'levels':[{'days':1,'recipient':1},{'days':3,'recipient':6}]})
        automation.configure(c,self.a,{'kind':'inbox_escalation','days':0,'hour':9,'enabled':True,'repeat':'once'})
        self.assertEqual(automation.run_org(c,1,self.now),0)
        self.assertEqual(automation.run_org(c,1,self.now+dt.timedelta(days=1)),1)
        self.assertEqual(automation.run_org(c,1,self.now+dt.timedelta(days=3)),1)
        self.assertEqual(automation.run_org(c,1,self.now+dt.timedelta(days=3)),0)
        self.assertIsNone(self.notices(second)[0]['target']);self.assertEqual(inbox.snapshot(c,second)['review_inbox'],[])
    def test_invalid_levels(self):
        for ls in ([{'days':1,'recipient':4}],[{'days':1,'recipient':2}],[{'days':1,'recipient':1},{'days':1,'recipient':1}]):
            with self.assertRaises(core.Error):escalation.configure(self.c,self.a,{'levels':ls})
if __name__=='__main__':unittest.main()

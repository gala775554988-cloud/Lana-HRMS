import unittest
from test_approvals import ApprovalsTest
import core,custom_routes,approvals,structure,loans

class CustomRoutesTest(unittest.TestCase):
    setUp=ApprovalsTest.setUp
    tearDown=ApprovalsTest.tearDown
    user=ApprovalsTest.user
    leave=ApprovalsTest.leave
    case=ApprovalsTest.case
    decision=ApprovalsTest.decision
    balance=ApprovalsTest.balance
    def config(self,steps,kind='leave',u=None):return custom_routes.configure(self.c,u or self.admin,{'kind':kind,'steps':steps})
    def test_three_stages_and_snapshot(self):
        self.config([{'type':'user','value':self.out['id']},{'type':'manager'},{'type':'role','value':'hr'}]);self.leave();i=self.case()
        self.config([{'type':'role','value':'hr'}]);self.assertEqual(approvals.snapshot(self.c,self.out)['approval_cases'][0]['total_stages'],3)
        with self.assertRaises(core.Error):self.decision(self.manager,i)
        self.decision(self.out,i);self.decision(self.manager,i);self.assertEqual(self.balance(),10);self.decision(self.hr,i);self.assertEqual(self.balance(),7)
        self.assertEqual([x[0] for x in self.c.execute('SELECT stage FROM approval_decisions ORDER BY stage')],[1,2,3])
    def test_one_step_no_manager(self):
        structure.assign(self.c,self.admin,{'employee':self.e,'position':self.p});self.config([{'type':'user','value':self.hr['id']}]);self.leave();self.decision(self.hr,self.case());self.assertEqual(self.balance(),7)
    def test_admin_only_and_final_role(self):
        for steps,u in [([{'type':'role','value':'hr'}],self.hr),([{'type':'role','value':'finance'}],self.admin),([{'type':'user','value':self.manager['id']}],self.admin),([],self.admin)]:
            with self.assertRaises(core.Error):self.config(steps,u=u)
    def test_no_duplicate_identity_and_rollback(self):
        self.config([{'type':'user','value':self.hr['id']},{'type':'user','value':self.hr['id']}]);
        with self.assertRaises(core.Error):self.leave()
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM requests').fetchone()[0],0)
    def test_reject_intermediate(self):
        self.config([{'type':'manager'},{'type':'user','value':self.out['id']},{'type':'role','value':'hr'}]);self.leave();i=self.case();self.decision(self.manager,i);self.decision(self.out,i,'rejected','سبب');self.assertEqual(self.balance(),10);self.assertEqual(self.c.execute('SELECT status FROM requests').fetchone()[0],'rejected')
    def test_custom_loan_final_finance(self):
        self.config([{'type':'user','value':self.hr['id']},{'type':'role','value':'finance'}],'loan');loans.request(self.c,self.emp,{'principal':30000,'months':3,'first_period':'2027-01','reason':'test'});i=self.case('loan');self.decision(self.hr,i);self.decision(self.fin,i);self.assertEqual(self.c.execute('SELECT status FROM loans').fetchone()[0],'approved')
    def test_reset_preserves_pending(self):
        self.config([{'type':'role','value':'hr'}]);self.leave();i=self.case();custom_routes.reset(self.c,self.admin,{'kind':'leave'});self.decision(self.hr,i);self.assertEqual(self.balance(),7)
    def test_foreign_account(self):
        org=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('Foreign',)).lastrowid;uid=self.c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(org,'foreign',self.admin['password'],'admin')).lastrowid
        with self.assertRaises(core.Error):self.config([{'type':'user','value':uid}])
    def test_self_reviewer_blocks_submission(self):
        self.config([{'type':'user','value':self.emp['id']},{'type':'role','value':'hr'}]);
        with self.assertRaises(core.Error):self.leave()
    def test_route_options_only_admin(self):
        self.config([{'type':'role','value':'hr'}]);self.assertEqual(approvals.snapshot(self.c,self.emp)['approval_users'],[]);self.assertEqual(approvals.snapshot(self.c,self.emp)['custom_approval_routes'],{})

del ApprovalsTest

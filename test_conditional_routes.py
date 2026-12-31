import unittest
from test_approvals import ApprovalsTest as Base
import core,custom_routes,approvals,structure,loans
class ConditionalRoutesTest(unittest.TestCase):
    setUp=Base.setUp;tearDown=Base.tearDown;user=Base.user;leave=Base.leave;case=Base.case;decision=Base.decision;balance=Base.balance
    def rule(self,conditions,priority=10,kind='leave',steps=None,**kwargs):
        return custom_routes.save_rule(self.c,self.admin,dict(kind=kind,name='Rule '+str(priority),priority=priority,conditions=conditions,steps=steps or [{'type':'role','value':'hr' if kind=='leave' else 'finance'}],**kwargs))
    def test_branch_and_duration(self):
        b=self.c.execute('SELECT id FROM branches').fetchone()[0];d=self.c.execute('SELECT id FROM departments').fetchone()[0]
        self.rule({'branch':b,'department':d,'minimum':3,'maximum':3});self.leave();r=approvals.snapshot(self.c,self.hr)['approval_cases'][0];self.assertEqual((r['total_stages'],r['rule_name']),(1,'Rule 10'));self.decision(self.hr,self.case());self.assertEqual(self.balance(),7)
    def test_nonmatch_default(self):
        self.rule({'minimum':4});self.leave();r=approvals.snapshot(self.c,self.manager)['approval_cases'][0];self.assertEqual(r['total_stages'],2);self.assertIsNone(r['rule_name'])
    def test_priority_and_immutable(self):
        a=self.rule({'minimum':1},20);b=self.rule({'maximum':5},5,steps=[{'type':'manager'},{'type':'role','value':'hr'}]);self.leave();custom_routes.delete_rule(self.c,self.admin,{'id':b});self.rule({'minimum':1},20,id=a);r=approvals.snapshot(self.c,self.manager)['approval_cases'][0];self.assertEqual(r['rule_name'],'Rule 5');self.decision(self.manager,self.case());self.decision(self.hr,self.case());self.assertEqual(self.balance(),7)
    def test_loan_amount_in_halalas(self):
        self.rule({'minimum':30000,'maximum':30000},kind='loan');loans.request(self.c,self.emp,{'principal':30000,'months':3,'first_period':'2027-01','reason':'test'});self.decision(self.fin,self.case('loan'));self.assertEqual(self.c.execute('SELECT status FROM loans').fetchone()[0],'approved')
    def test_reject_invalid_conditions(self):
        for cond in ({},{'minimum':4,'maximum':3},{'minimum':True},{'branch':999},{'unknown':1},{'maximum':366}):
            with self.assertRaises(core.Error):self.rule(cond)
    def test_permission(self):
        with self.assertRaises(core.Error):custom_routes.save_rule(self.c,self.hr,{'kind':'leave'})
        self.rule({'minimum':1});self.assertEqual(approvals.snapshot(self.c,self.emp)['conditional_approval_rules'],[])
    def test_infeasible_match_no_fallback(self):
        self.rule({'minimum':1},steps=[{'type':'user','value':self.emp['id']},{'type':'role','value':'hr'}]);
        with self.assertRaises(core.Error):self.leave()
        self.assertEqual(self.c.execute('SELECT count(*) FROM requests').fetchone()[0],0)
    def test_cross_org_branch(self):
        org=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('other',)).lastrowid;b=self.c.execute('INSERT INTO branches(org,code,name,city) VALUES (?,?,?,?)',(org,'F','F','R')).lastrowid
        with self.assertRaises(core.Error):self.rule({'branch':b})
del Base

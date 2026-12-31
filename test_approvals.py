import unittest,tempfile
from pathlib import Path
import core,structure,approvals,loans,workforce
class ApprovalsTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db';core.bootstrap(self.path,'admin','very-long-password');self.c=core.connect(self.path);self.admin=self.c.execute('SELECT * FROM users').fetchone()
        self.e,self.m,self.other=[core.add_employee(self.c,self.admin,{'number':str(i),'name':f'Employee {i}','department':'Ops','base':100000,'balance':10}) for i in range(3)]
        b=structure.branch(self.c,self.admin,{'code':'B','name':'B','city':'R'});d=structure.department(self.c,self.admin,{'branch':b,'name':'D'});self.p=structure.position(self.c,self.admin,{'department':d,'title':'P'});structure.assign(self.c,self.admin,{'employee':self.e,'position':self.p,'manager':self.m})
        self.emp=self.user('emp','employee',self.e);self.manager=self.user('manager','employee',self.m);self.hr=self.user('hr','hr');self.fin=self.user('fin','finance');self.out=self.user('out','employee',self.other)
        for k in ('leave','loan'):approvals.configure(self.c,self.admin,{'kind':k,'enabled':True})
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def user(self,n,r,e=None):
        i=core.add_user(self.c,self.admin,{'username':n,'role':r,'employee':e,'password':'very-long-password'});return self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone()
    def leave(self):return core.leave(self.c,self.emp,{'start':'2027-01-01','end':'2027-01-03'})
    def case(self,k='leave'):return self.c.execute('SELECT id FROM approval_cases WHERE kind=?',(k,)).fetchone()['id']
    def decision(self,u,i,status='approved',note=''):return approvals.decide(self.c,u,{'id':i,'status':status,'note':note})
    def balance(self):return self.c.execute('SELECT days FROM balances WHERE employee=?',(self.e,)).fetchone()[0]
    def test_two_stages_and_no_duplicate(self):
        target=self.leave();i=self.case();self.assertEqual(self.balance(),10)
        with self.assertRaises(core.Error):core.decide(self.c,self.hr,{'id':target,'status':'approved'})
        with self.assertRaises(core.Error):self.decision(self.hr,i)
        self.decision(self.manager,i);self.assertEqual(self.balance(),10)
        with self.assertRaises(core.Error):self.decision(self.manager,i)
        self.decision(self.hr,i);self.assertEqual(self.balance(),7)
        with self.assertRaises(core.Error):self.decision(self.hr,i)
        self.assertEqual(self.balance(),7)
    def test_reject_requires_reason(self):
        target=self.leave();i=self.case()
        with self.assertRaises(core.Error):self.decision(self.manager,i,'rejected')
        self.decision(self.manager,i,'rejected','تعارض');self.assertEqual(self.balance(),10);self.assertEqual(self.c.execute('SELECT status FROM requests WHERE id=?',(target,)).fetchone()[0],'rejected')
    def test_loan_and_finance(self):
        target=loans.request(self.c,self.emp,{'principal':30000,'months':3,'first_period':'2027-01','reason':'test'});i=self.case('loan');self.decision(self.manager,i)
        with self.assertRaises(core.Error):self.decision(self.hr,i)
        with self.assertRaises(core.Error):loans.decide(self.c,self.fin,{'id':target,'status':'approved'})
        self.decision(self.fin,i);self.assertEqual(self.c.execute('SELECT status FROM loans WHERE id=?',(target,)).fetchone()[0],'approved')
    def test_notifications_scope(self):
        self.leave();i=self.case();n=approvals.snapshot(self.c,self.manager)['approval_notices'][0];self.assertEqual(approvals.snapshot(self.c,self.out)['approval_cases'],[])
        with self.assertRaises(core.Error):approvals.mark_read(self.c,self.out,{'id':n['id']})
        approvals.mark_read(self.c,self.manager,{'id':n['id']});self.assertIsNotNone(approvals.snapshot(self.c,self.manager)['approval_notices'][0]['read_at']);self.decision(self.manager,i);self.assertEqual(len(approvals.snapshot(self.c,self.hr)['approval_notices']),1)
    def test_policy_change_does_not_bypass(self):
        target=self.leave();approvals.configure(self.c,self.admin,{'kind':'leave','enabled':False})
        with self.assertRaises(core.Error):core.decide(self.c,self.hr,{'id':target,'status':'approved'})
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM approval_cases').fetchone()[0],1)
    def test_missing_manager_rolls_back(self):
        structure.assign(self.c,self.admin,{'employee':self.e,'position':self.p})
        with self.assertRaises(core.Error):self.leave()
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM requests').fetchone()[0],0)
    def test_failed_final_rolls_back(self):
        self.leave();i=self.case();self.decision(self.manager,i);self.c.execute('UPDATE balances SET days=1 WHERE employee=?',(self.e,))
        with self.assertRaises(core.Error):self.decision(self.hr,i)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM approval_decisions').fetchone()[0],1);self.assertEqual(self.balance(),1)
    def test_self_and_cross_org(self):
        self.leave();i=self.case();o=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('Other',)).lastrowid;uid=self.c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(o,'foreign',self.admin['password'],'admin')).lastrowid;foreign=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
        for u in (self.emp,self.out,foreign):
            with self.assertRaises(core.Error):self.decision(u,i)
        self.assertEqual(approvals.snapshot(self.c,foreign)['approval_cases'],[])

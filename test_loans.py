import tempfile,unittest,sqlite3
from pathlib import Path
import core,loans
class LoanTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.p=Path(self.tmp.name)/'test.db';core.bootstrap(self.p,'admin','very-long-password');self.c=core.connect(self.p);self.admin=self.c.execute('SELECT * FROM users').fetchone();self.e=core.add_employee(self.c,self.admin,{'number':'1','name':'Test','department':'HR','base':500000,'allowance':100000});self.f=self.user('finance','finance');self.emp=self.user('emp','employee',self.e);self.hr=self.user('hr','hr')
    def user(self,name,role,employee=None):
        uid=core.add_user(self.c,self.admin,{'username':name,'role':role,'employee':employee,'password':'very-long-password'});return self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def create(self,principal=100001,months=3,first='2027-12'):
        return loans.request(self.c,self.emp,{'employee':999,'principal':principal,'months':months,'first_period':first,'reason':'test'})
    def activate(self,principal=100001,months=3,first='2027-12'):
        i=self.create(principal,months,first);loans.decide(self.c,self.f,{'id':i,'status':'approved'});loans.disburse(self.c,self.f,{'id':i,'reference':'BANK-'+str(i)});return i
    def test_schedule_exact(self):
        self.assertEqual(loans.schedule(100001,3,'2027-12'),[('2027-12',33334),('2028-01',33334),('2028-02',33333)])
        for x in [(0,1,'2027-12'),(1,2,'2027-12'),(100,61,'2027-12'),(100,3,'9999-12')]:
            with self.assertRaises(core.Error):loans.schedule(*x)
    def test_workflow_and_permissions(self):
        i=self.create();self.assertEqual(self.c.execute('SELECT employee FROM loans').fetchone()[0],self.e)
        for u in (self.emp,self.hr):
            with self.assertRaises(core.Error):loans.decide(self.c,u,{'id':i,'status':'approved'})
        with self.assertRaises(core.Error):loans.disburse(self.c,self.f,{'id':i,'reference':'BANK'})
        loans.decide(self.c,self.f,{'id':i,'status':'approved'});loans.disburse(self.c,self.f,{'id':i,'reference':'BANK'})
        with self.assertRaises(core.Error):loans.disburse(self.c,self.f,{'id':i,'reference':'BANK'})
        self.assertEqual(len(loans.snapshot(self.c,self.emp)['loan_installments']),3);self.assertEqual(loans.snapshot(self.c,self.hr)['loans'],[])
    def test_own_approval(self):
        i=loans.request(self.c,self.admin,{'employee':self.e,'principal':100,'months':1,'first_period':'2028-01','reason':'x'})
        with self.assertRaises(core.Error):loans.decide(self.c,self.admin,{'id':i,'status':'approved'})
    def test_payroll_proposals_only(self):
        self.activate();run=core.draft(self.c,self.admin,{'period':'2027-12'});line=self.c.execute('SELECT * FROM payroll_lines WHERE run=?',(run,)).fetchone();self.assertEqual((line['deduction'],line['net']),(33334,566666));core.review(self.c,self.f,{'id':run});a=loans.snapshot(self.c,self.emp)['financial_accounts'][0];self.assertEqual((a['outstanding'],a['confirmed_repaid'],a['proposed']),(100001,0,33334));run2=core.draft(self.c,self.admin,{'period':'2028-01'});self.assertEqual(self.c.execute('SELECT count(*) FROM loan_payroll_proposals').fetchone()[0],2)
        with self.assertRaises(core.Error):core.draft(self.c,self.admin,{'period':'2027-12'})
    def test_negative_net_rolls_back(self):
        self.activate(700000,1)
        with self.assertRaises(core.Error):core.draft(self.c,self.admin,{'period':'2027-12'})
        self.assertEqual(self.c.execute('SELECT count(*) FROM payroll').fetchone()[0],0);self.assertEqual(self.c.execute('SELECT count(*) FROM loan_payroll_proposals').fetchone()[0],0)
    def test_existing_run_blocks_disbursement(self):
        core.draft(self.c,self.admin,{'period':'2027-12'});i=self.create();loans.decide(self.c,self.f,{'id':i,'status':'approved'})
        with self.assertRaises(core.Error):loans.disburse(self.c,self.f,{'id':i,'reference':'BANK'})
        self.assertEqual(self.c.execute('SELECT status FROM loans').fetchone()[0],'approved')
    def test_employee_and_tenant_scope(self):
        self.activate();other=core.add_employee(self.c,self.admin,{'number':'2','name':'Other','department':'HR','base':100});o=self.user('other','employee',other);self.assertEqual(loans.snapshot(self.c,o)['loans'],[])
        org=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('Other tenant',)).lastrowid;uid=self.c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(org,'otheradmin',self.admin['password'],'admin')).lastrowid;u=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone();self.assertEqual(loans.snapshot(self.c,u)['loans'],[])
        with self.assertRaises(core.Error):loans.decide(self.c,u,{'id':1,'status':'approved'})

import tempfile,unittest
from pathlib import Path
import core,organizations
class OrganizationsTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.db=Path(self.tmp.name)/'test.db';core.bootstrap(self.db,'first','first-admin-password');organizations.provision(self.db,'Second','second','second-admin-password');self.c=core.connect(self.db);self.a=self.c.execute("SELECT * FROM users WHERE username='first'").fetchone();self.b=self.c.execute("SELECT * FROM users WHERE username='second'").fetchone()
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def settings(self):return dict(legal_name='First LLC',registration='1234',city='Riyadh',display_name='First workspace',opening_balance=15,revision=0)
    def employee(self,u,**kw):return core.add_employee(self.c,u,dict(number='001',name='Employee',department='HR',base=1000,**kw))
    def test_provision(self):
        self.assertNotEqual(self.a['org'],self.b['org']);self.assertEqual(self.b['role'],'admin');self.assertTrue(core.verify('second-admin-password',self.b['password']));self.assertEqual(core.employees(self.c,self.b),[])
    def test_duplicate_atomic(self):
        with self.assertRaises(core.Error):organizations.provision(self.db,'Other','first','another-password')
        self.assertEqual(self.c.execute('SELECT count(*) FROM organizations').fetchone()[0],2)
    def test_identity_scope(self):
        organizations.save(self.c,self.a,self.settings());self.assertEqual(organizations.identity(self.c,self.a)['workspace_name'],'First workspace');self.assertEqual(organizations.identity(self.c,self.b)['workspace_name'],'Second');self.assertEqual(organizations.settings(self.c,self.b)['registration'],'')
    def test_revision(self):
        organizations.save(self.c,self.a,self.settings());self.assertRaises(core.Error,organizations.save,self.c,self.a,self.settings());self.assertEqual(organizations.settings(self.c,self.a)['revision'],1)
    def test_default_balance(self):
        prior=self.employee(self.b,balance=2);organizations.save(self.c,self.a,self.settings());eid=self.employee(self.a);self.assertEqual(self.c.execute('SELECT days FROM balances WHERE employee=?',(eid,)).fetchone()[0],15);self.assertEqual(self.c.execute('SELECT days FROM balances WHERE employee=?',(prior,)).fetchone()[0],2)
    def test_explicit_and_existing_balance(self):
        eid=self.employee(self.a,balance=4);organizations.save(self.c,self.a,self.settings());self.assertEqual(self.c.execute('SELECT days FROM balances WHERE employee=?',(eid,)).fetchone()[0],4);other=core.add_employee(self.c,self.a,dict(number='002',name='Other',department='HR',base=0,balance=0));self.assertEqual(self.c.execute('SELECT days FROM balances WHERE employee=?',(other,)).fetchone()[0],0)
    def test_nonadmin(self):
        uid=core.add_user(self.c,self.a,dict(username='hr',password='long-hr-password',role='hr'));hr=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone();self.assertRaises(core.Error,organizations.save,self.c,hr,self.settings());self.assertNotIn('organization_settings',organizations.identity(self.c,hr))
    def test_invalid(self):
        for data in ({'opening_balance':366},{'opening_balance':True},{'registration':'<script>'},{'revision':True}):self.assertRaises(core.Error,organizations.save,self.c,self.a,{**self.settings(),**data})
    def test_org_parameter_ignored(self):
        organizations.save(self.c,self.a,{**self.settings(),'org':self.b['org']});self.assertEqual(organizations.settings(self.c,self.b)['revision'],0);self.assertEqual(organizations.settings(self.c,self.a)['revision'],1)

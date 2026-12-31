import tempfile,unittest
from pathlib import Path
import core,assets
class AssetTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();p=Path(self.tmp.name)/'db';core.bootstrap(p,'admin','long-password-123');self.c=core.connect(p);self.u=self.c.execute('SELECT * FROM users').fetchone();self.e=core.add_employee(self.c,self.u,{'number':'100','name':'Test','department':'HR','base':100});self.a=assets.register(self.c,self.u,{'code':'A1','name':'Laptop','category':'IT'})
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def test_issue_return(self):
        d={'asset':self.a,'employee':self.e,'note':'Good'};i=assets.issue(self.c,self.u,d);self.assertEqual(assets.snapshot(self.c,self.u)['assets'][0]['assigned'],1)
        with self.assertRaises(core.Error):assets.issue(self.c,self.u,d)
        assets.receive(self.c,self.u,{'id':i,'note':'Returned in good condition'});self.assertEqual(assets.snapshot(self.c,self.u)['assets'][0]['assigned'],0)
        with self.assertRaises(core.Error):assets.receive(self.c,self.u,{'id':i,'note':'Again'})
    def test_scope_and_permissions(self):
        i=core.add_user(self.c,self.u,{'username':'employee','password':'long-password-123','role':'employee','employee':self.e});u=self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone()
        with self.assertRaises(core.Error):assets.register(self.c,u,{'code':'B','name':'B','category':'B'})
        assets.issue(self.c,self.u,{'asset':self.a,'employee':self.e,'note':'Good'});self.assertEqual(len(assets.snapshot(self.c,u)['asset_loans']),1);self.assertEqual(assets.snapshot(self.c,u)['assets'],[])
        org=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('Other',)).lastrowid;other={'org':org,'id':self.u['id'],'role':'admin'};self.assertEqual(assets.snapshot(self.c,other)['asset_loans'],[])
        with self.assertRaises(core.Error):assets.issue(self.c,other,{'asset':self.a,'employee':self.e,'note':'x'})

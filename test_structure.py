import unittest,tempfile,sqlite3
from pathlib import Path
import core,structure,workforce
class StructureTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db';core.bootstrap(self.path,'admin','very-long-password');self.c=core.connect(self.path);self.u=self.c.execute('SELECT * FROM users').fetchone()
        self.e=[core.add_employee(self.c,self.u,{'number':str(i),'name':f'Employee {i}','department':'Old','base':100}) for i in range(3)]
        self.b=structure.branch(self.c,self.u,{'code':'r1','name':'الرياض','city':'الرياض'});self.d=structure.department(self.c,self.u,{'branch':self.b,'name':'الموارد البشرية'});self.p=structure.position(self.c,self.u,{'department':self.d,'title':'أخصائي'})
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def assign(self,e,m=None):return structure.assign(self.c,self.u,{'employee':e,'position':self.p,'manager':m})
    def test_assign_and_history(self):
        self.assign(self.e[0],self.e[1]);self.assign(self.e[0]);s=structure.snapshot(self.c,self.u);self.assertEqual(s['org_assignments'][0]['department'],'الموارد البشرية');self.assertEqual(len(s['org_assignment_history']),2);self.assertEqual(core.employees(self.c,self.u)[0]['department'],'الموارد البشرية')
    def test_cycle(self):
        self.assign(self.e[0],self.e[1]);self.assign(self.e[1],self.e[2]);
        with self.assertRaises(core.Error):self.assign(self.e[2],self.e[0])
        with self.assertRaises(core.Error):self.assign(self.e[0],self.e[0])
    def test_duplicate(self):
        with self.assertRaises(sqlite3.IntegrityError):structure.branch(self.c,self.u,{'code':'R1','name':'x','city':'x'})
    def test_cross_org(self):
        o=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('Other',)).lastrowid;i=self.c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(o,'other',self.u['password'],'admin')).lastrowid;u=self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone()
        with self.assertRaises(core.Error):structure.department(self.c,u,{'branch':self.b,'name':'x'})
        self.assertEqual(structure.snapshot(self.c,u)['branches'],[])
    def test_permissions(self):
        self.assign(self.e[0],self.e[1]);self.assign(self.e[1]);i=core.add_user(self.c,self.u,{'username':'emp','password':'very-long-password','role':'employee','employee':self.e[0]});u=self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone();s=structure.snapshot(self.c,u);self.assertEqual(len(s['org_assignments']),1);self.assertEqual(s['branches'],[]);self.assertEqual(s['org_assignment_history'],[])
        with self.assertRaises(core.Error):structure.branch(self.c,u,{'code':'x','name':'x','city':'x'})
    def test_inactive_manager(self):
        workforce.archive(self.c,self.u,{'id':self.e[1],'active':False,'reason':'استقالة'})
        with self.assertRaises(core.Error):self.assign(self.e[0],self.e[1])
    def test_migration(self):
        self.c.commit();core.initialize(self.path);self.assertEqual(len(structure.snapshot(self.c,self.u)['branches']),1)

import tempfile,unittest,sqlite3
from pathlib import Path
import core,workforce
class WorkforceTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'test.db';core.bootstrap(self.path,'admin','very-long-password');self.c=core.connect(self.path);self.u=self.c.execute('SELECT * FROM users').fetchone();self.e=core.add_employee(self.c,self.u,{'number':'1','name':'Test','department':'HR','base':100,'balance':10})
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def test_archive_restore(self):
        workforce.archive(self.c,self.u,{'id':self.e,'active':False,'reason':'استقالة'});self.assertEqual(core.employees(self.c,self.u)[0]['active'],0)
        with self.assertRaises(core.Error):workforce.archive(self.c,self.u,{'id':self.e,'active':False,'reason':'مرة أخرى'})
        workforce.archive(self.c,self.u,{'id':self.e,'active':True,'reason':'عودة'});self.assertEqual(len(workforce.snapshot(self.c,self.u)['employee_history']),2)
    def test_contract_overlap(self):
        d={'employee':self.e,'kind':'fixed','start':'2026-01-01','end':'2026-12-31','reference':'A'};workforce.contract(self.c,self.u,d)
        with self.assertRaises(core.Error):workforce.contract(self.c,self.u,{**d,'reference':'B'})
    def test_attendance_validation(self):
        d={'employee':self.e,'day':'2020-01-01','arrival':'09:00','departure':'17:00'};workforce.attendance(self.c,self.u,d)
        with self.assertRaises(sqlite3.IntegrityError):workforce.attendance(self.c,self.u,d)
        with self.assertRaises(core.Error):workforce.attendance(self.c,self.u,{**d,'day':'2020-01-02','departure':'08:00'})
    def test_permissions(self):
        i=core.add_user(self.c,self.u,{'username':'emp','password':'very-long-password','role':'employee','employee':self.e});u=self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone()
        with self.assertRaises(core.Error):workforce.archive(self.c,u,{'id':self.e,'active':False,'reason':'x'})
        with self.assertRaises(core.Error):workforce.attendance(self.c,u,{'employee':self.e})
    def test_cross_org(self):
        org=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('Other',)).lastrowid;uid=self.c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(org,'other',self.u['password'],'admin')).lastrowid;u=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
        with self.assertRaises(core.Error):workforce.archive(self.c,u,{'id':self.e,'active':False,'reason':'x'})
        self.assertEqual(workforce.snapshot(self.c,u)['attendance'],[])

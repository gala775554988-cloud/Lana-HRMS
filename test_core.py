import tempfile,unittest,sqlite3
from pathlib import Path
import core
class CoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'test.db';core.bootstrap(self.path,'admin','very-long-password');self.c=core.connect(self.path);self.u=self.c.execute('SELECT * FROM users').fetchone();self.e=core.add_employee(self.c,self.u,{'number':'1','name':'Test','department':'HR','base':500000,'allowance':100000,'balance':10});self.c.commit()
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def test_password(self):self.assertTrue(core.verify('very-long-password',self.u['password']));self.assertFalse(core.verify('wrong',self.u['password']))
    def test_leave(self):
        r=core.leave(self.c,self.u,{'employee':self.e,'start':'2026-11-01','end':'2026-11-03'});core.decide(self.c,self.u,{'id':r,'status':'approved'});self.assertEqual(self.c.execute('SELECT days FROM balances').fetchone()[0],7)
        with self.assertRaises(core.Error):core.decide(self.c,self.u,{'id':r,'status':'approved'})
        with self.assertRaises(core.Error):core.leave(self.c,self.u,{'employee':self.e,'start':'2026-11-02','end':'2026-11-04'})
    def test_insufficient(self):
        r=core.leave(self.c,self.u,{'employee':self.e,'start':'2026-11-01','end':'2026-11-15'})
        with self.assertRaises(core.Error):core.decide(self.c,self.u,{'id':r,'status':'approved'})
        self.assertEqual(self.c.execute('SELECT days FROM balances').fetchone()[0],10)
    def test_payroll(self):
        r=core.draft(self.c,self.u,{'period':'2026-11'});self.assertEqual(self.c.execute('SELECT net FROM payroll_lines').fetchone()[0],600000)
        with self.assertRaises(core.Error):core.review(self.c,self.u,{'id':r})
        f=core.add_user(self.c,self.u,{'username':'finance','password':'very-long-password','role':'finance'});fu=self.c.execute('SELECT * FROM users WHERE id=?',(f,)).fetchone();core.review(self.c,fu,{'id':r});self.assertEqual(self.c.execute('SELECT status FROM payroll').fetchone()[0],'reviewed')
        with self.assertRaises(core.Error) as dup:core.draft(self.c,self.u,{'period':'2026-11'})
        self.assertEqual(dup.exception.field,'period')
    def test_employee_scope(self):
        i=core.add_user(self.c,self.u,{'username':'emp','password':'very-long-password','role':'employee','employee':self.e});u=self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone();self.assertNotIn('base',core.employees(self.c,u)[0]);self.assertEqual(core.snapshot(self.c,u)['payroll'],[])
        with self.assertRaises(core.Error):core.draft(self.c,u,{'period':'2026-11'})
    def test_tenant_scope(self):
        org=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('Other',)).lastrowid;uid=self.c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(org,'other',self.u['password'],'admin')).lastrowid;other=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone();self.assertEqual(core.employees(self.c,other),[])
        with self.assertRaises(core.Error):core.leave(self.c,other,{'employee':self.e,'start':'2026-11-01','end':'2026-11-03'})
if __name__=='__main__':unittest.main()

import unittest, tempfile
from pathlib import Path
import core, workforce, scheduling
class SchedulingTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'test.db';core.bootstrap(self.path,'admin','very-long-password');self.c=core.connect(self.path);self.u=self.c.execute('SELECT * FROM users').fetchone();self.e=core.add_employee(self.c,self.u,{'number':'1','name':'Test','department':'HR','base':500000,'balance':10});self.s=scheduling.create_shift(self.c,self.u,{'name':'Day','start':'09:00','end':'17:00','grace':10})
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def assign(self,day='2025-01-01'):return scheduling.assign(self.c,self.u,{'employee':self.e,'shift':self.s,'day':day})
    def test_calculation(self):
        self.assign();workforce.attendance(self.c,self.u,{'employee':self.e,'day':'2025-01-01','arrival':'09:17','departure':'16:45'});r=scheduling.snapshot(self.c,self.u)['shift_days'][0];self.assertEqual((r['late'],r['early'],r['status']),(17,15,'exception'))
    def test_missing_and_leave(self):
        self.assign();self.assertEqual(scheduling.snapshot(self.c,self.u)['shift_days'][0]['status'],'missing_review');i=core.leave(self.c,self.u,{'employee':self.e,'start':'2025-01-01','end':'2025-01-01'});core.decide(self.c,self.u,{'id':i,'status':'approved'});self.assertEqual(scheduling.snapshot(self.c,self.u)['shift_days'][0]['status'],'leave')
    def test_grace_and_duplicate(self):
        self.assign();workforce.attendance(self.c,self.u,{'employee':self.e,'day':'2025-01-01','arrival':'09:05','departure':'17:00'});self.assertEqual(scheduling.snapshot(self.c,self.u)['shift_days'][0]['late'],0)
        with self.assertRaises(core.Error):self.assign()
    def test_scope_and_invalid(self):
        self.assign();e2=core.add_employee(self.c,self.u,{'number':'2','name':'Other','department':'HR','base':0});uid=core.add_user(self.c,self.u,{'username':'employee','password':'very-long-password','role':'employee','employee':e2});u=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone();self.assertEqual(scheduling.snapshot(self.c,u)['shift_days'],[])
        with self.assertRaises(core.Error):scheduling.assign(self.c,u,{'employee':self.e,'shift':self.s,'day':'2025-01-02'})
        with self.assertRaises(core.Error):scheduling.create_shift(self.c,self.u,{'name':'Night','start':'22:00','end':'06:00'})

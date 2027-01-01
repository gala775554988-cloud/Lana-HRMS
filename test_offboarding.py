import unittest,tempfile,datetime as dt
from pathlib import Path
import core,offboarding as o,assets,documents
class ExitTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db';core.bootstrap(self.path,'admin','very-long-password');self.c=core.connect(self.path);self.a=self.c.execute('SELECT * FROM users').fetchone()
        def user(n,role):
            e=core.add_employee(self.c,self.a,dict(number=n,name=n,department='D',base=100));i=core.add_user(self.c,self.a,dict(username=n,password='very-long-password',role=role,employee=e));return self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone()
        self.e=user('employee','employee');self.other=user('other','employee');self.hr=user('hr','hr');self.fin=user('fin','finance');self.last=documents.today().isoformat();self.d=dict(kind='resignation',last_day=self.last,reason='test')
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def accepted(self):
        i=o.create(self.c,self.e,self.d);o.decide(self.c,self.hr,dict(id=i,status='accepted',note='review'));return i
    def prepare(self,i,**kw):
        d=dict(id=i,service_start='2020-01-01',wage=100000,mode='resignation',eos=100000,unpaid=100,leave_pay=50,other_pay=0,deductions=10,note='verified externally');return o.prepare(self.c,self.fin,{**d,**kw})
    def test_estimates(self):
        start=dt.date(2020,1,1)
        for y,mode,result in [(1,'resignation',0),(2,'resignation',40000),(5,'resignation',100000),(6,'resignation',280000),(10,'resignation',900000),(5,'standard',300000)]:self.assertEqual(o.estimate(start,dt.date(2020+y,1,1),120000,mode),result)
    def test_fraction_and_leap(self):
        self.assertEqual(o.estimate(dt.date(2020,2,29),dt.date(2021,2,28),120000,'standard'),60000)
        self.assertEqual(o.estimate(dt.date(2023,1,1),dt.date(2023,7,2),73000,'standard'),18200)
    def test_duplicate_and_self(self):
        i=o.create(self.c,self.e,self.d)
        with self.assertRaises(core.Error):o.create(self.c,self.e,self.d)
        with self.assertRaises(core.Error):o.decide(self.c,self.e,dict(id=i,status='accepted',note='x'))
    def test_scope(self):
        i=self.accepted();self.assertEqual(o.snapshot(self.c,self.other)['exit_cases'],[])
        org=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('other',)).lastrowid;uid=self.c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(org,'outside',self.a['password'],'admin')).lastrowid;u=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
        with self.assertRaises(core.Error):o.get(self.c,u,i)
    def test_asset_clearance(self):
        i=self.accepted();a=assets.register(self.c,self.a,dict(code='A',name='Laptop',category='IT'));l=assets.issue(self.c,self.a,dict(asset=a,employee=self.e['employee'],note='ok'))
        with self.assertRaises(core.Error):o.clearance(self.c,self.hr,dict(id=i,area='assets',note='x'))
        assets.receive(self.c,self.hr,dict(id=l,note='returned'));o.clearance(self.c,self.hr,dict(id=i,area='assets',note='returned'))
    def test_review_and_no_posting(self):
        i=self.accepted();self.prepare(i);self.assertEqual(o.snapshot(self.c,self.fin)['exit_settlements'][0]['net'],100140);self.assertEqual(o.snapshot(self.c,self.hr)['exit_settlements'],[])
        with self.assertRaises(core.Error):o.review(self.c,self.fin,dict(id=i))
        o.review(self.c,self.a,dict(id=i))
        with self.assertRaises(core.Error):self.prepare(i)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM payroll').fetchone()[0],0)
    def test_negative_and_wrong_mode(self):
        i=self.accepted()
        for kw in (dict(deductions=999999),dict(mode='standard')):
            with self.assertRaises(core.Error):self.prepare(i,**kw)
    def test_close_gates(self):
        i=self.accepted();self.prepare(i);o.review(self.c,self.a,dict(id=i))
        with self.assertRaises(core.Error):o.close(self.c,self.hr,dict(id=i))
        for area in o.AREAS:o.clearance(self.c,self.fin if area=='finance' else self.hr,dict(id=i,area=area,note='checked'))
        o.close(self.c,self.hr,dict(id=i));self.assertEqual(o.get(self.c,self.hr,i)['status'],'closed');self.assertEqual(self.c.execute('SELECT active FROM employees WHERE id=?',(self.e['employee'],)).fetchone()[0],1)

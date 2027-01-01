import unittest,tempfile
from pathlib import Path
import core,structure,performance as p
class PerformanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db';core.bootstrap(self.path,'admin','very-long-password');self.c=core.connect(self.path);self.u=self.c.execute('SELECT * FROM users').fetchone()
        def user(n,role='employee'):
            e=core.add_employee(self.c,self.u,dict(number=n,name=n,department='D',base=100));i=core.add_user(self.c,self.u,dict(username=n,password='very-long-password',role=role,employee=e));return self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone()
        self.e=user('employee');self.m=user('manager');self.other=user('other');b=structure.branch(self.c,self.u,dict(code='B',name='B',city='R'));d=structure.department(self.c,self.u,dict(branch=b,name='D'));pos=structure.position(self.c,self.u,dict(department=d,title='Specialist'));structure.assign(self.c,self.u,dict(employee=self.e['employee'],position=pos,manager=self.m['employee']));self.cy=p.cycle(self.c,self.u,dict(title='Annual',start='2026-01-01',end='2026-12-31'));self.r=p.assign(self.c,self.u,dict(cycle=self.cy,employee=self.e['employee']));self.g=p.goal(self.c,self.u,dict(review=self.r,title='KPI',target=50,unit='units',weight=60))
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def open(self):
        self.g2=p.goal(self.c,self.u,dict(review=self.r,title='Quality',target=100,unit='%',weight=40));p.transition(self.c,self.u,dict(id=self.cy,status='open'))
    def selfreview(self):p.assess(self.c,self.e,dict(id=self.r,phase='self',values={str(self.g):45,str(self.g2):90},note='Done'))
    def managerreview(self):p.assess(self.c,self.m,dict(id=self.r,phase='manager',values={str(self.g):80,str(self.g2):90},note='Reviewed'))
    def test_weighted(self):
        self.open();self.selfreview();self.managerreview();p.finalize(self.c,self.u,dict(id=self.r));p.transition(self.c,self.u,dict(id=self.cy,status='closed'));r=p.snapshot(self.c,self.e)['performance_reviews'][0];self.assertEqual((r['status'],r['score']),('finalized',8400))
    def test_weights(self):
        with self.assertRaises(core.Error):p.transition(self.c,self.u,dict(id=self.cy,status='open'))
        with self.assertRaises(core.Error):p.goal(self.c,self.u,dict(review=self.r,title='too much',target=1,unit='x',weight=41))
    def test_no_skip(self):
        self.open()
        with self.assertRaises(core.Error):self.managerreview()
        with self.assertRaises(core.Error):p.finalize(self.c,self.u,dict(id=self.r))
        with self.assertRaises(core.Error):p.transition(self.c,self.u,dict(id=self.cy,status='closed'))
    def test_invalid_values(self):
        self.open()
        with self.assertRaises(core.Error):p.assess(self.c,self.e,dict(id=self.r,phase='self',values={str(self.g):2},note='x'))
        self.selfreview()
        with self.assertRaises(core.Error):p.assess(self.c,self.m,dict(id=self.r,phase='manager',values={str(self.g):101,str(self.g2):90},note='x'))
        self.assertEqual(p.snapshot(self.c,self.e)['performance_reviews'][0]['status'],'self_review')
    def test_permissions(self):
        self.open();self.assertEqual(p.snapshot(self.c,self.other)['performance_reviews'],[]);self.assertEqual(len(p.snapshot(self.c,self.m)['performance_reviews']),1)
        with self.assertRaises(core.Error):p.assess(self.c,self.other,dict(id=self.r,phase='self',values={},note='x'))
        with self.assertRaises(core.Error):p.goal(self.c,self.e,dict(review=self.r,title='x',target=1,unit='x',weight=1))
    def test_frozen(self):
        self.open()
        with self.assertRaises(core.Error):p.goal(self.c,self.u,dict(review=self.r,title='x',target=1,unit='x',weight=1))
        self.selfreview()
        with self.assertRaises(core.Error):self.selfreview()
    def test_cross_org(self):
        o=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('Other',)).lastrowid;uid=self.c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(o,'outside',self.u['password'],'admin')).lastrowid;u=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone();self.assertEqual(p.snapshot(self.c,u)['performance_cycles'],[])
        with self.assertRaises(core.Error):p.transition(self.c,u,dict(id=self.cy,status='open'))

import unittest,tempfile
from pathlib import Path
import core,training as t
class TrainingTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db';core.bootstrap(self.path,'admin','very-long-password');self.c=core.connect(self.path);self.a=self.c.execute('SELECT * FROM users').fetchone()
        def user(n,role='employee'):
            e=core.add_employee(self.c,self.a,dict(number=n,name=n,department='D',base=100));i=core.add_user(self.c,self.a,dict(username=n,password='very-long-password',role=role,employee=e));return self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone()
        self.e=user('employee');self.b=user('other');self.h=user('hr','hr');self.f=user('finance','finance');self.course=t.create(self.c,self.a,dict(title='Training',provider='Institute',start=t.today(),end=t.today(),hours=2,capacity=1))
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def request(self):return t.enroll(self.c,self.e,dict(course=self.course))
    def approve(self):i=self.request();t.decide(self.c,self.h,dict(id=i,status='approved'));return i
    def test_lifecycle(self):
        i=self.approve();t.submit(self.c,self.e,dict(id=i,evidence='Completion record'));t.complete(self.c,self.h,dict(id=i,status='completed',certificate='C-1'));t.close(self.c,self.a,dict(id=self.course,status='closed'));self.assertEqual(t.snapshot(self.c,self.e)['training_enrollments'][0]['certificate'],'C-1')
    def test_capacity(self):
        self.approve();j=t.enroll(self.c,self.b,dict(course=self.course));self.assertRaises(core.Error,t.decide,self.c,self.h,dict(id=j,status='approved'))
    def test_no_duplicate_or_impersonation(self):
        self.request();self.assertRaises(core.Error,self.request);self.assertRaises(core.Error,t.enroll,self.c,self.e,dict(course=self.course,employee=self.b['employee']))
    def test_no_skip(self):
        i=self.request();self.assertRaises(core.Error,t.complete,self.c,self.h,dict(id=i,status='completed',certificate='C-1'));self.assertRaises(core.Error,t.close,self.c,self.a,dict(id=self.course,status='closed'))
    def test_independent_registration(self):
        i=t.enroll(self.c,self.a,dict(course=self.course,employee=self.e['employee']));self.assertRaises(core.Error,t.decide,self.c,self.a,dict(id=i,status='approved'));t.decide(self.c,self.h,dict(id=i,status='approved'))
    def test_privacy(self):
        i=self.approve();self.assertEqual(t.snapshot(self.c,self.b)['training_enrollments'],[]);self.assertEqual(t.snapshot(self.c,self.f)['training_courses'],[]);self.assertRaises(core.Error,t.submit,self.c,self.b,dict(id=i,evidence='x'))
    def test_cross_org(self):
        o=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('Other',)).lastrowid;uid=self.c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(o,'outside',self.a['password'],'admin')).lastrowid;u=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone();self.assertEqual(t.snapshot(self.c,u)['training_courses'],[]);self.assertRaises(core.Error,t.close,self.c,u,dict(id=self.course,status='closed'))
    def test_plan(self):
        i=t.plan(self.c,self.h,dict(employee=self.e['employee'],title='Skills',goal='Goal',due=t.today()));self.assertRaises(core.Error,t.plan_submit,self.c,self.b,dict(id=i,evidence='x'));t.plan_submit(self.c,self.e,dict(id=i,evidence='Done'));t.plan_review(self.c,self.a,dict(id=i,status='completed'));self.assertEqual(t.snapshot(self.c,self.e)['development_plans'][0]['status'],'completed')

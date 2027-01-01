import unittest,tempfile,datetime as dt
from pathlib import Path
import core,tasks as t,structure
class TaskTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();p=Path(self.tmp.name)/'db';core.bootstrap(p,'admin','very-long-password');self.c=core.connect(p);self.a=self.c.execute('SELECT * FROM users').fetchone()
        def user(n,role='employee'):
            e=core.add_employee(self.c,self.a,dict(number=n,name=n,department='D',base=100));i=core.add_user(self.c,self.a,dict(username=n,password='very-long-password',role=role,employee=e));return self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone()
        self.e=user('worker');self.s=user('substitute','hr');self.x=user('other');self.m=user('manager');self.d=dict(assignee=self.e['employee'],title='task',due=t.today(),priority='high');self.g=dict(principal=self.e['employee'],substitute=self.s['employee'],start=t.today(),end=t.today(),reason='absence')
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def move(self,u,i,status):return t.transition(self.c,u,dict(id=i,status=status,note='done'))
    def test_lifecycle(self):
        i=t.create(self.c,self.a,self.d);self.move(self.e,i,'progress');self.move(self.e,i,'submitted');self.move(self.a,i,'progress');self.move(self.e,i,'submitted');self.move(self.a,i,'closed');self.assertEqual(t.get(self.c,self.a,i)['status'],'closed');self.assertEqual(len(t.snapshot(self.c,self.a)['work_tasks'][0]['history']),6)
    def test_scope(self):
        i=t.create(self.c,self.a,self.d);self.assertEqual(t.snapshot(self.c,self.x)['work_tasks'],[])
        with self.assertRaises(core.Error):self.move(self.x,i,'submitted')
        with self.assertRaises(core.Error):t.create(self.c,self.x,self.d)
    def test_manager(self):
        b=structure.branch(self.c,self.a,dict(code='B',name='B',city='R'));d=structure.department(self.c,self.a,dict(branch=b,name='D'));p=structure.position(self.c,self.a,dict(department=d,title='P'));structure.assign(self.c,self.a,dict(employee=self.e['employee'],position=p,manager=self.m['employee']));i=t.create(self.c,self.m,self.d);self.move(self.e,i,'submitted');self.move(self.m,i,'closed')
    def test_delegation(self):
        i=t.create(self.c,self.a,self.d);g=t.grant(self.c,self.a,self.g);self.move(self.s,i,'submitted');self.assertEqual(t.snapshot(self.c,self.a)['work_tasks'][0]['history'][-1]['delegation'],g)
        with self.assertRaises(core.Error):self.move(self.s,i,'closed')
        t.revoke(self.c,self.a,dict(id=g,reason='return'))
        with self.assertRaises(core.Error):self.move(self.s,i,'closed')
        self.move(self.a,i,'closed')
    def test_overlap_chain(self):
        t.grant(self.c,self.a,self.g)
        for g in [self.g,{**self.g,'principal':self.s['employee'],'substitute':self.x['employee']},{**self.g,'principal':self.x['employee'],'substitute':self.e['employee']}]:
            with self.assertRaises(core.Error):t.grant(self.c,self.a,g)
    def test_future_and_revocation(self):
        i=t.create(self.c,self.a,self.d);tomorrow=(dt.date.fromisoformat(t.today())+dt.timedelta(days=1)).isoformat();g=t.grant(self.c,self.a,{**self.g,'start':tomorrow,'end':tomorrow});self.assertFalse(t.worker(self.c,self.s,t.get(self.c,self.a,i)));t.revoke(self.c,self.a,dict(id=g,reason='cancel'));g=t.grant(self.c,self.a,self.g);t.revoke(self.c,self.a,dict(id=g,reason='cancel'));self.assertFalse(t.worker(self.c,self.s,t.get(self.c,self.a,i)))
    def test_delegation_not_finance(self):
        t.grant(self.c,self.a,{**self.g,'substitute':self.x['employee']});
        with self.assertRaises(core.Error):core.draft(self.c,self.x,dict(period='2026-11'))
    def test_cross_org(self):
        org=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('other',)).lastrowid;uid=self.c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(org,'outside',self.a['password'],'admin')).lastrowid;u=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone();i=t.create(self.c,self.a,self.d)
        with self.assertRaises(core.Error):self.move(u,i,'closed')
        with self.assertRaises(core.Error):t.grant(self.c,u,self.g)

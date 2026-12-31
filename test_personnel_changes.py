import unittest,tempfile,datetime as dt
from pathlib import Path
from unittest.mock import patch
import core, personnel_changes as pc, structure, inbox
class PersonnelTest(unittest.TestCase):
 def setUp(self):
    self.tmp=tempfile.TemporaryDirectory();p=Path(self.tmp.name)/'db';core.initialize(p);self.c=core.connect(p);self.c.execute("INSERT INTO organizations VALUES(1,'A'),(2,'B')")
    for i,org,role in [(1,1,'admin'),(2,1,'finance'),(3,1,'hr'),(4,2,'admin'),(5,1,'hr')]:self.c.execute('INSERT INTO users(id,org,username,password,role) VALUES(?,?,?,?,?)',(i,org,str(i),'unused',role))
    self.a,self.f,self.h,self.other,self.h2=self.c.execute('SELECT * FROM users ORDER BY id').fetchall();self.e=core.add_employee(self.c,self.a,{'number':'1','name':'E','department':'D','base':500000});b=structure.branch(self.c,self.a,{'code':'A','name':'A','city':'R'});d=structure.department(self.c,self.a,{'branch':b,'name':'D'});self.p=structure.position(self.c,self.a,{'department':d,'title':'Lead'});self.p2=structure.position(self.c,self.a,{'department':d,'title':'Staff'});structure.assign(self.c,self.a,{'employee':self.e,'position':self.p2});self.c.commit();self.clock=patch.object(pc,'today',return_value=dt.date(2026,11,1));self.clock.start();self.addCleanup(self.clock.stop)
 def tearDown(self):self.c.close();self.tmp.cleanup()
 def salary(self,**kw):return pc.submit(self.c,self.a,dict({'kind':'salary','employee':self.e,'effective':'2026-12-01','reason':'Revision','base':600000,'allowance':100000},**kw))
 def transfer(self):return pc.submit(self.c,self.a,{'kind':'transfer','employee':self.e,'effective':'2026-11-01','reason':'Transfer','position':self.p})
 def decide(self,u,i,stage=1,decision='approved'):return pc.decide(self.c,u,{'id':i,'stage':stage,'decision':decision,'note':'سبب الرفض' if decision=='rejected' else ''})
 def test_transfer(self):
    i=self.transfer();self.assertEqual(inbox.snapshot(self.c,self.h)['review_inbox'][0]['kind'],'personnel');self.decide(self.h,i);self.assertEqual(self.c.execute('SELECT position FROM org_assignments WHERE employee=?',(self.e,)).fetchone()[0],self.p2);pc.apply(self.c,self.h,{'id':i});self.assertEqual(self.c.execute('SELECT position FROM org_assignments WHERE employee=?',(self.e,)).fetchone()[0],self.p)
 def test_salary_and_history(self):
    i=self.salary();self.decide(self.f,i)
    with self.assertRaises(core.Error):pc.apply(self.c,self.f,{'id':i})
    with self.assertRaises(core.Error):core.draft(self.c,self.f,{'period':'2026-12'})
    with patch.object(pc,'today',return_value=dt.date(2026,12,1)):pc.apply(self.c,self.f,{'id':i})
    for p,expected in [('2026-11',500000),('2026-12',700000)]:
      run=core.draft(self.c,self.f,{'period':p});self.assertEqual(self.c.execute('SELECT net FROM payroll_lines WHERE run=? AND employee=?',(run,self.e)).fetchone()[0],expected)
 def test_privacy(self):
    i=self.salary();self.assertFalse(pc.snapshot(self.c,self.h)['personnel_changes']);self.assertFalse(pc.snapshot(self.c,self.other)['personnel_changes']);self.assertFalse(inbox.snapshot(self.c,self.h)['review_inbox'])
    for u in (self.a,self.h,self.other):
      with self.assertRaises(core.Error):self.decide(u,i)
 def test_frozen(self):
    pc.configure(self.c,self.a,{'kind':'transfer','steps':[{'type':'user','value':3},{'type':'user','value':5}]});i=self.transfer();pc.configure(self.c,self.a,{'kind':'transfer','steps':[{'type':'role','value':'hr'}]})
    with self.assertRaises(core.Error):self.decide(self.h2,i)
    self.decide(self.h,i);self.decide(self.h2,i,2)
 def test_stale(self):
    i=self.transfer();self.decide(self.h,i);structure.assign(self.c,self.a,{'employee':self.e,'position':self.p})
    with self.assertRaises(core.Error):pc.apply(self.c,self.h,{'id':i})
 def test_cancel_duplicate(self):
    i=self.transfer()
    with self.assertRaises(core.Error):self.salary()
    pc.cancel(self.c,self.a,{'id':i,'reason':'Withdraw'});self.salary()
 def test_salary_scope(self):
    with self.assertRaises(core.Error):pc.configure(self.c,self.a,{'kind':'salary','steps':[{'type':'role','value':'hr'},{'type':'role','value':'finance'}]})
    with self.assertRaises(core.Error):self.salary(effective='2026-12-02')
    core.draft(self.c,self.f,{'period':'2026-12'})
    with self.assertRaises(core.Error):self.salary()
 def test_rejected(self):
    i=self.transfer();self.decide(self.h,i,decision='rejected')
    with self.assertRaises(core.Error):pc.apply(self.c,self.h,{'id':i})

import unittest, tempfile, sqlite3
from pathlib import Path
import core, discipline
class DisciplineTests(unittest.TestCase):
 def setUp(self):
    self.tmp=tempfile.TemporaryDirectory();p=Path(self.tmp.name)/'db';core.initialize(p);self.c=core.connect(p)
    self.c.execute("INSERT INTO organizations VALUES(1,'A'),(2,'B')")
    for i,org,role in [(1,1,'admin'),(2,1,'hr'),(3,1,'finance'),(4,2,'admin'),(7,1,'hr')]:self.c.execute('INSERT INTO users(id,org,username,password,role) VALUES(?,?,?,?,?)',(i,org,str(i),'unused',role))
    self.a,self.h,self.f,self.other,self.h2=[self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone() for i in (1,2,3,4,7)]
    self.e=core.add_employee(self.c,self.a,{'number':'1','name':'Employee','department':'D','base':500000});self.e2=core.add_employee(self.c,self.a,{'number':'2','name':'Other','department':'D','base':500000})
    for i,e in [(5,self.e),(6,self.e2)]:self.c.execute("INSERT INTO users(id,org,username,password,role,employee) VALUES(?,1,?,'unused','employee',?)",(i,str(i),e))
    self.u,self.u2=[self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone() for i in (5,6)];self.c.commit()
 def tearDown(self):self.c.close();self.tmp.cleanup()
 def create(self,**kw):return discipline.create(self.c,self.h,dict({'employee':self.e,'reference':'D1','kind':'attendance','incident':'2026-01-01','facts':'Reported incident'},**kw))
 def prep(self):
    i=self.create();discipline.notify(self.c,self.h,{'id':i});discipline.respond(self.c,self.u,{'id':i,'response':'My statement'});discipline.propose(self.c,self.h,{'id':i,'proposal':'written_warning','reason':'Reviewed facts'});return i
 def decision(self,u,i,stage=1,decision='approve'):return discipline.review(self.c,u,{'id':i,'stage':stage,'decision':decision,'note':'Reviewed independently'})
 def test_scope(self):
    i=self.create();self.assertFalse(discipline.snapshot(self.c,self.u)['discipline_cases']);discipline.notify(self.c,self.h,{'id':i});self.assertEqual(len(discipline.snapshot(self.c,self.u)['discipline_cases']),1)
    for u in (self.u2,self.other,self.f):self.assertFalse(discipline.snapshot(self.c,u)['discipline_cases'])
 def test_validation(self):
    for bad in ({'kind':'x'},{'facts':''},{'incident':'2099-01-01'},{'employee':999}):
      with self.assertRaises(core.Error):self.create(**bad)
    self.create()
    with self.assertRaises(sqlite3.IntegrityError):self.create()
 def test_sequence(self):
    i=self.create()
    with self.assertRaises(core.Error):discipline.propose(self.c,self.h,{'id':i,'proposal':'written_warning','reason':'x'})
    with self.assertRaises(core.Error):discipline.respond(self.c,self.u,{'id':i,'response':'x'})
    discipline.notify(self.c,self.h,{'id':i})
    with self.assertRaises(core.Error):discipline.respond(self.c,self.u2,{'id':i,'response':'x'})
    with self.assertRaises(core.Error):discipline.respond(self.c,self.u,{'id':i,'response':''})
 def test_review_and_privacy(self):
    i=self.prep();item=discipline.snapshot(self.c,self.u)['discipline_cases'][0];self.assertNotIn('proposal',item);self.assertNotIn('history',item)
    for u in (self.h,self.u,self.other,self.f):
      with self.assertRaises(core.Error):self.decision(u,i)
    self.decision(self.a,i);r=discipline.snapshot(self.c,self.u)['discipline_cases'][0];self.assertEqual(r['outcome'],'written_warning');self.assertEqual(r['status'],'closed')
    with self.assertRaises(core.Error):self.decision(self.a,i)
 def test_no_financial_effect(self):
    i=self.prep();self.decision(self.a,i);self.assertEqual(self.c.execute('SELECT COUNT(*) FROM payroll_adjustments').fetchone()[0],0);self.assertEqual(self.c.execute('SELECT active FROM employees WHERE id=?',(self.e,)).fetchone()[0],1)
    run=core.draft(self.c,self.a,{'period':'2026-11'});self.assertEqual(self.c.execute('SELECT net FROM payroll_lines WHERE run=? AND employee=?',(run,self.e)).fetchone()[0],500000)
 def test_custom_frozen(self):
    discipline.configure(self.c,self.a,{'steps':[{'type':'user','value':7},{'type':'role','value':'admin'}]});i=self.prep();discipline.configure(self.c,self.a,{'steps':[{'type':'role','value':'admin'}]})
    with self.assertRaises(core.Error):self.decision(self.a,i)
    self.decision(self.h2,i);self.decision(self.a,i,2);self.assertEqual(discipline.snapshot(self.c,self.u)['discipline_cases'][0]['status'],'closed')
 def test_dismiss(self):
    i=self.prep();self.decision(self.a,i,decision='dismiss');self.assertEqual(discipline.snapshot(self.c,self.u)['discipline_cases'][0]['outcome'],'dismiss')
 def test_config_roles(self):
    for u,steps in [(self.h,[{'type':'role','value':'admin'}]),(self.a,[{'type':'role','value':'finance'}])]:
      with self.assertRaises(core.Error):discipline.configure(self.c,u,{'steps':steps})
 def test_snapshot_integration(self):
    i=self.prep();self.assertEqual(core.snapshot(self.c,self.a)['discipline_cases'][0]['id'],i)

import unittest,tempfile,sqlite3
from pathlib import Path
import core,expenses,payroll_extra
class ExpenseTest(unittest.TestCase):
 def setUp(self):
    self.tmp=tempfile.TemporaryDirectory();p=Path(self.tmp.name)/'db';core.initialize(p);self.c=core.connect(p);self.c.execute("INSERT INTO organizations VALUES(1,'A'),(2,'B')")
    for i,org,role in [(1,1,'admin'),(2,1,'finance'),(3,1,'hr'),(4,2,'admin')]:self.c.execute('INSERT INTO users(id,org,username,password,role) VALUES(?,?,?,?,?)',(i,org,str(i),'unused',role))
    self.a,self.f,self.h,self.other=self.c.execute('SELECT * FROM users ORDER BY id').fetchall();self.e=core.add_employee(self.c,self.a,{'number':'1','name':'Employee','department':'D','base':500000});self.e2=core.add_employee(self.c,self.a,{'number':'2','name':'Other','department':'D','base':500000})
    for i,e in [(5,self.e),(6,self.e2)]:self.c.execute("INSERT INTO users(id,org,username,password,role,employee) VALUES(?,1,?,'unused','employee',?)",(i,str(i),e))
    self.u,self.u2=self.c.execute('SELECT * FROM users WHERE id>=5 ORDER BY id').fetchall();self.c.commit()
 def tearDown(self):self.c.close();self.tmp.cleanup()
 def submit(self,**kw):return expenses.submit(self.c,self.u,dict({'kind':'expense','reference':'INV1','description':'Taxi','start':'2026-11-01','end':'2026-11-01','amount':25000},**kw))
 def decide(self,u,i,stage=1,decision='approved'):return expenses.decide(self.c,u,{'id':i,'stage':stage,'decision':decision})
 def test_valid_and_own_identity(self):
    i=self.submit(employee=self.e2);r=self.c.execute('SELECT * FROM expense_claims WHERE id=?',(i,)).fetchone();self.assertEqual(r['employee'],self.e);self.assertEqual(r['amount'],25000);self.assertEqual(core.snapshot(self.c,self.u)['employee_portal']['requests'][0]['kind'],'expense')
 def test_validation(self):
    for d in [{'amount':0},{'amount':True},{'kind':'invalid'},{'end':'2026-10-01'},{'start':'2026-02-30'},{'reference':''}]:
      with self.assertRaises(core.Error):self.submit(**d)
 def test_duplicates(self):
    self.submit()
    with self.assertRaises(sqlite3.IntegrityError):self.submit()
 def test_scope_and_self_review(self):
    i=self.submit();self.assertFalse(expenses.snapshot(self.c,self.u2)['expenses']);self.assertFalse(expenses.snapshot(self.c,self.other)['expenses'])
    for u in (self.u,self.h,self.other):
      with self.assertRaises(core.Error):self.decide(u,i)
    self.decide(self.f,i);self.assertEqual(expenses.snapshot(self.c,self.u)['expenses'][0]['status'],'approved')
 def test_frozen_route(self):
    expenses.configure(self.c,self.a,{'kind':'expense','steps':[{'type':'role','value':'hr'},{'type':'role','value':'finance'}]});i=self.submit();expenses.configure(self.c,self.a,{'kind':'expense','steps':[{'type':'role','value':'admin'}]})
    with self.assertRaises(core.Error):self.decide(self.f,i)
    self.decide(self.h,i);self.decide(self.f,i,2)
    with self.assertRaises(core.Error):self.decide(self.f,i,2)
 def test_final_role(self):
    with self.assertRaises(core.Error):expenses.configure(self.c,self.a,{'kind':'trip','steps':[{'type':'role','value':'hr'}]})
 def test_rejection(self):
    i=self.submit();self.decide(self.f,i,decision='rejected')
    with self.assertRaises(core.Error):expenses.handoff(self.c,self.a,{'id':i,'period':'2026-11'})
 def test_handoff(self):
    i=self.submit();self.decide(self.f,i);a=expenses.handoff(self.c,self.a,{'id':i,'period':'2026-11'})
    with self.assertRaises(core.Error):expenses.handoff(self.c,self.a,{'id':i,'period':'2026-11'})
    with self.assertRaises(core.Error):core.draft(self.c,self.a,{'period':'2026-11'})
    with self.assertRaises(core.Error):payroll_extra.decide(self.c,self.a,{'id':a,'status':'approved'})
    payroll_extra.decide(self.c,self.f,{'id':a,'status':'approved'});run=core.draft(self.c,self.a,{'period':'2026-11'});self.assertEqual(self.c.execute('SELECT net FROM payroll_lines WHERE run=? AND employee=?',(run,self.e)).fetchone()[0],525000);self.assertEqual(expenses.snapshot(self.c,self.u)['expenses'][0]['run'],run)
 def test_locked_period(self):
    i=self.submit();self.decide(self.f,i);core.draft(self.c,self.a,{'period':'2026-11'})
    with self.assertRaises(core.Error):expenses.handoff(self.c,self.a,{'id':i,'period':'2026-11'})
    self.assertIsNone(expenses.snapshot(self.c,self.u)['expenses'][0]['adjustment'])

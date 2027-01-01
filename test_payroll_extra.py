import tempfile,unittest,sqlite3
from pathlib import Path
import core,payroll_extra
class PayrollExtraTest(unittest.TestCase):
 def setUp(self):
    self.tmp=tempfile.TemporaryDirectory();p=Path(self.tmp.name)/'db';core.initialize(p);self.c=core.connect(p)
    self.c.execute("INSERT INTO organizations VALUES(1,'Test'),(2,'Other')")
    for i,org,role in [(1,1,'admin'),(2,1,'finance'),(3,1,'hr'),(4,2,'admin')]:self.c.execute('INSERT INTO users(id,org,username,password,role) VALUES(?,?,?,?,?)',(i,org,str(i),'unused',role))
    self.a,self.f,self.h,self.other=self.c.execute('SELECT * FROM users ORDER BY id').fetchall();self.e=core.add_employee(self.c,self.a,{'number':'1','name':'Test','department':'D','base':500000,'allowance':100000});self.c.commit()
 def tearDown(self):self.c.close();self.tmp.cleanup()
 def create(self,**d):return payroll_extra.create(self.c,self.a,dict({'employee':self.e,'period':'2026-11','kind':'bonus','amount':10000,'reference':'R','note':'test'},**d))
 def approve(self,i):return payroll_extra.decide(self.c,self.f,{'id':i,'status':'approved'})
 def test_overtime(self):
    self.assertEqual(payroll_extra.overtime(500000,100000,60,200),4250)
    i=self.create(kind='overtime',minutes=60,monthly_hours=200);self.assertEqual(self.c.execute('SELECT amount FROM payroll_adjustments WHERE id=?',(i,)).fetchone()[0],4250)
    with self.assertRaises(core.Error):payroll_extra.overtime(1,1,60,0)
 def test_pending_blocks_and_rollback(self):
    i=self.create()
    with self.assertRaises(core.Error):core.draft(self.c,self.a,{'period':'2026-11'})
    self.assertEqual(self.c.execute('SELECT count(*) FROM payroll').fetchone()[0],0)
    self.approve(i);run=core.draft(self.c,self.a,{'period':'2026-11'});self.assertEqual(self.c.execute('SELECT net FROM payroll_lines WHERE run=?',(run,)).fetchone()[0],610000)
 def test_components(self):
    self.approve(self.create());self.approve(self.create(kind='insurance',amount=5000,reference='S'));self.approve(self.create(kind='allowance',amount=2000,reference='T'));run=core.draft(self.c,self.a,{'period':'2026-11'});r=self.c.execute('SELECT * FROM payroll_lines WHERE run=?',(run,)).fetchone();self.assertEqual((r['allowance'],r['deduction'],r['net']),(112000,5000,607000));self.assertEqual(self.c.execute('SELECT count(*) FROM payroll_adjustment_lines').fetchone()[0],3)
 def test_permissions(self):
    i=self.create()
    for u in (self.a,self.h,self.other):
      with self.assertRaises(core.Error):payroll_extra.decide(self.c,u,{'id':i,'status':'approved'})
    self.assertEqual(payroll_extra.snapshot(self.c,self.h)['payroll_adjustments'],[]);self.assertEqual(payroll_extra.snapshot(self.c,self.other)['payroll_adjustments'],[])
 def test_duplicates_and_lock(self):
    self.approve(self.create())
    with self.assertRaises(core.Error) as dup:self.create()
    self.assertEqual(dup.exception.field,'reference')
    core.draft(self.c,self.a,{'period':'2026-11'})
    with self.assertRaises(core.Error):self.create(reference='new')
 def test_negative_rollback(self):
    self.approve(self.create(kind='deduction',amount=700000))
    with self.assertRaises(core.Error):core.draft(self.c,self.a,{'period':'2026-11'})
    self.assertEqual(self.c.execute('SELECT count(*) FROM payroll').fetchone()[0],0);self.assertEqual(self.c.execute('SELECT count(*) FROM payroll_adjustment_lines').fetchone()[0],0)
 def test_rejected_excluded(self):
    i=self.create();payroll_extra.decide(self.c,self.f,{'id':i,'status':'rejected'});core.draft(self.c,self.a,{'period':'2026-11'});self.assertEqual(self.c.execute('SELECT net FROM payroll_lines').fetchone()[0],600000)

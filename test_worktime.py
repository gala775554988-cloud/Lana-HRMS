import tempfile,unittest
from pathlib import Path
import core,workforce,scheduling,worktime,payroll_extra,access
class WorktimeTest(unittest.TestCase):
 def setUp(self):
    self.tmp=tempfile.TemporaryDirectory();p=Path(self.tmp.name)/'db';core.initialize(p);self.c=core.connect(p)
    self.c.execute("INSERT INTO organizations VALUES(1,'Test'),(2,'Other')")
    for i,org,role in [(1,1,'admin'),(2,1,'hr'),(3,1,'finance'),(4,2,'admin')]:self.c.execute('INSERT INTO users(id,org,username,password,role) VALUES(?,?,?,?,?)',(i,org,str(i),'unused',role))
    self.a,self.h,self.f,self.other=self.c.execute('SELECT * FROM users ORDER BY id').fetchall();self.e=core.add_employee(self.c,self.a,{'number':'1','name':'Test','department':'D','base':500000,'allowance':100000});self.c.execute("INSERT INTO users(id,org,username,password,role,employee) VALUES(5,1,'emp','unused','employee',?)",(self.e,));self.emp=self.c.execute('SELECT * FROM users WHERE id=5').fetchone();self.s=scheduling.create_shift(self.c,self.a,{'name':'Day','start':'09:00','end':'17:00','grace':5});worktime.configure(self.c,self.a,{'shift':self.s,'flex':30});self.day='2025-01-06'
 def tearDown(self):self.c.close();self.tmp.cleanup()
 def setup_day(self):
    scheduling.assign(self.c,self.a,{'employee':self.e,'shift':self.s,'day':self.day});workforce.attendance(self.c,self.a,{'employee':self.e,'day':self.day,'arrival':'09:20','departure':'19:00'})
 def request(self,**kwargs):return worktime.submit(self.c,self.emp,dict({'day':self.day,'start':'17:20','end':'18:20','reason':'test'},**kwargs))
 def approve(self,i):return worktime.decide(self.c,self.h,{'id':i,'status':'approved'})
 def test_flex(self):
    self.setup_day();r=scheduling.snapshot(self.c,self.a)['shift_days'][0];self.assertEqual((r['late'],r['early']),(0,0));self.c.execute("UPDATE attendance SET departure='17:00'");self.assertEqual(scheduling.snapshot(self.c,self.a)['shift_days'][0]['early'],20)
    with self.assertRaises(core.Error):worktime.configure(self.c,self.a,{'shift':self.s,'flex':0})
 def test_batch_atomic(self):
    self.setup_day();d={'employee':self.e,'shift':self.s,'start':'2025-01-05','end':'2025-01-07','weekdays':[6,0,1]}
    with self.assertRaises(core.Error):worktime.batch(self.c,self.a,d)
    self.assertEqual(self.c.execute('SELECT count(*) FROM shift_days').fetchone()[0],1);self.assertEqual(worktime.batch(self.c,self.a,dict(d,weekdays=[6,1])),2)
 def test_evidence(self):
    with self.assertRaises(core.Error):self.request()
    self.setup_day()
    for start,end in [('17:00','18:00'),('18:00','19:30'),('18:00','18:00')]:
      with self.assertRaises(core.Error):self.request(start=start,end=end)
    self.assertEqual(self.c.execute('SELECT count(*) FROM overtime_requests').fetchone()[0],0)
 def test_overlap(self):
    self.setup_day();self.request()
    with self.assertRaises(core.Error):self.request(start='18:00',end='19:00')
    self.request(start='18:20',end='19:00')
 def test_handoff(self):
    self.setup_day();i=self.request();self.approve(i);a=worktime.handoff(self.c,self.f,{'id':i,'monthly_hours':200});r=self.c.execute('SELECT * FROM payroll_adjustments WHERE id=?',(a,)).fetchone();self.assertEqual((r['amount'],r['status']),(4250,'pending'))
    with self.assertRaises(core.Error):worktime.handoff(self.c,self.f,{'id':i,'monthly_hours':200})
    payroll_extra.decide(self.c,self.a,{'id':a,'status':'approved'})
 def test_scope(self):
    self.setup_day();i=self.request();self.assertEqual(worktime.snapshot(self.c,self.other)['overtime_requests'],[]);self.assertEqual(worktime.snapshot(self.c,self.f)['overtime_requests'],[])
    for u in (self.emp,self.f,self.other):
      with self.assertRaises(core.Error):worktime.decide(self.c,u,{'id':i,'status':'approved'})
    with self.assertRaises(core.Error):worktime.handoff(self.c,self.f,{'id':i,'monthly_hours':200})
 def test_self_and_leave(self):
    self.setup_day();i=worktime.submit(self.c,self.h,{'employee':self.e,'day':self.day,'start':'17:20','end':'18:20','reason':'test'})
    with self.assertRaises(core.Error):self.approve(i)
    self.c.execute('DELETE FROM attendance')
    with self.assertRaises(core.Error):worktime.decide(self.c,self.a,{'id':i,'status':'approved'})

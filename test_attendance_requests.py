import unittest,tempfile
from pathlib import Path
import core,workforce,attendance_requests as ar,worktime,scheduling,portal
class AttendanceRequestTest(unittest.TestCase):
 def setUp(self):
    self.tmp=tempfile.TemporaryDirectory();p=Path(self.tmp.name)/'db';core.initialize(p);self.c=core.connect(p);c=self.c
    c.execute("INSERT INTO organizations VALUES(1,'One'),(2,'Two')")
    for i,org,role in [(1,1,'admin'),(2,1,'hr'),(3,1,'finance'),(4,2,'admin')]:c.execute('INSERT INTO users(id,org,username,password,role) VALUES(?,?,?,?,?)',(i,org,str(i),'unused',role))
    self.a,self.h,self.f,self.other=c.execute('SELECT * FROM users ORDER BY id').fetchall();self.e=core.add_employee(c,self.a,{'number':'1','name':'Test','department':'D','base':500000,'allowance':100000});c.execute("INSERT INTO users(id,org,username,password,role,employee) VALUES(5,1,'emp','unused','employee',?)",(self.e,));self.emp=c.execute('SELECT * FROM users WHERE id=5').fetchone();self.day='2025-01-06'
 def tearDown(self):self.c.close();self.tmp.cleanup()
 def submit(self,**kw):return ar.submit(self.c,self.emp,dict({'kind':'correction','day':self.day,'start':'09:00','end':'17:00','reason':'test'},**kw))
 def decide(self,i,u=None,stage=1,decision='approved'):return ar.decide(self.c,u or self.h,{'id':i,'stage':stage,'decision':decision,'note':'سبب الرفض' if decision=='rejected' else ''})
 def test_insert_only_on_approval(self):
    i=self.submit();self.assertIsNone(ar.current(self.c,1,self.e,self.day));self.decide(i);self.assertEqual(ar.current(self.c,1,self.e,self.day)['source'],'approved_correction');self.assertEqual(portal.snapshot(self.c,self.emp)['employee_portal']['requests'][0]['kind'],'attendance_request')
 def test_old_record_saved(self):
    workforce.attendance(self.c,self.a,{'employee':self.e,'day':self.day,'arrival':'09:20','departure':'17:00'});i=self.submit();self.decide(i);r=ar.snapshot(self.c,self.emp)['attendance_requests'][0];self.assertEqual(r['original']['arrival'],'09:20');self.assertEqual(ar.current(self.c,1,self.e,self.day)['arrival'],'09:00')
 def test_stale(self):
    i=self.submit();workforce.attendance(self.c,self.a,{'employee':self.e,'day':self.day,'arrival':'09:20','departure':'17:00'});
    with self.assertRaises(core.Error):self.decide(i)
    self.assertEqual(ar.snapshot(self.c,self.emp)['attendance_requests'][0]['status'],'pending')
 def test_permissions(self):
    i=self.submit();self.assertEqual(ar.snapshot(self.c,self.other)['attendance_requests'],[])
    for u in (self.emp,self.other,self.f):
      with self.assertRaises(core.Error):self.decide(i,u)
    self.decide(i)
    with self.assertRaises(core.Error):self.decide(i)
 def test_frozen_route(self):
    ar.configure(self.c,self.a,{'kind':'correction','steps':[{'type':'role','value':'admin'},{'type':'role','value':'hr'}]});i=self.submit();ar.configure(self.c,self.a,{'kind':'correction','steps':[{'type':'role','value':'hr'}]})
    with self.assertRaises(core.Error):self.decide(i)
    self.decide(i,self.a);self.assertIsNone(ar.current(self.c,1,self.e,self.day));self.decide(i,self.h,2);self.assertIsNotNone(ar.current(self.c,1,self.e,self.day))
 def test_other_types_no_mutation(self):
    for k,start,end in [('permission','10:00','11:00'),('remote','11:00','12:00'),('field','12:00','13:00')]:self.decide(self.submit(kind=k,start=start,end=end))
    self.assertIsNone(ar.current(self.c,1,self.e,self.day));self.assertEqual(self.c.execute('SELECT count(*) FROM payroll_adjustments').fetchone()[0],0)
 def test_overlap_reject(self):
    i=self.submit(kind='permission')
    with self.assertRaises(core.Error):self.submit(kind='remote')
    self.decide(i,decision='rejected');self.submit(kind='remote')
 def test_payroll_lock(self):
    i=self.submit();core.draft(self.c,self.a,{'period':'2025-01'})
    with self.assertRaises(core.Error):self.decide(i)
 def test_leave_conflict(self):
    self.c.execute("INSERT INTO requests(org,employee,start,end,days,status) VALUES (1,?,?,?,1,'approved')",(self.e,self.day,self.day))
    with self.assertRaises(core.Error):self.submit()

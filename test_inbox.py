import unittest,tempfile,datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo
import core,inbox,automation,attendance_requests as ar,flexible,access
class InboxTest(unittest.TestCase):
 def setUp(self):
    self.tmp=tempfile.TemporaryDirectory();p=Path(self.tmp.name)/'db';core.initialize(p);self.c=core.connect(p);c=self.c
    c.execute("INSERT INTO organizations VALUES(1,'One'),(2,'Two')")
    for i,org,role in [(1,1,'admin'),(2,1,'hr'),(3,1,'finance'),(4,2,'admin')]:c.execute('INSERT INTO users(id,org,username,password,role) VALUES(?,?,?,?,?)',(i,org,str(i),'unused',role))
    self.a,self.h,self.f,self.other=c.execute('SELECT * FROM users ORDER BY id').fetchall();self.e=core.add_employee(c,self.a,{'number':'1','name':'Test','department':'D','base':500000,'balance':10});c.execute("INSERT INTO users(id,org,username,password,role,employee) VALUES(5,1,'emp','unused','employee',?)",(self.e,));self.emp=c.execute('SELECT * FROM users WHERE id=5').fetchone();self.now=dt.datetime(2026,11,26,10,tzinfo=ZoneInfo('Asia/Riyadh'))
 def tearDown(self):self.c.close();self.tmp.cleanup()
 def submit(self):return ar.submit(self.c,self.emp,{'kind':'correction','day':'2026-11-25','start':'09:00','end':'17:00','reason':'test'})
 def view(self,u):return inbox.snapshot(self.c,u)['review_inbox']
 def configure(self,k,days=0):automation.configure(self.c,self.a,{'kind':k,'days':days,'hour':9,'enabled':True,'repeat':'once'})
 def notices(self,u):return automation.snapshot(self.c,u)['automation_notices']
 def test_routed_only_current_reviewer(self):
    i=self.submit();self.assertEqual(self.view(self.h)[0]['id'],i)
    for u in (self.a,self.emp,self.f,self.other):self.assertEqual(self.view(u),[])
    ar.decide(self.c,self.h,{'id':i,'stage':1,'decision':'approved'});self.assertEqual(self.view(self.h),[])
 def test_stage_changes(self):
    ar.configure(self.c,self.a,{'kind':'correction','steps':[{'type':'role','value':'admin'},{'type':'role','value':'hr'}]});i=self.submit();self.assertEqual(self.view(self.a)[0]['stage'],1);self.assertEqual(self.view(self.h),[])
    ar.decide(self.c,self.a,{'id':i,'stage':1,'decision':'approved'});self.assertEqual(self.view(self.a),[]);self.assertEqual(self.view(self.h)[0]['stage'],2)
 def test_direct_and_routed_same_id(self):
    i=self.submit();j=core.leave(self.c,self.emp,{'employee':self.e,'start':'2026-12-01','end':'2026-12-01'});self.assertEqual(i,j);self.assertEqual({x['kind'] for x in self.view(self.h)},{'attendance','direct_leave'})
 def test_flex_and_snapshot(self):
    f=flexible.save(self.c,self.a,{'name':'Test','fields':[{'key':'item','label':'Item','type':'text','required':True}],'steps':[{'type':'role','value':'hr'}]});flexible.submit(self.c,self.emp,{'form_id':f,'version':1,'answers':{'item':'x'}});self.assertEqual(core.snapshot(self.c,self.h)['review_inbox'][0]['kind'],'flex')
 def test_restricted(self):
    self.submit();p=access.save(self.c,self.a,{'name':'Limited','base_role':'hr','permissions':['directory.read']});access.assign(self.c,self.a,{'user':self.h['id'],'profile':p});self.assertEqual(self.view(self.h),[]);self.assertNotIn('review_inbox',core.snapshot(self.c,self.h));self.configure('inbox_pending');self.assertEqual(automation.run_org(self.c,1,self.now),0)
 def test_reminder(self):
    i=self.submit();self.configure('inbox_pending',1);self.assertEqual(automation.run_org(self.c,1,self.now),0);tomorrow=self.now+dt.timedelta(days=1);self.assertEqual(automation.run_org(self.c,1,tomorrow),1);self.assertEqual(automation.run_org(self.c,1,tomorrow),0);self.assertEqual(len(self.notices(self.h)),1);self.assertEqual(self.notices(self.emp),[]);self.assertEqual(self.notices(self.other),[]);ar.decide(self.c,self.h,{'id':i,'stage':1,'decision':'approved'});self.assertEqual(automation.run_org(self.c,1,tomorrow+dt.timedelta(days=1)),0)
 def test_escalation_no_grant(self):
    self.submit();self.configure('inbox_escalation');self.assertEqual(automation.run_org(self.c,1,self.now),1);self.assertEqual(self.view(self.a),[]);n=self.notices(self.a)[0];self.assertIsNone(n['target']);self.assertNotIn('Test',n['message']);self.assertEqual(self.notices(self.other),[]);self.assertEqual(self.notices(self.h),[])
 def test_reset_timer_next_stage(self):
    ar.configure(self.c,self.a,{'kind':'correction','steps':[{'type':'role','value':'admin'},{'type':'role','value':'hr'}]});i=self.submit();self.configure('inbox_pending',1);automation.run_org(self.c,1,self.now);ar.decide(self.c,self.a,{'id':i,'stage':1,'decision':'approved'});tomorrow=self.now+dt.timedelta(days=1);self.assertEqual(automation.run_org(self.c,1,tomorrow),0);self.assertEqual(automation.run_org(self.c,1,tomorrow+dt.timedelta(days=1)),1);self.assertEqual(len(self.notices(self.h)),1)
if __name__=='__main__':unittest.main()

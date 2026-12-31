import datetime as dt,tempfile,unittest
from pathlib import Path
from zoneinfo import ZoneInfo
import core,automation,flexible

class AutomationTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db';core.bootstrap(self.path,'admin','very-long-password');self.c=core.connect(self.path);self.a=self.c.execute('SELECT * FROM users').fetchone();self.org=self.a['org'];self.users=[]
        for i,role in enumerate(['employee','employee','hr']):
            eid=core.add_employee(self.c,self.a,{'number':str(i),'name':'Person '+str(i),'department':'HR','base':500000});uid=core.add_user(self.c,self.a,{'username':'user'+str(i),'password':'very-long-password','role':role,'employee':eid});self.users.append(self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone())
        self.e,self.other,self.hr=self.users;self.now=dt.datetime(2026,11,26,10,tzinfo=ZoneInfo('Asia/Riyadh'))
        self.c.execute("INSERT INTO contracts(org,employee,kind,start,end,reference) VALUES (?,?,'fixed','2026-01-01','2026-12-01','x')",(self.org,self.e['employee']))
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def configure(self,kind='contract_expiry',**kw):return automation.configure(self.c,self.a,{'kind':kind,'enabled':True,'days':10,'hour':9,'repeat':'once',**kw})
    def run_at(self,now=None):return automation.run_org(self.c,self.org,now or self.now)
    def notices(self,u):return automation.snapshot(self.c,u)['automation_notices']
    def test_disabled_default(self):self.assertEqual(self.run_at(),0)
    def test_role_and_validation(self):
        for kw in [{'hour':24},{'days':-1},{'repeat':'weekly'},{'enabled':1}]:
            with self.assertRaises(core.Error):self.configure(**kw)
        with self.assertRaises(core.Error):automation.configure(self.c,self.e,{'kind':'contract_expiry'})
    def test_schedule_and_recipient(self):
        self.configure(hour=11);self.assertEqual(self.run_at(),0);self.assertEqual(self.run_at(self.now.replace(hour=11)),3);self.assertEqual(len(self.notices(self.e)),1);self.assertEqual(len(self.notices(self.hr)),1);self.assertEqual(self.notices(self.other),[])
    def test_once_and_read(self):
        self.configure();self.assertEqual(self.run_at(),3);self.assertEqual(self.run_at(),0);self.assertEqual(self.run_at(self.now+dt.timedelta(days=1)),0);i=self.notices(self.e)[0]['id']
        with self.assertRaises(core.Error):automation.mark_read(self.c,self.other,{'id':i})
        automation.mark_read(self.c,self.e,{'id':i});self.assertTrue(self.notices(self.e)[0]['read_at'])
    def test_daily_and_window(self):
        self.configure(days=2,repeat='daily');self.assertEqual(self.run_at(),0);self.configure(repeat='daily');self.assertEqual(self.run_at(),3);self.assertEqual(self.run_at(),0);self.assertEqual(self.run_at(self.now+dt.timedelta(days=1)),3)
    def test_tenant_isolation(self):
        oid=self.c.execute("INSERT INTO organizations(name) VALUES ('Other')").lastrowid;self.assertEqual(automation.run_org(self.c,oid,self.now),0);self.assertEqual(automation.snapshot(self.c,self.other)['automation_rules'],[])
    def test_overdue(self):
        self.configure('task_overdue',days=0);self.c.execute("INSERT INTO work_tasks(org,assignee,issuer,title,description,due,priority) VALUES (?,?,?,'T','','2026-11-25','normal')",(self.org,self.e['employee'],self.a['id']));self.assertEqual(self.run_at(),2);self.assertEqual(self.notices(self.hr),[]);self.c.execute("UPDATE work_tasks SET status='closed'");self.assertEqual(self.run_at(),0)
    def test_flex_reviewer(self):
        f=flexible.save(self.c,self.a,{'name':'Test','fields':[{'key':'item','label':'Item','type':'text','required':True}],'steps':[{'type':'role','value':'hr'}]});r=flexible.submit(self.c,self.e,{'form_id':f,'version':1,'answers':{'item':'x'}});self.c.execute("UPDATE flex_requests SET created_at='2026-11-25 01:00:00' WHERE id=?",(r,));self.configure('flex_pending',days=1);self.assertEqual(self.run_at(),1);self.assertEqual(sorted(n['kind'] for n in self.notices(self.hr)),['flex','flex_pending']);self.assertEqual(self.notices(self.e),[]);flexible.decide(self.c,self.hr,{'id':r,'stage':1,'decision':'approved'});self.assertEqual(self.run_at(),0)
    def test_document_expiry(self):
        self.configure('document_expiry');self.c.execute("INSERT INTO documents(org,employee,kind,reference,expires,content,status,created_by) VALUES (?,?,'identity','x','2026-12-01',?,'approved',?)",(self.org,self.e['employee'],b'x',self.a['id']));self.assertEqual(self.run_at(),3);self.c.execute("UPDATE documents SET status='superseded'");self.assertEqual(self.run_at(),0)
    def test_legacy_approval(self):
        self.configure('approval_pending',days=0);self.c.execute("INSERT INTO approval_cases(org,kind,target,employee,creator,manager) VALUES (?,'leave',1,?,?,?)",(self.org,self.e['employee'],self.e['id'],self.other['employee']));self.assertEqual(self.run_at(),1);self.assertEqual(len(self.notices(self.other)),1);self.assertEqual(self.notices(self.e),[])

if __name__=='__main__':unittest.main()

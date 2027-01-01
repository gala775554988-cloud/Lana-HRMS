import unittest,tempfile
from pathlib import Path
import core,leave_types as lt,leave_policy,workforce

class LeaveTypesTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.db=Path(self.tmp.name)/'db';core.bootstrap(self.db,'admin','very-long-password');self.c=core.connect(self.db);self.a=self.c.execute('SELECT * FROM users').fetchone();self.e=core.add_employee(self.c,self.a,dict(number='1',name='A',department='HR',base=0,balance=10));uid=core.add_user(self.c,self.a,dict(username='hr',role='hr',password='very-long-password'));self.h=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone();uid=core.add_user(self.c,self.a,dict(username='emp',role='employee',employee=self.e,password='very-long-password'));self.emp=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone();self.c.commit()
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def config(self,**kw):return lt.save(self.c,self.a,dict(code='sick',name='مرضية',year_limit=5,minimum_service_days=0,active=True,revision=0)|kw)
    def req(self,start='2026-12-01',end='2026-12-03',code='sick'):return core.leave(self.c,self.emp,dict(start=start,end=end,type_code=code))
    def decide(self,r,status='approved'):return core.decide(self.c,self.h,dict(id=r,status=status,note='سبب الرفض' if status=='rejected' else ''))
    def test_separate_balance(self):
        self.config();r=self.req();self.decide(r);self.assertEqual(leave_policy.balance(self.c,self.a,self.e),10);self.assertEqual(core.snapshot(self.c,self.emp)['requests'][0]['type_name'],'مرضية');self.assertEqual(lt.usage(self.c,self.a['org'],self.e,'sick',2026),3)
    def test_pending_counts_and_reject_frees(self):
        self.config();r=self.req();self.assertRaises(core.Error,self.req,'2026-12-04','2026-12-06');self.decide(r,'rejected');self.req('2026-12-04','2026-12-06')
    def test_history_after_change(self):
        self.config();r=self.req();self.config(revision=1,name='جديد',year_limit=1,active=False);self.decide(r);self.assertEqual(core.snapshot(self.c,self.emp)['requests'][0]['type_name'],'مرضية');self.assertRaises(core.Error,self.req,'2026-12-07','2026-12-07')
    def test_service_required(self):
        self.config(minimum_service_days=90);self.assertRaises(core.Error,self.req);workforce.contract(self.c,self.a,dict(employee=self.e,kind='unlimited',start='2026-01-01',reference='one'));self.req()
    def test_gap_resets_service(self):
        self.config(minimum_service_days=90);workforce.contract(self.c,self.a,dict(employee=self.e,kind='fixed',start='2025-01-01',end='2026-01-01',reference='one'));workforce.contract(self.c,self.a,dict(employee=self.e,kind='unlimited',start='2026-11-01',reference='two'));self.assertRaises(core.Error,self.req)
    def test_annual_still_deducted(self):
        r=self.req(code='annual');self.decide(r);self.assertEqual(leave_policy.balance(self.c,self.a,self.e),7)
    def test_permissions_and_validation(self):
        self.assertRaises(core.Error,lt.save,self.c,self.emp,{});self.assertRaises(core.Error,self.config,code='annual');self.assertRaises(core.Error,self.config,year_limit=True);self.config();self.assertRaises(core.Error,self.config);self.assertRaises(core.Error,self.req,'2026-12-31','2027-01-01')
    def test_tenant_isolation(self):
        self.config();org=self.c.execute("INSERT INTO organizations(name) VALUES ('Other')").lastrowid;uid=self.c.execute("INSERT INTO users(org,username,password,role) VALUES (?,?,?,'admin')",(org,'other',self.a['password'])).lastrowid;b=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone();self.assertEqual(lt.snapshot(self.c,b)['leave_types'],[]);e=core.add_employee(self.c,b,dict(number='2',name='B',department='Ops',base=0));self.assertRaises(core.Error,core.leave,self.c,b,dict(employee=e,start='2026-12-01',end='2026-12-02',type_code='sick'))
    def test_no_overlap_between_types(self):
        self.config();self.req();self.assertRaises(core.Error,self.req,code='annual')

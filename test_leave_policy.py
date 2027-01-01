import unittest,tempfile
from pathlib import Path
import core,leave_policy as lp
class PolicyTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.db=Path(self.tmp.name)/'db';core.bootstrap(self.db,'admin','very-long-password');self.c=core.connect(self.db);self.a=self.c.execute('SELECT * FROM users').fetchone();self.e=core.add_employee(self.c,self.a,dict(number='1',name='A',department='HR',base=0,balance=10));uid=core.add_user(self.c,self.a,dict(username='hr',role='hr',password='very-long-password'));self.h=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone();uid=core.add_user(self.c,self.a,dict(username='emp',role='employee',employee=self.e,password='very-long-password'));self.emp=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone();self.c.commit()
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def config(self,**kw):return lp.save(self.c,self.a,dict(annual_days=21,carry_review_limit=5,exclude_holidays=True,revision=lp.policy(self.c,self.a)['revision'])|kw)
    def proposal(self,**kw):return lp.propose(self.c,self.a,dict(employee=self.e,year=lp.current_year(),expected_balance=10,revision=1,reason='Reviewed entitlement')|kw)
    def request(self):return core.leave(self.c,self.emp,dict(start='2026-12-01',end='2026-12-03'))
    def test_holiday_and_snapshot(self):
        self.config();lp.holiday(self.c,self.a,dict(day='2026-12-02',name='Holiday'));r=self.request();self.assertEqual(self.c.execute('SELECT days FROM requests WHERE id=?',(r,)).fetchone()[0],2);lp.holiday(self.c,self.a,dict(day='2026-12-02',name='Holiday',active=False));core.decide(self.c,self.h,dict(id=r,status='approved'));self.assertEqual(lp.balance(self.c,self.a,self.e),8)
    def test_default_calendar_days(self):
        lp.holiday(self.c,self.a,dict(day='2026-12-02',name='Holiday'));r=self.request();self.assertEqual(self.c.execute('SELECT days FROM requests WHERE id=?',(r,)).fetchone()[0],3)
    def test_all_holidays(self):
        self.config();lp.holiday(self.c,self.a,dict(day='2026-12-01',name='Holiday'));self.assertRaises(core.Error,core.leave,self.c,self.emp,dict(start='2026-12-01',end='2026-12-01'))
    def test_review_preserves_carry(self):
        self.config();r=self.proposal();self.assertEqual(lp.balance(self.c,self.a,self.e),10);self.assertRaises(core.Error,lp.decide,self.c,self.a,dict(id=r,status='approved'));lp.decide(self.c,self.h,dict(id=r,status='approved'));self.assertEqual(lp.balance(self.c,self.a,self.e),31);self.assertRaises(core.Error,self.proposal,expected_balance=31);self.assertRaises(core.Error,lp.decide,self.c,self.h,dict(id=r,status='approved'))
    def test_stale_balance(self):
        self.config();r=self.proposal();self.c.execute('UPDATE balances SET days=9 WHERE employee=?',(self.e,));self.assertRaises(core.Error,lp.decide,self.c,self.h,dict(id=r,status='approved'));lp.decide(self.c,self.h,dict(id=r,status='rejected'));self.proposal(expected_balance=9)
    def test_stale_policy(self):
        self.config();r=self.proposal();self.config(annual_days=25);self.assertRaises(core.Error,lp.decide,self.c,self.h,dict(id=r,status='approved'))
    def test_permissions(self):
        self.config();self.assertRaises(core.Error,lp.save,self.c,self.h,dict());self.assertRaises(core.Error,lp.propose,self.c,self.emp,dict());self.assertRaises(core.Error,lp.holiday,self.c,self.emp,dict());self.assertNotIn('leave_balances',lp.snapshot(self.c,self.emp));self.assertEqual(lp.snapshot(self.c,self.emp)['leave_credits'],[])
    def test_cross_tenant(self):
        self.config();r=self.proposal();org=self.c.execute("INSERT INTO organizations(name) VALUES ('Other')").lastrowid;uid=self.c.execute("INSERT INTO users(org,username,password,role) VALUES (?,?,?,'admin')",(org,'other',self.a['password'])).lastrowid;b=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone();self.assertEqual(lp.policy(self.c,b)['annual_days'],0);self.assertEqual(lp.snapshot(self.c,b)['leave_credits'],[]);self.assertRaises(core.Error,lp.decide,self.c,b,dict(id=r,status='approved'));self.assertRaises(core.Error,lp.propose,self.c,b,dict(employee=self.e,year=lp.current_year(),reason='Other'))
    def test_invalid_revision_and_values(self):
        self.config();self.assertRaises(core.Error,self.config,revision=0);self.assertRaises(core.Error,self.config,annual_days=True);self.assertRaises(core.Error,self.proposal,year=lp.current_year()+1);self.assertRaises(core.Error,self.proposal,expected_balance=9)

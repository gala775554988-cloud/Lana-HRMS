import http.client, json, os, tempfile, threading, time, unittest
from pathlib import Path
from unittest.mock import patch
from cryptography.fernet import Fernet
import core, mfa, postgres_rls, security, server, validation

class RlsClassificationTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.db=Path(self.tmp.name)/'db'
        core.initialize(self.db);self.c=core.connect(self.db)
        self.cols={}
        for (t,) in self.c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
            self.cols[t]=[r[1] for r in self.c.execute(f'PRAGMA table_info({t})')]
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def test_every_table_classified(self):
        policies=postgres_rls.classify(self.cols)
        self.assertEqual(set(policies),set(self.cols));self.assertEqual(len(policies),164)
        self.assertIn('org =',policies['employees']);self.assertIn('user_id =',policies['sessions'])
        self.assertEqual(policies['login_limits'],postgres_rls._SYSTEM)
        self.assertIn('id =',policies['organizations'])
    def test_unknown_table_fails_closed(self):
        self.assertEqual(postgres_rls.classify({'mystery':['id','x']})['mystery'],postgres_rls._SYSTEM)
    def test_policy_sql_forces_rls_with_check(self):
        sql='\n'.join(postgres_rls.policy_sql('employees',postgres_rls._ORG))
        for token in ('ENABLE ROW LEVEL SECURITY','FORCE ROW LEVEL SECURITY','USING','WITH CHECK','madar.org_id'):
            self.assertIn(token,sql)
    def test_rollback_sql(self):
        sql='\n'.join(postgres_rls.rollback_sql(['employees']))
        self.assertIn('DROP POLICY IF EXISTS',sql);self.assertIn('DISABLE ROW LEVEL SECURITY',sql)
    def test_install_sql_role_is_nobypassrls(self):
        src=Path('postgres_rls.py').read_text()
        self.assertIn('NOBYPASSRLS',src);self.assertIn('NOSUPERUSER',src)

class ValidationTest(unittest.TestCase):
    def test_rejects_bool_as_int_and_bad_values(self):
        for fn in (lambda:validation.integer({'n':True},'n'),
                   lambda:validation.identifier({'id':'x'}),
                   lambda:validation.identifier({'id':True}),
                   lambda:validation.date({'d':'2026-02-30'},'d'),
                   lambda:validation.period({'period':'2026-13'}),
                   lambda:validation.choice({'r':'root'},'r',('admin',)),
                   lambda:validation.text({'t':'x'*151},'t'),
                   lambda:validation.password({'password':'short'}),
                   lambda:validation.payload([1])):
            self.assertRaises(core.Error,fn)
    def test_accepts_valid(self):
        self.assertEqual(validation.integer({'n':3},'n'),3)
        self.assertEqual(validation.integer({'n':'٣'},'n'),3)  # Arabic digits
        self.assertEqual(str(validation.date({'d':'2026-01-31'},'d')),'2026-01-31')
        self.assertEqual(validation.period({'period':'2026-12'}),'2026-12')

class IdleAndMfaHttpTest(unittest.TestCase):
    def setUp(self):
        self.env=patch.dict(os.environ,{'MADAR_MFA_KEY':Fernet.generate_key().decode(),'MADAR_MFA_ENFORCEMENT':'on','MADAR_SESSION_IDLE_SECONDS':'1800'})
        self.env.start();self.tmp=tempfile.TemporaryDirectory();self.db=str(Path(self.tmp.name)/'db')
        core.bootstrap(self.db,'admin','long-test-password')
        self.old=server.DB;server.DB=self.db
        self.httpd=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        threading.Thread(target=self.httpd.serve_forever,daemon=True).start()
    def tearDown(self):
        self.httpd.shutdown();server.DB=self.old;self.env.stop();self.tmp.cleanup()
    def req(self,path,data=None,headers=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.httpd.server_port,timeout=10)
        conn.request('POST' if data is not None else 'GET',path,json.dumps(data) if data is not None else None,
                     {'Content-Type':'application/json',**(headers or {})})
        r=conn.getresponse();body=json.loads(r.read() or b'{}');return r.status,body,r.getheader('Set-Cookie')
    def login(self):
        st,_,cookie=self.req('/api/login',{'username':'admin','password':'long-test-password'})
        self.assertEqual(st,200);return {'Cookie':cookie.split(';')[0]}
    def test_enrolment_only_until_mfa_enabled_then_sections(self):
        h=self.login()
        st,boot,_=self.req('/api/state/bootstrap',headers=h);self.assertEqual(st,200)
        self.assertTrue(boot['account_security']['required']);self.assertNotIn('employees',boot)
        st,body,_=self.req('/api/state/people',headers=h);self.assertEqual(st,403)
        self.assertEqual(body['code'],'mfa_enrollment_required')
        st,_,_=self.req('/api/state',headers=h);self.assertEqual(st,403)
        h['X-CSRF-Token']=boot['csrf']
        st,start,_=self.req('/api/account/mfa/start',{'password':'long-test-password'},h);self.assertEqual(st,200)
        secret=start['result']['secret']
        st,confirm,cookie=self.req('/api/account/mfa/confirm',
            {'password':'long-test-password','code':mfa.totp(secret,int(time.time())//30)},h)
        self.assertEqual(st,200);h={'Cookie':cookie.split(';')[0]}
        st,people,_=self.req('/api/state/people',headers=h);self.assertEqual(st,200)
        self.assertIn('employees',people);self.assertNotIn('payroll_lines',people)
        st,boot,_=self.req('/api/state/bootstrap',headers=h)
        self.assertFalse(boot['account_security']['required'])
        # Sensitive role cannot disable MFA.
        h['X-CSRF-Token']=boot['csrf']
        code=confirm['result']['codes'][0]
        st,_,_=self.req('/api/account/mfa/disable',{'password':'long-test-password','code':code},h)
        self.assertEqual(st,400)
    def test_idle_expiry_deletes_session(self):
        h=self.login()
        with core.connect(self.db) as c:
            c.execute('UPDATE security_sessions SET last_seen=?',(int(time.time())-1801,));c.commit()
        st,_,_=self.req('/api/state/bootstrap',headers=h);self.assertEqual(st,401)
        with core.connect(self.db) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM sessions').fetchone()[0],0)
    def test_idle_config_bounds(self):
        with patch.dict(os.environ,{'MADAR_SESSION_IDLE_SECONDS':'60'}):
            self.assertRaises(core.Error,security.idle_seconds)
        with patch.dict(os.environ,{'MADAR_SESSION_IDLE_SECONDS':'900'}):
            self.assertEqual(security.idle_seconds(),900)

if __name__=='__main__':unittest.main()

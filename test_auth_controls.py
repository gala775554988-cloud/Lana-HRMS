import tempfile, time, unittest
from pathlib import Path
import core, security, workforce

class AuthControlsTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db';core.bootstrap(self.path,'admin','synthetic-password');self.c=core.connect(self.path);self.u=self.c.execute('SELECT * FROM users').fetchone()
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def test_distributed_attempts_have_per_account_limit(self):
        now=int(time.time())
        for i in range(10):
            ip='198.51.100.'+str(i+1);self.assertFalse(security.blocked(self.c,'target',ip,now));security.failed(self.c,'target',ip,now)
        self.assertTrue(security.blocked(self.c,'target','203.0.113.25',now))
        self.assertFalse(security.blocked(self.c,'someone-else','203.0.113.25',now))
        self.assertFalse(security.blocked(self.c,'target','203.0.113.25',now+901))
    def test_success_resets_account_limit_without_resetting_ip_limit(self):
        now=int(time.time())
        for i in range(9):security.failed(self.c,'admin','198.51.100.1',now)
        security.opened(self.c,self.u,'hashed-token','csrf',now,'admin','198.51.100.2')
        account=security.buckets('admin','198.51.100.2')[2][0]
        self.assertIsNone(self.c.execute('SELECT 1 FROM login_limits WHERE bucket=?',(account,)).fetchone())
        self.assertEqual(self.c.execute('SELECT failures FROM login_limits WHERE bucket=?',(security.buckets('admin','198.51.100.1')[0][0],)).fetchone()[0],9)
    def test_password_bounds_and_types_match_login(self):
        for value in (None,True,12,'short','x'*1025):
            with self.assertRaises(core.Error):core.password_hash(value)
        value='x'*1024;self.assertTrue(core.verify(value,core.password_hash(value)))
    def test_archived_employee_cannot_receive_new_login_account(self):
        e=core.add_employee(self.c,self.u,{'number':'TEST','name':'Synthetic','department':'Test','base':0})
        workforce.archive(self.c,self.u,{'id':e,'active':False,'reason':'test'})
        for role in ('admin','finance','hr','employee'):
            with self.assertRaises(core.Error):core.add_user(self.c,self.u,{'username':role,'role':role,'employee':e,'password':'synthetic-password'})
        self.assertEqual(self.c.execute('SELECT count(*) FROM users').fetchone()[0],1)
    def test_last_active_linked_admin_is_not_archived(self):
        e=core.add_employee(self.c,self.u,{'number':'TEST','name':'Synthetic','department':'Test','base':0})
        self.c.execute('UPDATE users SET employee=? WHERE id=?',(e,self.u['id']));u=self.c.execute('SELECT * FROM users WHERE id=?',(self.u['id'],)).fetchone()
        with self.assertRaises(core.Error):workforce.archive(self.c,u,{'id':e,'active':False,'reason':'test'})
        self.assertEqual(self.c.execute('SELECT active FROM employees WHERE id=?',(e,)).fetchone()[0],1)
        core.add_user(self.c,u,{'username':'independent-admin','password':'synthetic-password','role':'admin','employee':None})
        workforce.archive(self.c,u,{'id':e,'active':False,'reason':'test'})
        self.assertEqual(self.c.execute('SELECT active FROM employees WHERE id=?',(e,)).fetchone()[0],0)

class ProxyTrustTest(unittest.TestCase):
    def networks(self):return security.proxy_networks('127.0.0.1/32,10.0.0.0/8,::1/128')
    def test_untrusted_peer_cannot_spoof_forwarded_address(self):
        self.assertEqual(security.client_ip('203.0.113.5','198.51.100.1',self.networks()),'203.0.113.5')
        self.assertEqual(security.client_ip('127.0.0.1','198.51.100.1'),'127.0.0.1')
    def test_trusted_peer_uses_nearest_untrusted_hop(self):
        self.assertEqual(security.client_ip('127.0.0.1','198.51.100.1, 203.0.113.5',self.networks()),'203.0.113.5')
        self.assertEqual(security.client_ip('127.0.0.1','198.51.100.1, 10.1.2.3',self.networks()),'198.51.100.1')
    def test_ipv6_and_mixed_hops(self):
        self.assertEqual(security.client_ip('::1','2001:db8::0001',self.networks()),'2001:db8::1')
        self.assertEqual(security.client_ip('127.0.0.1','198.51.100.1, ::1',self.networks()),'198.51.100.1')
    def test_invalid_long_or_ambiguous_chain_falls_back_to_peer(self):
        for value in ('invalid','198.51.100.1:80','fe80::1%eth0','198.51.100.1,','x'*2049,','.join(['198.51.100.1']*17),'10.1.2.3,10.2.3.4'):
            self.assertEqual(security.client_ip('127.0.0.1',value,self.networks()),'127.0.0.1')
    def test_invalid_or_universal_proxy_config_is_rejected(self):
        for value in ('0.0.0.0/0','::/0','not-a-network'):
            with self.assertRaises(ValueError):security.proxy_networks(value)
        self.assertEqual(security.proxy_networks(''),())

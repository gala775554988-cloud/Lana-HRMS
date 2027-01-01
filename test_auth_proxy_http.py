import os
import unittest
import security, server
import test_session_lifecycle as fixture
os.environ.setdefault('MADAR_MFA_ENFORCEMENT','off')  # RC56: legacy HTTP fixtures; enforcement covered in test_rc56_security.py

class ProxyHTTPTest(unittest.TestCase):
    request=fixture.SessionLifecycleTest.request
    def setUp(self):
        self.old_proxies=server.TRUSTED_PROXIES;fixture.SessionLifecycleTest.setUp(self)
    def tearDown(self):
        server.TRUSTED_PROXIES=self.old_proxies;fixture.SessionLifecycleTest.tearDown(self)
    def test_forged_headers_do_not_evade_pair_limit_by_default(self):
        server.TRUSTED_PROXIES=()
        for _ in range(5):self.assertEqual(self.request('/api/login',{'username':'unknown','password':'wrong'},{'X-Forwarded-For':'198.51.100.1'})[0],401)
        self.assertEqual(self.request('/api/login',{'username':'unknown','password':'wrong'},{'X-Forwarded-For':'203.0.113.3'})[0],429)
    def test_trusted_clients_are_separate_but_account_limit_spans_clients(self):
        server.TRUSTED_PROXIES=security.proxy_networks('127.0.0.1/32')
        for _ in range(5):self.assertEqual(self.request('/api/login',{'username':'unknown','password':'wrong'},{'X-Forwarded-For':'198.51.100.1'})[0],401)
        for _ in range(5):self.assertEqual(self.request('/api/login',{'username':'unknown','password':'wrong'},{'X-Forwarded-For':'203.0.113.3'})[0],401)
        self.assertEqual(self.request('/api/login',{'username':'unknown','password':'wrong'},{'X-Forwarded-For':'203.0.113.4'})[0],429)

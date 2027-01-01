"""RC58 SSRF/DNS egress guard regression tests (mocked DNS, no network)."""
import os, socket, unittest, urllib.request
from unittest.mock import patch
import egress_guard

def resolver_for(*ips):
    def resolve(host, port, proto=0):
        out = []
        for ip in ips:
            family = socket.AF_INET6 if ':' in ip else socket.AF_INET
            sockaddr = (ip, port, 0, 0) if family == socket.AF_INET6 else (ip, port)
            out.append((family, socket.SOCK_STREAM, proto, '', sockaddr))
        return out
    return resolve

class EgressGuardTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {}, clear=False)
        self.env.start(); os.environ.pop('MADAR_EGRESS_ALLOW_PRIVATE_HOSTS', None)
    def tearDown(self): self.env.stop()
    def test_public_ipv4_and_ipv6_pass(self):
        self.assertEqual(egress_guard.resolve_public('idp.example.com', resolver=resolver_for('93.184.216.34')), ['93.184.216.34'])
        self.assertEqual(egress_guard.resolve_public('idp.example.com', resolver=resolver_for('2606:2800:220:1:248:1893:25c8:1946')), ['2606:2800:220:1:248:1893:25c8:1946'])
    def test_private_loopback_linklocal_reserved_rejected(self):
        for ip in ('10.0.0.5','172.16.1.1','192.168.1.1','127.0.0.1','169.254.10.1','100.64.0.1','0.0.0.0','224.0.0.1','::1','fe80::1','fd00::1','::'):
            with self.subTest(ip=ip), self.assertRaises(egress_guard.EgressError):
                egress_guard.resolve_public('idp.example.com', resolver=resolver_for(ip))
    def test_cloud_metadata_rejected(self):
        for ip in ('169.254.169.254','fd00:ec2::254'):
            with self.subTest(ip=ip), self.assertRaises(egress_guard.EgressError):
                egress_guard.resolve_public('metadata.example.com', resolver=resolver_for(ip))
    def test_mixed_answer_rejected_wholly(self):
        with self.assertRaises(egress_guard.EgressError):
            egress_guard.resolve_public('idp.example.com', resolver=resolver_for('93.184.216.34','10.0.0.5'))
    def test_private_ip_literal_rejected_without_dns(self):
        def boom(*a, **k): raise AssertionError('DNS must not run for literals')
        with self.assertRaises(egress_guard.EgressError):
            egress_guard.resolve_public('192.168.0.10', resolver=boom)
        self.assertEqual(egress_guard.resolve_public('93.184.216.34', resolver=boom), ['93.184.216.34'])
    def test_dns_failure_and_empty_fail_closed(self):
        def fail(*a, **k): raise socket.gaierror('nx')
        with self.assertRaises(egress_guard.EgressError):
            egress_guard.resolve_public('idp.example.com', resolver=fail)
        with self.assertRaises(egress_guard.EgressError):
            egress_guard.resolve_public('idp.example.com', resolver=lambda *a, **k: [])
    def test_private_exception_only_when_explicitly_listed(self):
        with self.assertRaises(egress_guard.EgressError):
            egress_guard.resolve_public('idp.internal', resolver=resolver_for('10.0.0.5'))
        os.environ['MADAR_EGRESS_ALLOW_PRIVATE_HOSTS'] = 'idp.internal'
        self.assertEqual(egress_guard.resolve_public('idp.internal', resolver=resolver_for('10.0.0.5')), ['10.0.0.5'])
        with self.assertRaises(egress_guard.EgressError):
            egress_guard.resolve_public('other.internal', resolver=resolver_for('10.0.0.5'))
    def test_open_https_rejects_non_https_and_credentials(self):
        for url in ('http://idp.example.com/','https://user:pass@idp.example.com/'):
            with self.subTest(url=url), self.assertRaises(egress_guard.EgressError):
                egress_guard.open_https(urllib.request.Request(url), resolver=resolver_for('93.184.216.34'))
    def test_open_https_pins_validated_ip_with_original_sni(self):
        seen = {}
        class FakeResponse:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *a): return False
        def fake_open(self, req, timeout=None):
            handler = [h for h in self.handlers if isinstance(h, egress_guard._PinnedHTTPSHandler)][0]
            seen['pinned'] = handler._pinned_ip
            return FakeResponse()
        with patch.object(urllib.request.OpenerDirector, 'open', fake_open):
            with egress_guard.open_https(urllib.request.Request('https://idp.example.com/token'), resolver=resolver_for('93.184.216.34')) as r:
                self.assertEqual(r.status, 200)
        self.assertEqual(seen['pinned'], '93.184.216.34')
        conn = egress_guard._PinnedHTTPSConnection('idp.example.com', '93.184.216.34', timeout=5)
        self.assertEqual(conn.host, 'idp.example.com')  # SNI/cert name stays the hostname
        self.assertEqual(conn._pinned_ip, '93.184.216.34')

if __name__ == '__main__':
    unittest.main()

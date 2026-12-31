"""Branded HTML 404 for unknown browser paths; JSON stays for API clients.

Synthetic local server only. A page path returns the Tanawul HTML page
(real HTTP 404) only when the request explicitly accepts text/html;
unknown /api/... and /static/... paths and non-HTML clients keep the
Arabic JSON error, and root/healthz/bootstrap/PWA routes are untouched.
"""
import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

os.environ.setdefault('MADAR_MFA_ENFORCEMENT', 'off')

import core
import server

BROWSER_ACCEPT = ('text/html,application/xhtml+xml,application/xml;q=0.9,'
                  'image/avif,image/webp,*/*;q=0.8')


class NotFoundTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = server.DB
        server.DB = str(Path(self.tmp.name) / 'db')
        core.bootstrap(server.DB, 'operator', 'synthetic-password')
        self.http = server.ThreadingHTTPServer(('127.0.0.1', 0),
                                               server.Handler)
        threading.Thread(target=self.http.serve_forever,
                         daemon=True).start()

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        server.DB = self.old
        self.tmp.cleanup()

    def request(self, path, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1',
                                          self.http.server_port, timeout=5)
        try:
            conn.request('GET', path, headers=headers or {})
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), \
                response.read()
        finally:
            conn.close()

    def test_unknown_page_path_returns_branded_html_404(self):
        for path in ('/no-such-page', '/a/b/c', '/no-such-page?x=1'):
            with self.subTest(path=path):
                status, headers, body = self.request(
                    path, {'Accept': BROWSER_ACCEPT})
                self.assertEqual(status, 404)
                self.assertEqual(headers['Content-Type'],
                                 'text/html; charset=utf-8')
                self.assertEqual(headers['Cache-Control'], 'no-store')
                self.assertEqual(headers['X-Content-Type-Options'],
                                 'nosniff')
                self.assertEqual(headers['X-Frame-Options'], 'DENY')
                self.assertIn("script-src 'self'",
                              headers['Content-Security-Policy'])
                self.assertEqual(headers['Vary'], 'Accept')
                html = body.decode()
                self.assertIn('lang="ar" dir="rtl"', html)
                self.assertIn('لانا', html)
                self.assertIn('/static/icons/logo-tanawul.png', html)
                self.assertIn('#e86a1c', html)
                self.assertIn('الصفحة غير موجودة', html)
                self.assertIn('Page not found', html)
                self.assertIn('href="/"', html)
                self.assertIn('العودة إلى الرئيسية', html)
                self.assertNotIn('<script', html)

    def test_unknown_api_path_stays_arabic_json(self):
        for accept in (BROWSER_ACCEPT, 'application/json'):
            with self.subTest(accept=accept):
                status, headers, body = self.request(
                    '/api/no-such-route', {'Accept': accept})
                self.assertEqual(status, 404)
                self.assertEqual(headers['Content-Type'],
                                 'application/json; charset=utf-8')
                self.assertEqual(json.loads(body), {'error': 'غير موجود'})

    def test_non_html_clients_keep_json_on_page_paths(self):
        for headers in ({'Accept': 'application/json'},
                        {'Accept': '*/*'},
                        {'Accept': 'text/html;q=0, */*;q=1'},
                        {}):
            with self.subTest(headers=headers):
                status, response_headers, body = self.request(
                    '/no-such-page', headers)
                self.assertEqual(status, 404)
                self.assertEqual(response_headers['Content-Type'],
                                 'application/json; charset=utf-8')
                self.assertEqual(json.loads(body), {'error': 'غير موجود'})

    def test_missing_static_asset_stays_json(self):
        status, headers, body = self.request(
            '/static/no-such-asset.js', {'Accept': BROWSER_ACCEPT})
        self.assertEqual(status, 404)
        self.assertEqual(headers['Content-Type'],
                         'application/json; charset=utf-8')
        self.assertEqual(json.loads(body), {'error': 'غير موجود'})

    def test_known_routes_unchanged(self):
        status, headers, body = self.request(
            '/', {'Accept': BROWSER_ACCEPT})
        self.assertEqual(status, 200)
        self.assertIn('لانا HR'.encode(), body)

        status, _, body = self.request('/healthz')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {'status': 'ok'})

        status, headers, body = self.request('/api/state/bootstrap')
        self.assertEqual(status, 401)
        self.assertEqual(headers['Content-Type'],
                         'application/json; charset=utf-8')

        for path in ('/manifest.webmanifest', '/sw.js',
                     '/static/app.css', '/static/tokens.css',
                     '/static/icons/logo-tanawul.png'):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 200)


if __name__ == '__main__':
    unittest.main()

"""Speed fixes: gzip JSON/HTML, lazy heavy bundles, lazy images, WebP photo."""
import gzip, http.client, json, os, tempfile, threading, unittest
from pathlib import Path
os.environ.setdefault('MADAR_MFA_ENFORCEMENT', 'off')
import core, server

ROOT = Path(__file__).parent

class Speed12Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.old = server.DB
        server.DB = str(Path(self.tmp.name) / 's.db')
        core.bootstrap(server.DB, 'speed-admin', 'synthetic-password-only')
        with core.connect(server.DB) as c:
            a = c.execute('SELECT * FROM users').fetchone()
            for i in range(30):
                core.add_employee(c, a, {'number': f'S{i}', 'name': f'موظف تجريبي {i}',
                                         'department': 'اختبار', 'base': 500000, 'balance': 21})
        self.http = server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
    def tearDown(self):
        self.http.shutdown(); self.http.server_close(); self.thread.join()
        server.DB = self.old; self.tmp.cleanup()
    def request(self, path, data=None, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.http.server_port, timeout=10)
        conn.request('POST' if data is not None else 'GET', path,
                     json.dumps(data) if data is not None else None,
                     {**(headers or {}), **({'Content-Type': 'application/json'} if data is not None else {})})
        r = conn.getresponse(); body = r.read(); conn.close()
        return r.status, dict(r.getheaders()), body
    def test_large_json_and_index_gzip_small_plain(self):
        _, h, _ = self.request('/api/login', {'username': 'speed-admin', 'password': 'synthetic-password-only'})
        cookie = h['Set-Cookie'].split(';')[0]
        status, h, body = self.request('/api/state/bootstrap', headers={'Cookie': cookie, 'Accept-Encoding': 'gzip'})
        self.assertEqual(status, 200); self.assertEqual(h.get('Content-Encoding'), 'gzip')
        self.assertEqual(h.get('Vary'), 'Accept-Encoding')
        self.assertIn('csrf', json.loads(gzip.decompress(body)))
        status, h, body = self.request('/healthz', headers={'Accept-Encoding': 'gzip'})
        self.assertEqual(status, 200); self.assertNotIn('Content-Encoding', h)
        status, h, body = self.request('/', headers={'Accept-Encoding': 'gzip'})
        self.assertEqual(status, 200); self.assertEqual(h.get('Content-Encoding'), 'gzip')
        self.assertIn('لانا HR', gzip.decompress(body).decode())
        status, h, body = self.request('/api/state/bootstrap', headers={'Cookie': cookie, 'Accept-Encoding': 'gzip;q=0'})
        self.assertNotIn('Content-Encoding', h); self.assertIn('csrf', json.loads(body))
    def test_initial_payload_excludes_heavy_bundles(self):
        index = (ROOT / 'index.html').read_text()
        for heavy in ('i18n-1.js', 'i18n-2.js', 'i18n-3.js', 'help-bot.js', 'employee-form.js'):
            self.assertNotIn(f'<script src="/static/{heavy}', index)
            self.assertNotIn(f'<script src="static/{heavy}', index)
        ui = (ROOT / 'static/ui.js').read_text()
        for marker in ('ensureI18n', 'ensureHelpBot', 'ensureEmployeeForm', 'loading="lazy"'):
            self.assertIn(marker, ui)
        sw = (ROOT / 'static/sw.js').read_text()
        self.assertNotIn('"/static/help-bot.js"', sw)
        self.assertNotIn('"/static/employee-form.js"', sw)
    def test_webp_photo_and_debounce_skeleton(self):
        form = (ROOT / 'static/employee-form.js').read_text()
        self.assertIn('toDataURL("image/webp"', form)
        ui = (ROOT / 'static/ui.js').read_text()
        self.assertIn('function skeleton()', ui)
        self.assertIn('}, 260);', ui)   # global search debounce
        self.assertIn('}, 220);', ui)   # directory/grid debounce

if __name__ == '__main__':
    unittest.main()

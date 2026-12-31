import os
import json, tempfile, threading, unittest, urllib.request, urllib.error
from pathlib import Path
import core, server
os.environ.setdefault('MADAR_MFA_ENFORCEMENT','off')  # RC56: legacy HTTP fixtures; enforcement covered in test_rc56_security.py

class ReleaseHardeningTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.old=(server.DB,server.SECURE)
        server.DB=str(Path(self.tmp.name)/'test.db');server.SECURE=True
        core.bootstrap(server.DB,'test-admin','test-password-123')
        self.http=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start()
        self.url=f'http://127.0.0.1:{self.http.server_port}'
    def tearDown(self):
        self.http.shutdown();self.http.server_close();server.DB,server.SECURE=self.old;self.tmp.cleanup()
    def test_headers_on_html_and_api(self):
        for path in ('/','/healthz'):
            with urllib.request.urlopen(self.url+path) as r:
                self.assertIn("frame-ancestors 'none'",r.headers['Content-Security-Policy'])
                self.assertEqual(r.headers['Referrer-Policy'],'no-referrer')
                self.assertEqual(r.headers['Strict-Transport-Security'],'max-age=31536000')
    def test_error_headers(self):
        with self.assertRaises(urllib.error.HTTPError) as e:urllib.request.urlopen(self.url+'/api/state')
        self.assertEqual(e.exception.code,401)
        self.assertIn("object-src 'none'",e.exception.headers['Content-Security-Policy'])
    def test_secure_logout_cookie(self):
        def post(path,data,headers={}):
            return urllib.request.urlopen(urllib.request.Request(self.url+path,data=json.dumps(data).encode(),headers={'Content-Type':'application/json',**headers}))
        with post('/api/login',{'username':'test-admin','password':'test-password-123'}) as r:
            cookie=r.headers['Set-Cookie'];self.assertIn('; Secure',cookie)
        cookie=cookie.split(';')[0]
        with urllib.request.urlopen(urllib.request.Request(self.url+'/api/state',headers={'Cookie':cookie})) as r:csrf=json.load(r)['csrf']
        with post('/api/logout',{}, {'Cookie':cookie,'X-CSRF-Token':csrf}) as r:
            self.assertIn('; Secure',r.headers['Set-Cookie']);self.assertIn('Max-Age=0',r.headers['Set-Cookie'])

import os
import ast, http.client, json, tempfile, threading, unittest
from pathlib import Path
import core, server
os.environ.setdefault('MADAR_MFA_ENFORCEMENT','off')  # RC56: legacy HTTP fixtures; enforcement covered in test_rc56_security.py

class StaticSecurityTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.old=server.DB;server.DB=str(Path(self.tmp.name)/'db')
        core.bootstrap(server.DB,'operator','synthetic-password')
        self.http=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        threading.Thread(target=self.http.serve_forever,daemon=True).start()
    def tearDown(self):self.http.shutdown();self.http.server_close();server.DB=self.old;self.tmp.cleanup()
    def request(self,path,method='GET',body=None,headers=None):
        c=http.client.HTTPConnection('127.0.0.1',self.http.server_port,timeout=5)
        try:
            c.request(method,path,body,headers or {});r=c.getresponse();return r.status,dict(r.getheaders()),r.read()
        finally:c.close()
    def test_external_assets_strict_script_policy_and_allowlist(self):
        for path,mime in [('/static/app.js','text/javascript'),('/static/app.css','text/css')]:
            status,h,b=self.request(path);self.assertEqual(status,200);self.assertTrue(h['Content-Type'].startswith(mime))
            policy=h['Content-Security-Policy'].split('script-src ')[1].split(';')[0]
            self.assertEqual(policy,"'self'");self.assertEqual(h['X-Content-Type-Options'],'nosniff');self.assertTrue(b)
        for path in ('/static/../server.py','/static/no.js','/static/%2e%2e/server.py'):
            self.assertEqual(self.request(path)[0],404,path)
        # Cache-busting query strings serve the same allowlisted asset.
        self.assertEqual(self.request('/static/app.js?x=1')[0],200)
        html=self.request('/')[2].decode();self.assertNotIn('<script>',html)
        self.assertIn('src="/static/app.js?',html)
    def test_all_mutation_routes_reject_missing_csrf(self):
        status,h,_=self.request('/api/login','POST',json.dumps({'username':'operator','password':'synthetic-password'}),{'Content-Type':'application/json'})
        self.assertEqual(status,200);cookie=h['Set-Cookie'].split(';')[0]
        # Enumerate the actual dispatch dictionary, including comprehensions.
        tree=ast.parse(Path(server.__file__).read_text())
        node=next(n for n in ast.walk(tree) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='fn' for t in n.targets))
        routes=eval(compile(ast.Expression(node.value.func.value),'<dispatch>','eval'),vars(server))
        self.assertGreater(len(routes),100)
        for path in routes:
            with self.subTest(path=path):
                self.assertEqual(self.request(path,'POST','{}',{'Content-Type':'application/json','Cookie':cookie})[0],403)
    def test_security_headers_on_every_response_and_no_cors(self):
        for path in ('/','/static/app.js','/healthz','/missing'):
            status,h,_=self.request(path)
            self.assertEqual(h.get('X-Frame-Options'),'DENY',path)
            self.assertEqual(h.get('Cross-Origin-Opener-Policy'),'same-origin',path)
            self.assertEqual(h.get('Cross-Origin-Resource-Policy'),'same-origin',path)
            self.assertEqual(h.get('Referrer-Policy'),'no-referrer',path)
            self.assertNotIn('Access-Control-Allow-Origin',h,path)
    def test_ambiguous_framing_rejected(self):
        c=http.client.HTTPConnection('127.0.0.1',self.http.server_port,timeout=5)
        try:
            c.putrequest('POST','/api/login');c.putheader('Content-Type','application/json');c.putheader('Content-Length','2');c.putheader('Content-Length','5');c.endheaders(b'{}')
            r=c.getresponse();self.assertEqual(r.status,400);r.read()
        finally:c.close()

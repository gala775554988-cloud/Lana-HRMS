"""RC55 HTTP boundaries: existing session/CSRF, private data and public asset cache."""
import os
import gzip,http.client,json,tempfile,threading,unittest
from pathlib import Path
import core,server
os.environ.setdefault('MADAR_MFA_ENFORCEMENT','off')  # RC56: legacy HTTP fixtures; enforcement covered in test_rc56_security.py

class WorkspaceHTTPTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.old=server.DB;self.path=str(Path(self.tmp.name)/'ui.db');server.DB=self.path
        core.bootstrap(server.DB,'ui-admin','synthetic-password-only')
        with core.connect(server.DB) as c:
            a=c.execute('SELECT * FROM users').fetchone();self.eid=core.add_employee(c,a,{'number':'UI-001','name':'Synthetic only','department':'Test','base':123400,'balance':21})
        self.http=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler);self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start()
        self.connection=http.client.HTTPConnection('127.0.0.1',self.http.server_port,timeout=10)
    def tearDown(self):
        self.connection.close();self.http.shutdown();self.http.server_close();self.thread.join();server.DB=self.old;self.tmp.cleanup()
    def request(self,path,data=None,headers=None):
        self.connection.request('GET' if data is None else 'POST',path,None if data is None else json.dumps(data),{**(headers or {}),**({'Content-Type':'application/json'} if data is not None else {})})
        r=self.connection.getresponse();return r.status,dict(r.getheaders()),r.read()
    def login(self):
        status,headers,_=self.request('/api/login',{'username':'ui-admin','password':'synthetic-password-only'});self.assertEqual(status,200)
        auth={'Cookie':headers['Set-Cookie'].split(';')[0]};status,_,body=self.request('/api/state',headers=auth);self.assertEqual(status,200);auth['X-CSRF-Token']=json.loads(body)['csrf'];return auth
    def test_profiles_and_preferences_require_session_and_csrf(self):
        self.assertEqual(self.request('/api/ui/profile',{'id':self.eid})[0],401)
        auth=self.login();self.assertEqual(self.request('/api/ui/profile',{'id':self.eid},{'Cookie':auth['Cookie']})[0],403)
        status,headers,body=self.request('/api/ui/profile',{'id':self.eid},auth);self.assertEqual(status,200);self.assertEqual(headers['Cache-Control'],'no-store');self.assertNotIn('Content-Encoding',headers);self.assertEqual(json.loads(body)['id']['employee']['name'],'Synthetic only')
        self.assertEqual(self.request('/api/ui/preferences',{'revision':0,'patch':{'locale':'en'}},auth)[0],200)
    def test_public_source_negotiation_and_private_no_store(self):
        status,h,compressed=self.request('/static/ui.js',headers={'Accept-Encoding':'gzip'});self.assertEqual(status,200);self.assertEqual(h['Content-Encoding'],'gzip');self.assertIn(b'MadarUI',gzip.decompress(compressed));self.assertEqual(h['Vary'],'Accept-Encoding')
        status,_,body=self.request('/static/ui.js',headers={'If-None-Match':h['ETag']});self.assertEqual(status,304);self.assertEqual(body,b'')
        status,h,body=self.request('/static/ui.js',headers={'Accept-Encoding':'gzip;q=0,*;q=1'});self.assertEqual(status,200);self.assertNotIn('Content-Encoding',h);self.assertIn(b'MadarUI',body)
        status,h,_=self.request('/api/ui/public-brand?workspace=not-published');self.assertEqual(status,200);self.assertEqual(h['Cache-Control'],'no-store')
    def test_export_projection_is_server_enforced(self):
        auth=self.login();status,h,body=self.request('/api/ui/export',{'resource':'employees','columns':['name','base']},auth);self.assertEqual(status,200);self.assertTrue(body.startswith(b'PK'));self.assertEqual(h['Cache-Control'],'no-store');self.assertEqual(h['X-Content-Type-Options'],'nosniff')
        self.assertEqual(self.request('/api/ui/export',{'resource':'users'},auth)[0],400)

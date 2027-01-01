import http.client, json, tempfile, threading, unittest
from pathlib import Path
from http.server import BaseHTTPRequestHandler
import core, server
from runtime import BoundedHTTPServer

class RuntimeTest(unittest.TestCase):
    def test_capacity_is_bounded_and_recovers(self):
        entered=threading.Event();release=threading.Event()
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                entered.set();release.wait(4);self.send_response(200);self.end_headers()
            def log_message(self,*args):pass
        httpd=BoundedHTTPServer(('127.0.0.1',0),Handler,max_connections=1)
        threading.Thread(target=httpd.serve_forever,daemon=True).start()
        first=http.client.HTTPConnection('127.0.0.1',httpd.server_port,timeout=5)
        second=http.client.HTTPConnection('127.0.0.1',httpd.server_port,timeout=5)
        try:
            first.request('GET','/');self.assertTrue(entered.wait(2))
            second.request('GET','/');r=second.getresponse();self.assertEqual(r.status,503);self.assertEqual(r.getheader('Retry-After'),'1');r.read()
            release.set();self.assertEqual(first.getresponse().status,200)
        finally:release.set();first.close();second.close();httpd.shutdown();httpd.server_close()
    def test_migration_preserves_history_and_readiness(self):
        with tempfile.TemporaryDirectory() as tmp:
            old=server.DB;server.DB=str(Path(tmp)/'db');core.initialize(server.DB)
            httpd=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
            threading.Thread(target=httpd.serve_forever,daemon=True).start()
            conn=http.client.HTTPConnection('127.0.0.1',httpd.server_port)
            try:
                conn.request('GET','/readyz');r=conn.getresponse();self.assertEqual(r.status,200);r.read()  # schema ready even before first user (scale review)
                core.bootstrap(server.DB,'operator','synthetic-password')
                with core.connect(server.DB) as c:
                    u=c.execute('SELECT * FROM users').fetchone();core.audit(c,u,'test.history',{'keep':True})
                core.initialize(server.DB);core.initialize(server.DB)
                with core.connect(server.DB) as c:
                    self.assertEqual(c.execute('PRAGMA journal_mode').fetchone()[0],'wal')
                    versions=[r[0] for r in c.execute('SELECT version FROM schema_migrations ORDER BY version')]
                    import migrations;self.assertEqual(versions,[49,50,51,52,54,55,56,57,58,59,60,61,62,migrations.CURRENT_VERSION])
                    self.assertEqual(c.execute('SELECT event FROM audit').fetchone()[0],'test.history')
                    self.assertEqual(c.execute('PRAGMA foreign_key_check').fetchall(),[])
                conn.request('GET','/readyz');r=conn.getresponse();self.assertEqual(r.status,200);r.read()
            finally:conn.close();httpd.shutdown();httpd.server_close();server.DB=old

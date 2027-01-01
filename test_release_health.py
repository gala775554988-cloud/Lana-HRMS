import os
import unittest,tempfile,threading,urllib.request,urllib.error,json
from pathlib import Path
import core,server
os.environ.setdefault('MADAR_MFA_ENFORCEMENT','off')  # RC56: legacy HTTP fixtures; enforcement covered in test_rc56_security.py
class HealthTest(unittest.TestCase):
 def test_health(self):
    with tempfile.TemporaryDirectory() as t:
        old=server.DB;server.DB=str(Path(t)/'db');core.initialize(server.DB)
        http=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler);thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{http.server_port}/healthz',timeout=5) as r:self.assertEqual(json.load(r),{'status':'ok'})
            with urllib.request.urlopen(f'http://127.0.0.1:{http.server_port}/',timeout=5) as r:self.assertIn('لانا HR'.encode(),r.read())
            with self.assertRaises(urllib.error.HTTPError) as e:urllib.request.urlopen(f'http://127.0.0.1:{http.server_port}/api/state',timeout=5)
            self.assertEqual(e.exception.code,401)
        finally:http.shutdown();http.server_close();server.DB=old

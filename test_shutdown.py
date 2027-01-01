import os, socket, subprocess, sys, tempfile, time, unittest, urllib.request
from pathlib import Path
import core, automation

class ShutdownTest(unittest.TestCase):
    def wait_until(self,check):
        limit=time.monotonic()+5
        while time.monotonic()<limit:
            try:
                if check():return
            except (OSError,core.Error):pass
            time.sleep(.03)
        self.fail('Synthetic service did not become ready')
    def stop(self,process):
        if process.poll() is None:
            process.kill();process.wait(timeout=5)
    def test_http_sigterm_drains_and_exits_successfully(self):
        with tempfile.TemporaryDirectory() as tmp:
            with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
            env={**os.environ,'MADAR_DB':str(Path(tmp)/'db'),'MADAR_SECURE_COOKIE':'0'}
            process=subprocess.Popen([sys.executable,'server.py','--port',str(port)],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                def ready():
                    with urllib.request.urlopen(f'http://127.0.0.1:{port}/healthz',timeout=1) as r:return r.status==200
                self.wait_until(ready);process.terminate();self.assertEqual(process.wait(timeout=5),0)
            finally:self.stop(process)
    def test_worker_sigterm_releases_lease_without_waiting_a_minute(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'db';core.initialize(path)
            process=subprocess.Popen([sys.executable,'server.py','--automation-worker'],env={**os.environ,'MADAR_DB':str(path)},stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                def locked():
                    try:
                        with automation.worker_lock(path):return False
                    except core.Error:return True
                self.wait_until(locked);process.terminate();self.assertEqual(process.wait(timeout=5),0)
                with automation.worker_lock(path):pass
            finally:self.stop(process)
    def test_sigterm_finishes_an_inflight_response(self):
        import concurrent.futures
        with tempfile.TemporaryDirectory() as tmp:
            with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
            marker=Path(tmp)/'started'
            code='''from http.server import BaseHTTPRequestHandler
from pathlib import Path
import os,time,runtime
class Handler(BaseHTTPRequestHandler):
 def do_GET(self):
  if self.path!='/healthz':
   Path(os.environ['PROBE_MARKER']).write_text('started');time.sleep(.8)
  self.send_response(200);self.end_headers();self.wfile.write(b'completed')
 def log_message(self,*args):pass
runtime.serve(('127.0.0.1',int(os.environ['PROBE_PORT'])),Handler)
'''
            process=subprocess.Popen([sys.executable,'-c',code],env={**os.environ,'PROBE_PORT':str(port),'PROBE_MARKER':str(marker)},stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                def fetch(path):
                    with urllib.request.urlopen(f'http://127.0.0.1:{port}'+path,timeout=3) as r:return r.read()
                self.wait_until(lambda:fetch('/healthz'))
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    response=pool.submit(fetch,'/work');self.wait_until(marker.exists);process.terminate()
                    self.assertEqual(response.result(timeout=4),b'completed');self.assertEqual(process.wait(timeout=5),0)
            finally:self.stop(process)

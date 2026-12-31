"""Bounded internal HTTP origin, intended behind a TLS reverse proxy.
One application process per local SQLite volume; capacity is explicit, not elastic.
"""
import os, threading, signal
from http.server import ThreadingHTTPServer

class BoundedHTTPServer(ThreadingHTTPServer):
    request_queue_size=128
    daemon_threads=False
    def __init__(self,address,handler,*,max_connections=None):
        limit=max_connections if max_connections is not None else int(os.environ.get('MADAR_MAX_CONNECTIONS','32'))
        if not 1<=limit<=256:raise ValueError('MADAR_MAX_CONNECTIONS must be 1..256')
        self.slots=threading.BoundedSemaphore(limit)
        super().__init__(address,handler)
    def handle_error(self,request,client_address):
        # Never emit default traceback/client addresses or SQL/DSN details.
        import json
        print(json.dumps({'event':'http_handler_error','status':'failed'}),flush=True)
    def process_request(self,request,address):
        if not self.slots.acquire(blocking=False):
            try:
                request.settimeout(1)
                request.sendall(b'HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\nRetry-After: 1\r\nConnection: close\r\n\r\n')
            except OSError:pass
            finally:self.shutdown_request(request)
            return
        try:super().process_request(request,address)
        except BaseException:
            self.slots.release();raise
    def process_request_thread(self,request,address):
        try:super().process_request_thread(request,address)
        finally:self.slots.release()

def serve(address,handler):
    """Stop accepting on SIGTERM and drain bounded in-flight requests."""
    with BoundedHTTPServer(address,handler) as http:
        previous=signal.signal(signal.SIGTERM,lambda *_:threading.Thread(target=http.shutdown,daemon=True).start())
        try:http.serve_forever()
        except KeyboardInterrupt:pass
        finally:signal.signal(signal.SIGTERM,previous)

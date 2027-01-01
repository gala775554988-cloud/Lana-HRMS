import os
import base64, http.client, json, threading, unittest
import core, server, flexible
import test_flexible_files as fixture
os.environ.setdefault('MADAR_MFA_ENFORCEMENT','off')  # RC56: legacy HTTP fixtures; enforcement covered in test_rc56_security.py

class FlexibleFileHTTPTest(unittest.TestCase):
    def setUp(self):
        fixture.FlexibleFilesTest.setUp(self)
        fixture.FlexibleFilesTest.setup_form(self)
        # Synthetic fixture accounts are past first-login password change.
        self.c.execute('UPDATE users SET must_change_password=0')
        self.c.commit();self.old=server.DB
        server.DB=self.c.execute('PRAGMA database_list').fetchone()[2]
        self.http=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        threading.Thread(target=self.http.serve_forever,daemon=True).start()
    def tearDown(self):
        self.http.shutdown();self.http.server_close();server.DB=self.old
        fixture.FlexibleFilesTest.tearDown(self)
    def request(self,path,data=None,headers=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.http.server_port,timeout=5)
        try:
            conn.request('GET' if data is None else 'POST',path,None if data is None else json.dumps(data),{'Content-Type':'application/json',**(headers or {})})
            r=conn.getresponse();return r.status,dict(r.getheaders()),r.read()
        finally:conn.close()
    def login(self,name):
        status,h,_=self.request('/api/login',{'username':name,'password':'very-long-password'});self.assertEqual(status,200)
        headers={'Cookie':h['Set-Cookie'].split(';')[0]};status,_,b=self.request('/api/state',headers=headers);self.assertEqual(status,200)
        return {**headers,'X-CSRF-Token':json.loads(b)['csrf']}
    def test_file_above_old_body_limit_download_scope_and_state_privacy(self):
        owner=self.login('user0');hr=self.login('user2');other=self.login('user1');fin=self.login('user3')
        pdf=b'%PDF-1.4\n'+b'x'*80000+b'\n%%EOF'
        data={'form_id':self.f,'version':1,'answers':{'person':self.e[1],'file':{'filename':'evidence.pdf','content':base64.b64encode(pdf).decode()}}}
        status,_,body=self.request('/api/forms/submit',data,owner);self.assertEqual(status,200);rid=json.loads(body)['id']
        status,_,body=self.request('/api/state',headers=owner);state=json.loads(body)
        file=state['flex_requests'][0]['answers']['file'];self.assertNotIn('content',file)
        self.assertNotIn(data['answers']['file']['content'].encode(),body)
        path='/api/flex-attachments/download/'+str(file['id'])
        self.assertEqual(self.request(path)[0],401)
        for u in (other,fin):self.assertEqual(self.request(path,headers=u)[0],404)
        for u in (owner,hr):
            status,headers,body=self.request(path,headers=u);self.assertEqual(status,200);self.assertEqual(body,pdf)
            self.assertEqual(headers['Content-Type'],'application/octet-stream');self.assertIn('attachment;',headers['Content-Disposition'])
            self.assertEqual(headers['Cache-Control'],'no-store');self.assertEqual(headers['X-Content-Type-Options'],'nosniff')
        self.assertEqual(self.request('/api/forms/decide',{'id':rid,'stage':1,'decision':'approved'},hr)[0],200)
        self.assertEqual(self.request(path,headers=fin)[0],200)
    def test_audited_download_serializes_competing_writer_and_commits_before_response(self):
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch
        import sqlite3
        owner=self.login('user0');pdf=b'%PDF-1.4\nSynthetic concurrent download\n%%EOF'
        status,_,body=self.request('/api/forms/submit',{'form_id':self.f,'version':1,'answers':{'person':self.e[1],'file':{'filename':'fixture.pdf','content':base64.b64encode(pdf).decode()}}},owner)
        self.assertEqual(status,200);rid=json.loads(body)['id']
        aid=self.c.execute('SELECT id FROM flex_attachments WHERE request_id=?',(rid,)).fetchone()[0]
        entered=threading.Event();release=threading.Event();original=flexible.download
        def paused(c,u,i):
            entered.set()
            if not release.wait(5):raise AssertionError('Download fixture was not released')
            return original(c,u,i)
        blocked=False
        with patch.object(flexible,'download',side_effect=paused),ThreadPoolExecutor(max_workers=1) as pool:
            pending=pool.submit(self.request,'/api/flex-attachments/download/'+str(aid),headers=owner)
            try:
                self.assertTrue(entered.wait(5))
                with sqlite3.connect(server.DB,timeout=0) as other:
                    try:
                        other.execute("UPDATE organizations SET name='Synthetic competing write'");other.commit()
                    except sqlite3.OperationalError as error:
                        if error.sqlite_errorcode!=sqlite3.SQLITE_BUSY:raise
                        blocked=True
            finally:release.set()
            status,_,body=pending.result(timeout=5)
        self.assertEqual(status,200);self.assertEqual(body,pdf);self.assertTrue(blocked)
        self.assertEqual(self.c.execute("SELECT count(*) FROM audit WHERE event='flex.attachment.accessed'").fetchone()[0],1)

    def test_failed_audit_commit_never_returns_attachment_bytes(self):
        owner=self.login('user0');pdf=b'%PDF-1.4\nSynthetic audit durability\n%%EOF'
        status,_,body=self.request('/api/forms/submit',{'form_id':self.f,'version':1,'answers':{'person':self.e[1],'file':{'filename':'fixture.pdf','content':base64.b64encode(pdf).decode()}}},owner)
        self.assertEqual(status,200);rid=json.loads(body)['id']
        aid=self.c.execute('SELECT id FROM flex_attachments WHERE request_id=?',(rid,)).fetchone()[0]
        # A real deferred constraint fails at COMMIT, after the audit INSERT.
        self.c.executescript("""CREATE TABLE audit_commit_probe(ref INTEGER REFERENCES audit(id) DEFERRABLE INITIALLY DEFERRED);
          CREATE TRIGGER fail_download_audit AFTER INSERT ON audit WHEN NEW.event='flex.attachment.accessed'
          BEGIN INSERT INTO audit_commit_probe VALUES(-999); END;""")
        status,_,body=self.request('/api/flex-attachments/download/'+str(aid),headers=owner)
        self.assertEqual(status,503);self.assertNotIn(pdf,body)
        self.assertEqual(self.c.execute("SELECT count(*) FROM audit WHERE event='flex.attachment.accessed'").fetchone()[0],0)

    def test_validation_failure_does_not_create_request(self):
        owner=self.login('user0')
        status,_,_=self.request('/api/forms/submit',{'form_id':self.f,'version':1,'answers':{'person':True,'file':{'filename':'fake.pdf','content':'bm90cGRm'}}},owner)
        self.assertEqual(status,400);self.assertEqual(self.c.execute('SELECT count(*) FROM flex_requests').fetchone()[0],0)

import os
import hashlib, http.client, json, os, tempfile, threading, time, unittest
from pathlib import Path
from unittest.mock import patch
from cryptography.fernet import Fernet
import core, server, workforce, security, mfa
os.environ.setdefault('MADAR_MFA_ENFORCEMENT','off')  # RC56: legacy HTTP fixtures; enforcement covered in test_rc56_security.py

class SessionLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db';self.old=(server.DB,server.SECURE)
        server.DB=str(self.path);server.SECURE=True
        self.env=patch.dict(os.environ,{'MADAR_MFA_KEY':Fernet.generate_key().decode()});self.env.start()
        core.bootstrap(self.path,'admin','synthetic-password')
        with core.connect(self.path) as c:
            self.admin=c.execute('SELECT * FROM users').fetchone()
            self.employee=core.add_employee(c,self.admin,{'number':'SYNTHETIC','name':'Synthetic staff','department':'Test','base':100})
            for role in ('hr','finance','employee','admin'):
                core.add_user(c,self.admin,{'username':'linked-'+role,'password':'synthetic-password','role':role,'employee':self.employee})
            # Fixture users already completed first-login password change.
            c.execute("UPDATE users SET must_change_password=0 WHERE username LIKE 'linked-%'")
        self.http=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        threading.Thread(target=self.http.serve_forever,daemon=True).start()
    def tearDown(self):
        self.http.shutdown();self.http.server_close();server.DB,server.SECURE=self.old;self.env.stop();self.tmp.cleanup()
    def request(self,path,data=None,headers=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.http.server_port,timeout=5)
        try:
            conn.request('GET' if data is None else 'POST',path,None if data is None else json.dumps(data),{'Content-Type':'application/json',**(headers or {})})
            r=conn.getresponse();return r.status,json.loads(r.read()),dict(r.getheaders())
        finally:conn.close()
    def login(self,name='admin',password='synthetic-password',code=None):
        status,_,headers=self.request('/api/login',{'username':name,'password':password,'code':code});self.assertEqual(status,200)
        cookie=headers['Set-Cookie'].split(';')[0];status,state,_=self.request('/api/state',headers={'Cookie':cookie});self.assertEqual(status,200)
        return {'Cookie':cookie,'X-CSRF-Token':state['csrf']},state
    def rotated(self,old,headers):
        cookie=headers.get('Set-Cookie');self.assertIsNotNone(cookie);self.assertNotEqual(cookie.split(';')[0],old['Cookie'])
        self.assertIn('; Secure',cookie);self.assertIn('HttpOnly',cookie);self.assertIn('SameSite=Strict',cookie)
        result={'Cookie':cookie.split(';')[0]};status,state,_=self.request('/api/state',headers=result);self.assertEqual(status,200)
        self.assertNotEqual(state['csrf'],old['X-CSRF-Token']);result['X-CSRF-Token']=state['csrf'];return result,state
    def enroll(self):
        with core.connect(self.path) as c:
            secret=mfa.start(c,self.admin,{'password':'synthetic-password'})['secret']
            return mfa.confirm(c,self.admin,{'password':'synthetic-password','code':mfa.totp(secret,int(time.time())//30)})['codes']
    def test_old_cookie_revoked_after_password_change(self):
        actor,_=self.login();other,_=self.login()
        status,_,headers=self.request('/api/account/password',{'password':'synthetic-password','new_password':'new-synthetic-password'},actor);self.assertEqual(status,200)
        self.assertEqual(self.request('/api/state',headers=actor)[0],401)
        self.assertEqual(self.request('/api/state',headers=other)[0],401)
        fresh,_=self.rotated(actor,headers)
        self.assertEqual(self.request('/api/portal/contact',{}, {'Cookie':fresh['Cookie'],'X-CSRF-Token':actor['X-CSRF-Token']})[0],403)
        self.assertEqual(self.request('/api/logout',{},fresh)[0],200)
    def test_archived_linked_hr_login_rejected(self):
        with core.connect(self.path) as c:workforce.archive(c,self.admin,{'id':self.employee,'active':False,'reason':'synthetic offboarding'})
        self.assertEqual(self.request('/api/login',{'username':'linked-hr','password':'synthetic-password'})[0],401)
    def test_archive_revokes_all_linked_roles_and_restore_never_restores_sessions(self):
        actors={role:self.login('linked-'+role)[0] for role in ('hr','finance','employee','admin')}
        independent,_=self.login()
        with core.connect(self.path) as c:workforce.archive(c,self.admin,{'id':self.employee,'active':False,'reason':'synthetic offboarding'})
        for role,actor in actors.items():
            self.assertEqual(self.request('/api/state',headers=actor)[0],401,role)
            self.assertEqual(self.request('/api/login',{'username':'linked-'+role,'password':'synthetic-password'})[0],401,role)
        self.assertEqual(self.request('/api/state',headers=independent)[0],200)
        with core.connect(self.path) as c:workforce.archive(c,self.admin,{'id':self.employee,'active':True,'reason':'synthetic restore'})
        for actor in actors.values():self.assertEqual(self.request('/api/state',headers=actor)[0],401)
        self.login('linked-hr')
    def test_inactive_link_without_explicit_session_deletion_fails_closed(self):
        actor,_=self.login('linked-finance')
        with core.connect(self.path) as c:c.execute('UPDATE employees SET active=0 WHERE id=?',(self.employee,))
        self.assertEqual(self.request('/api/state',headers=actor)[0],401)
    def test_rotation_preserves_original_absolute_expiry_and_start(self):
        actor,_=self.login();token=hashlib.sha256(actor['Cookie'].split('=',1)[1].encode()).hexdigest()
        with core.connect(self.path) as c:
            created=int(time.time())-1200;expires=int(time.time())+300
            c.execute('UPDATE sessions SET expires=? WHERE token=?',(expires,token));c.execute('UPDATE security_sessions SET created=? WHERE token=?',(created,token))
        status,_,headers=self.request('/api/account/password',{'password':'synthetic-password','new_password':'new-synthetic-password'},actor);self.assertEqual(status,200)
        self.rotated(actor,headers)
        with core.connect(self.path) as c:
            r=c.execute('SELECT s.expires,m.created FROM sessions s JOIN security_sessions m ON m.token=s.token').fetchone()
            self.assertEqual(tuple(r),(expires,created));self.assertEqual(c.execute("SELECT count(*) FROM pg_constraint WHERE contype='f' AND NOT convalidated").fetchone()[0],0) if hasattr(c,'raw') else self.assertEqual(c.execute('PRAGMA foreign_key_check').fetchall(),[])
    def test_confirm_enable_rotates_and_recovery_codes_are_not_in_state(self):
        actor,_=self.login();other,_=self.login()
        status,data,headers=self.request('/api/account/mfa/start',{'password':'synthetic-password'},actor);self.assertEqual(status,200);self.assertNotIn('Set-Cookie',headers)
        status,data,headers=self.request('/api/account/mfa/confirm',{'password':'synthetic-password','code':mfa.totp(data['result']['secret'],int(time.time())//30)},actor);self.assertEqual(status,200)
        fresh,state=self.rotated(actor,headers);self.assertTrue(state['account_security']['enabled'])
        for old in (actor,other):self.assertEqual(self.request('/api/state',headers=old)[0],401)
        self.assertNotIn('codes',state['account_security']);self.assertNotIn('secret',state['account_security']);self.assertEqual(len(data['result']['codes']),8)
    def test_recovery_rotation_revokes_other_sessions_and_current_old_cookie(self):
        codes=self.enroll();actor,_=self.login(code=codes[0]);other,_=self.login(code=codes[1])
        status,data,headers=self.request('/api/account/mfa/recovery',{'password':'synthetic-password','code':codes[2]},actor);self.assertEqual(status,200)
        self.rotated(actor,headers)
        for old in (actor,other):self.assertEqual(self.request('/api/state',headers=old)[0],401)
        self.assertEqual(self.request('/api/login',{'username':'admin','password':'synthetic-password','code':codes[3]})[0],401)
        self.login(code=data['result']['codes'][0])
    def test_disable_rotates_session(self):
        codes=self.enroll();actor,_=self.login(code=codes[0])
        status,_,headers=self.request('/api/account/mfa/disable',{'password':'synthetic-password','code':codes[1]},actor);self.assertEqual(status,200)
        self.assertEqual(self.request('/api/state',headers=actor)[0],401);_,state=self.rotated(actor,headers);self.assertFalse(state['account_security']['enabled'])
    def test_failed_sensitive_action_preserves_current_session(self):
        actor,_=self.login();status,_,headers=self.request('/api/account/password',{'password':'wrong','new_password':'new-synthetic-password'},actor)
        self.assertEqual(status,400);self.assertNotIn('Set-Cookie',headers);self.assertEqual(self.request('/api/state',headers=actor)[0],200)
    def test_self_sessions_do_not_expose_other_users_or_session_secrets(self):
        actor,_=self.login();other,_=self.login();staff,_=self.login('linked-employee')
        state=self.request('/api/state',headers=actor)[1];rows=state['account_security']['sessions'];self.assertEqual(len(rows),2);self.assertEqual(sum(r['current'] for r in rows),1)
        for r in rows:self.assertEqual(set(r),{'id','created','expires','current'})
        self.assertEqual(len(self.request('/api/state',headers=staff)[1]['account_security']['sessions']),1)
    def test_self_revoke_specific_session_and_rotate_current(self):
        actor,_=self.login();other,other_state=self.login();third,_=self.login()
        target=next(r['id'] for r in other_state['account_security']['sessions'] if r['current'])
        status,_,headers=self.request('/api/account/sessions/revoke',{'password':'synthetic-password','id':target},actor);self.assertEqual(status,200)
        self.rotated(actor,headers);self.assertEqual(self.request('/api/state',headers=other)[0],401);self.assertEqual(self.request('/api/state',headers=third)[0],200)
        self.assertEqual(self.request('/api/state',headers=actor)[0],401)
    def test_self_revoke_all_others(self):
        actor,_=self.login();others=[self.login()[0] for _ in range(2)]
        status,_,headers=self.request('/api/account/sessions/revoke',{'password':'synthetic-password','all_others':True},actor);self.assertEqual(status,200)
        _,state=self.rotated(actor,headers);self.assertEqual(len(state['account_security']['sessions']),1)
        for old in others:self.assertEqual(self.request('/api/state',headers=old)[0],401)
    def test_self_revoke_rejects_other_user_and_current_and_missing_csrf(self):
        actor,state=self.login();staff,staff_state=self.login('linked-employee')
        target=staff_state['account_security']['sessions'][0]['id'];current=next(r['id'] for r in state['account_security']['sessions'] if r['current'])
        for i in (target,current,'0'*32):self.assertEqual(self.request('/api/account/sessions/revoke',{'password':'synthetic-password','id':i},actor)[0],400)
        self.assertEqual(self.request('/api/account/sessions/revoke',{'password':'synthetic-password','all_others':True},{'Cookie':actor['Cookie']})[0],403)
        self.assertEqual(self.request('/api/state',headers=staff)[0],200)
    def test_self_revoke_requires_mfa_and_does_not_consume_code_on_bad_target(self):
        codes=self.enroll();actor,_=self.login(code=codes[0]);other,_=self.login(code=codes[1])
        self.assertEqual(self.request('/api/account/sessions/revoke',{'password':'synthetic-password','all_others':True,'code':'invalid'},actor)[0],400)
        self.assertEqual(self.request('/api/account/sessions/revoke',{'password':'synthetic-password','id':'0'*32,'code':codes[2]},actor)[0],400)
        self.assertEqual(self.request('/api/account/sessions/revoke',{'password':'synthetic-password','all_others':True,'code':codes[2]},actor)[0],200)
        self.assertEqual(self.request('/api/state',headers=other)[0],401)
    def test_malformed_or_duplicate_cookie_is_rejected_without_crash(self):
        actor,_=self.login()
        for raw in ('[invalid]=x',actor['Cookie']+'; sid=invalid','sid="unterminated'):
            self.assertEqual(self.request('/api/state',headers={'Cookie':raw})[0],401)
        self.assertEqual(self.request('/api/state',headers=actor)[0],200)

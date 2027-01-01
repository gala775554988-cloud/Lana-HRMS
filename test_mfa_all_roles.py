"""MFA mandatory for every role (owner 2026-12-23), synthetic data only.

Order on first login: activation code -> set password -> MFA enrolment
-> full access. Unenrolled users of any role get an enrolment-only
session (no work data); enrolled users log in normally; nobody can
disable MFA while enforcement is on.
"""
import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

import core
import mfa
import role_scope
import server

ROLES = ('employee', 'supervisor', 'manager', 'hr', 'hr_manager',
         'finance', 'payroll', 'admin')
PASSWORD = 'synthetic-long-password'


class MfaAllRolesHttp(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {
            'MADAR_MFA_KEY': Fernet.generate_key().decode(),
            'MADAR_MFA_ENFORCEMENT': 'on'})
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / 'db')
        core.bootstrap(self.db, 'root-admin', PASSWORD)
        with core.connect(self.db) as c:
            core.set_context(c, system=True)
            admin = c.execute(
                "SELECT * FROM users WHERE username='root-admin'"
            ).fetchone()
            self.users = {}
            for i, role in enumerate(ROLES):
                emp = core.add_employee(c, admin, {
                    'number': f'S-{i}', 'name': f'اصطناعي {role}',
                    'department': 'تجريبي', 'base': 100000,
                    'allowance': 0, 'balance': 21})
                uid = c.execute(
                    'INSERT INTO users(org,username,password,role,employee,'
                    'must_change_password,system_role) VALUES (?,?,?,?,?,1,?)',
                    (admin['org'], f'syn-{role}',
                     core.password_hash(PASSWORD),
                     role_scope.BASE_ROLE[role], emp,
                     None if role == 'employee' else role)).lastrowid
                self.users[role] = uid
            c.commit()
        self.old = server.DB
        server.DB = self.db
        self.httpd = server.ThreadingHTTPServer(('127.0.0.1', 0),
                                                server.Handler)
        threading.Thread(target=self.httpd.serve_forever,
                         daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        server.DB = self.old
        self.env.stop()
        self.tmp.cleanup()

    def req(self, path, data=None, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1',
                                          self.httpd.server_port,
                                          timeout=10)
        conn.request('POST' if data is not None else 'GET', path,
                     json.dumps(data) if data is not None else None,
                     {'Content-Type': 'application/json',
                      **(headers or {})})
        r = conn.getresponse()
        body = json.loads(r.read() or b'{}')
        cookie = r.getheader('Set-Cookie')
        conn.close()
        return r.status, body, cookie

    def login(self, role, password=PASSWORD, code=None):
        data = {'username': f'syn-{role}', 'password': password}
        if code:
            data['code'] = code
        st, _, cookie = self.req('/api/login', data)
        self.assertEqual(st, 200, role)
        return {'Cookie': cookie.split(';')[0]}

    def test_every_role_required_and_blocked_until_enrolled(self):
        with core.connect(self.db) as c:
            core.set_context(c, system=True)
            for role, uid in self.users.items():
                u = c.execute('SELECT * FROM users WHERE id=?',
                              (uid,)).fetchone()
                self.assertTrue(mfa.required(c, u), role)
        for role in ROLES:
            h = self.login(role)
            st, boot, _ = self.req('/api/state/bootstrap', headers=h)
            self.assertEqual(st, 200, role)
            self.assertTrue(boot['account_security']['required'], role)
            self.assertTrue(
                boot['account_security']['must_change_password'], role)
            self.assertNotIn('employees', boot, role)
            # No work data before password change + MFA enrolment.
            st, body, _ = self.req('/api/state/people', headers=h)
            self.assertEqual(st, 403, role)
            self.assertEqual(body['code'], 'password_change_required',
                             role)
            # MFA enrolment itself waits for the password change.
            h['X-CSRF-Token'] = boot['csrf']
            st, body, _ = self.req('/api/account/mfa/start',
                                   {'password': PASSWORD}, h)
            self.assertEqual(st, 403, role)

    def test_first_login_order_then_full_access_and_no_disable(self):
        role = 'employee'
        h = self.login(role)
        st, boot, _ = self.req('/api/state/bootstrap', headers=h)
        h['X-CSRF-Token'] = boot['csrf']
        # 1) set the new password
        st, _, cookie = self.req('/api/account/password', {
            'password': PASSWORD,
            'new_password': 'new-synthetic-password'}, h)
        self.assertEqual(st, 200)
        h = {'Cookie': cookie.split(';')[0]}
        # 2) still no data: MFA enrolment next
        st, body, _ = self.req('/api/state/people', headers=h)
        self.assertEqual(st, 403)
        self.assertEqual(body['code'], 'mfa_enrollment_required')
        st, boot, _ = self.req('/api/state/bootstrap', headers=h)
        self.assertFalse(boot['account_security']['must_change_password'])
        self.assertTrue(boot['account_security']['required'])
        h['X-CSRF-Token'] = boot['csrf']
        st, start, _ = self.req(
            '/api/account/mfa/start',
            {'password': 'new-synthetic-password'}, h)
        self.assertEqual(st, 200)
        self.assertTrue(start['result']['uri'].startswith('otpauth://'))
        self.assertTrue(start['result']['qr'].startswith(
            'data:image/svg+xml'))
        secret = start['result']['secret']
        st, confirm, cookie = self.req('/api/account/mfa/confirm', {
            'password': 'new-synthetic-password',
            'code': mfa.totp(secret, int(time.time()) // 30)}, h)
        self.assertEqual(st, 200)
        self.assertEqual(len(confirm['result']['codes']), 8)
        h = {'Cookie': cookie.split(';')[0]}
        # 3) full access for the role
        st, people, _ = self.req('/api/state/people', headers=h)
        self.assertEqual(st, 200)
        st, boot, _ = self.req('/api/state/bootstrap', headers=h)
        self.assertFalse(boot['account_security']['required'])
        self.assertTrue(boot['account_security']['enabled'])
        # Nobody can disable MFA.
        h['X-CSRF-Token'] = boot['csrf']
        st, _, _ = self.req('/api/account/mfa/disable', {
            'password': 'new-synthetic-password',
            'code': confirm['result']['codes'][0]}, h)
        self.assertEqual(st, 400)
        # Enrolled user logs in normally with password + code.
        st, _, _ = self.req('/api/login', {
            'username': f'syn-{role}',
            'password': 'new-synthetic-password'})
        self.assertEqual(st, 401)  # code required
        code = mfa.totp(secret, int(time.time()) // 30 + 1)
        # (next-step code is accepted within the drift window)
        h2 = self.login(role, password='new-synthetic-password',
                        code=code)
        st, _, _ = self.req('/api/state/people', headers=h2)
        self.assertEqual(st, 200)


if __name__ == '__main__':
    unittest.main()

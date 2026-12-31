"""Welcome message + first-use guide (items 8+9), synthetic data only.

First full entry after activation (password set + MFA enrolled) shows a
one-time welcome with three role steps; closing it stores
ui_preferences.welcome_seen server-side so it never repeats on another
device/session; established users (MFA completed over a day ago) are
exempt; the guide can be reopened from the user guide / help bot; it
never appears during the password or MFA gates.
"""
import http.client
import json
import os
import pathlib
import re
import shutil
import subprocess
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
import ui_workspace

ROOT = pathlib.Path(__file__).parent
PASSWORD = 'synthetic-welcome-password'
NEW_PASSWORD = 'new-synthetic-password'


class WelcomeHttp(unittest.TestCase):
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
            self.org = admin['org']
            self.users = {}
            for role in ('employee', 'finance'):
                emp = core.add_employee(c, admin, {
                    'number': f'W-{role}', 'name': f'اصطناعي {role}',
                    'department': 'تجريبي', 'base': 100000,
                    'allowance': 0, 'balance': 21})
                uid = c.execute(
                    'INSERT INTO users(org,username,password,role,employee,'
                    'must_change_password,system_role) VALUES (?,?,?,?,?,1,?)',
                    (self.org, f'syn-{role}', core.password_hash(PASSWORD),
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
        cookie = r.getheader('Set-Cookie') or ''
        conn.close()
        return r.status, body, cookie

    def bootstrap(self, headers):
        st, boot, _ = self.req('/api/state/bootstrap', headers=headers)
        self.assertEqual(st, 200)
        headers['X-CSRF-Token'] = boot['csrf']
        return boot

    def activate(self, role):
        """Activation code -> password -> MFA; returns (headers, secret,
        bootstrap-at-each-gate)."""
        st, _, cookie = self.req('/api/login', {
            'username': f'syn-{role}', 'password': PASSWORD})
        self.assertEqual(st, 200, role)
        h = {'Cookie': cookie.split(';')[0]}
        gates = [self.bootstrap(h)]
        st, _, cookie = self.req('/api/account/password', {
            'password': PASSWORD, 'new_password': NEW_PASSWORD}, h)
        self.assertEqual(st, 200, role)
        h = {'Cookie': cookie.split(';')[0]}
        gates.append(self.bootstrap(h))
        st, start, _ = self.req('/api/account/mfa/start',
                                {'password': NEW_PASSWORD}, h)
        self.assertEqual(st, 200, role)
        secret = start['result']['secret']
        st, _, cookie = self.req('/api/account/mfa/confirm', {
            'password': NEW_PASSWORD,
            'code': mfa.totp(secret, int(time.time()) // 30)}, h)
        self.assertEqual(st, 200, role)
        h = {'Cookie': cookie.split(';')[0]}
        return h, secret, gates

    def test_first_full_entry_sees_welcome_then_never_again(self):
        h, secret, gates = self.activate('employee')
        # During both gates the flag is still unseen, but the client
        # guard (asserted below) keeps the dialog off those screens.
        self.assertTrue(gates[0]['account_security']['must_change_password'])
        self.assertTrue(gates[1]['account_security']['required'])
        for boot in gates:
            self.assertFalse(boot['ui_preferences']['values']['welcome_seen'])
        # First full entry: welcome pending for this persona, by name.
        boot = self.bootstrap(h)
        self.assertFalse(boot['account_security']['required'])
        self.assertTrue(boot['account_security']['enabled'])
        self.assertFalse(boot['ui_preferences']['values']['welcome_seen'])
        self.assertEqual(boot['persona'], 'employee')
        self.assertEqual(boot['employee_name'], 'اصطناعي employee')
        # Closing the dialog marks it seen (the exact client call).
        revision = boot['ui_preferences']['revision']
        st, saved, _ = self.req('/api/ui/preferences', {
            'revision': revision, 'patch': {'welcome_seen': True}}, h)
        self.assertEqual(st, 200)
        self.assertTrue(saved['id']['values']['welcome_seen'])
        boot = self.bootstrap(h)
        self.assertTrue(boot['ui_preferences']['values']['welcome_seen'])
        # Another device/session for the same user: still seen.
        code = mfa.totp(secret, int(time.time()) // 30 + 1)
        st, _, cookie = self.req('/api/login', {
            'username': 'syn-employee', 'password': NEW_PASSWORD,
            'code': code})
        self.assertEqual(st, 200)
        boot = self.bootstrap({'Cookie': cookie.split(';')[0]})
        self.assertTrue(boot['ui_preferences']['values']['welcome_seen'])

    def test_other_role_pending_with_own_persona(self):
        h, _, _ = self.activate('finance')
        boot = self.bootstrap(h)
        self.assertEqual(boot['persona'], 'finance')
        self.assertFalse(boot['ui_preferences']['values']['welcome_seen'])
        # A non-boolean flag is rejected, never stored.
        st, _, _ = self.req('/api/ui/preferences', {
            'revision': boot['ui_preferences']['revision'],
            'patch': {'welcome_seen': 'yes'}}, h)
        self.assertEqual(st, 400)
        boot = self.bootstrap(h)
        self.assertFalse(boot['ui_preferences']['values']['welcome_seen'])

    def test_established_user_is_exempt(self):
        # MFA completed long ago = used the system before the welcome
        # existed; no stored flag needed for the exemption.
        with core.connect(self.db) as c:
            core.set_context(c, system=True)
            uid = self.users['finance']
            c.execute(
                "INSERT INTO audit(org,actor,event,details,at) "
                "VALUES (?,?,?,'{}','2020-01-01 00:00:00')",
                (self.org, uid, 'security.mfa_enabled'))
            c.commit()
            u = c.execute('SELECT * FROM users WHERE id=?',
                          (uid,)).fetchone()
            self.assertTrue(ui_workspace.welcome_exempt(c, u))
            values = ui_workspace.preferences(c, u)['values']
            self.assertTrue(values['welcome_seen'])
            # A fresh activation (no old MFA event) is not exempt.
            fresh = c.execute('SELECT * FROM users WHERE id=?',
                              (self.users['employee'],)).fetchone()
            self.assertFalse(ui_workspace.welcome_exempt(c, fresh))
            self.assertFalse(
                ui_workspace.preferences(c, fresh)['values']['welcome_seen'])


class WelcomeClient(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ui = (ROOT / 'static' / 'ui.js').read_text()
        cls.app = (ROOT / 'static' / 'app.js').read_text()
        start = cls.ui.index('const WELCOME_STEPS')
        end = cls.ui.index('let welcomeShown', start)
        cls.steps_src = cls.ui[start:end]

    def steps_for(self, persona):
        block = re.search(
            rf'\n    {persona}: \[(.*?)\n    \]', self.steps_src, re.S)
        self.assertIsNotNone(block, persona)
        return re.findall(
            r'\["(\w+)", "([^"]+)", "([^"]+)", "([^"]+)", "([^"]+)"\]',
            block.group(1))

    def test_three_bilingual_steps_per_role(self):
        expected = {
            'employee': ['ملفي وطلباتي', 'راتبي وحضوري', 'مهامي وإشعاراتي'],
            'supervisor': ['فريقي', 'الموافقات', 'المهام والأداء'],
            'manager': ['فريقي', 'الموافقات', 'المهام والتقارير'],
            'hr': ['الموظفون', 'الطلبات والموافقات', 'التقارير'],
            'hr_manager': ['الموظفون', 'الطلبات والموافقات',
                           'التقارير والرواتب'],
            'finance': ['مسيرات الرواتب', 'الكشوف والبنوك',
                        'السلف والأقساط'],
            'payroll': ['مسيرات الرواتب', 'الكشوف والبنوك',
                        'السلف والأقساط'],
            'admin': ['إعدادات المنشأة', 'الأدوار والصلاحيات',
                      'الأمان والتدقيق'],
        }
        for persona, titles in expected.items():
            with self.subTest(persona=persona):
                steps = self.steps_for(persona)
                self.assertEqual([s[1] for s in steps], titles)
                for page, ar_t, ar_b, en_t, en_b in steps:
                    self.assertTrue(all((ar_t, ar_b, en_t, en_b)))
                    # Nav target is in the persona's scope, except the
                    # payroll loans step (text only, button hidden).
                    if not (persona == 'payroll' and page == 'loans'):
                        self.assertIn(
                            page, role_scope.PERSONA_PAGES[persona])

    def test_guards_and_reopen_wiring(self):
        # Never during forced password change / MFA enrolment, never
        # over another dialog (recovery codes), once per session.
        self.assertIn('sec.must_change_password', self.ui)
        self.assertIn('sec.required && !sec.enabled', self.ui)
        self.assertIn('"accountDialog"', self.ui)
        self.assertIn('welcomeShown = true', self.ui)
        # Closing marks seen server-side; reopen from the user guide
        # works regardless of the stored flag.
        self.assertIn('queuePreference({ welcome_seen: true })', self.ui)
        self.assertIn('id="welcomeReopen"', self.ui)
        self.assertIn('$("welcomeReopen").onclick = () => welcomeDialog()',
                      self.ui)
        # After the recovery-codes dialog closes, the welcome may show.
        self.assertIn('MadarUI?.maybeWelcome?.()', self.app)
        # Greeting uses the user's own name from bootstrap.
        self.assertIn('s.employee_name', self.ui)

    @unittest.skipUnless(shutil.which('node'), 'node required')
    def test_help_bot_welcome_topic(self):
        script = """
const B = require('./static/help-bot.js');
const ask = (q) => { const a = B.answer(q, ['home']);
  return {kind: a.kind, id: a.entry && a.entry.id}; };
console.log(JSON.stringify({
  guide: ask('شرح اول استخدام'),
  greeting: ask('رسالة ترحيب'),
  start: ask('ابدأ من وين'),
}));
"""
        out = subprocess.run(['node', '-e', script], cwd=ROOT,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        r = json.loads(out.stdout)
        for key in ('guide', 'greeting', 'start'):
            self.assertEqual(r[key], {'kind': 'answer', 'id': 'welcome'},
                             key)


if __name__ == '__main__':
    unittest.main()

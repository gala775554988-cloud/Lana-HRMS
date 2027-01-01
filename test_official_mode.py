"""Official mode + forced first-login password change (2026-12-22)."""
import os
import subprocess
import sys
import tempfile
import unittest

import core
import mfa
import server


class ForcedChange(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, 't.db')
        core.initialize(self.db)
        core.bootstrap(self.db, 'admin', 'initial-long-password')
        self.c = core.connect(self.db)
        core.set_context(self.c, system=True)
        self.u = self.c.execute(
            "SELECT * FROM users WHERE username='admin'").fetchone()

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()

    def flag(self):
        return self.c.execute(
            'SELECT must_change_password FROM users WHERE id=?',
            (self.u['id'],)).fetchone()[0]

    def test_schema_v60_and_column(self):
        import migrations
        self.assertEqual(self.c.execute(
            'SELECT max(version) FROM schema_migrations').fetchone()[0],
            migrations.CURRENT_VERSION)
        self.assertEqual(self.flag(), 0)

    def test_gate_restricts_until_change(self):
        self.c.execute('UPDATE users SET must_change_password=1 WHERE id=?',
                       (self.u['id'],))
        self.c.commit()
        u = self.c.execute('SELECT * FROM users WHERE id=?',
                           (self.u['id'],)).fetchone()
        h = object.__new__(server.Handler)
        self.assertTrue(h.password_gate(u, '/api/state/people'))
        self.assertTrue(h.password_gate(u, '/api/employees/create'))
        for path in ('/api/state/bootstrap', '/api/account/password',
                      '/api/logout'):
            self.assertFalse(h.password_gate(u, path), path)
        self.assertTrue(mfa.status(self.c, u)['must_change_password'])

    def test_change_clears_flag_and_rejects_same_or_short(self):
        self.c.execute('UPDATE users SET must_change_password=1 WHERE id=?',
                       (self.u['id'],))
        self.c.commit()
        u = self.c.execute('SELECT * FROM users WHERE id=?',
                           (self.u['id'],)).fetchone()
        with self.assertRaises(core.Error):
            mfa.change_password(self.c, u, {
                'password': 'initial-long-password',
                'new_password': 'initial-long-password'})
        with self.assertRaises(core.Error):
            mfa.change_password(self.c, u, {
                'password': 'initial-long-password',
                'new_password': 'short'})
        mfa.change_password(self.c, u, {
            'password': 'initial-long-password',
            'new_password': 'a-strong-new-password-2026'})
        self.assertEqual(self.flag(), 0)
        row = self.c.execute(
            "SELECT details FROM audit WHERE event='security.password_changed'"
        ).fetchone()
        self.assertIn('"forced": true', row[0])

    def test_new_user_and_operator_reset_are_flagged(self):
        emp = core.add_employee(self.c, self.u, {
            'number': 'E-1', 'name': 'موظف', 'department': 'العمليات',
            'base': 100000, 'allowance': 0, 'balance': 21})
        uid = core.add_user(self.c, self.u, {
            'username': 'emp1', 'password': 'temporary-long-pass',
            'role': 'employee', 'employee': emp})
        self.assertEqual(self.c.execute(
            'SELECT must_change_password FROM users WHERE id=?',
            (uid,)).fetchone()[0], 1)
        mfa.operator_reset(self.c, 'admin', 'operator-set-long-pass')
        self.assertEqual(self.flag(), 1)


class OfficialEnv(unittest.TestCase):
    def run_env(self, extra):
        env = {**os.environ, 'MADAR_STAGING_SECRET': 'x' * 32, **extra}
        code = ("import importlib.util;"
                "s=importlib.util.spec_from_file_location('idx','api/index.py');"
                "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
                "print(m.OFFICIAL)")
        return subprocess.run([sys.executable, '-c', code], env=env,
                              capture_output=True, text=True)

    def test_official_refuses_demo_and_production(self):
        r = self.run_env({'MADAR_ENV': 'official', 'MADAR_DEMO_MODE': '1',
                          'DATABASE_URL': 'postgresql://x/y'})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('official mode refuses', r.stderr)
        r = self.run_env({'MADAR_ENV': 'production'})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('refuses MADAR_ENV=production', r.stderr)

    def test_official_requires_database_url(self):
        r = self.run_env({'MADAR_ENV': 'official'})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('requires DATABASE_URL', r.stderr)


if __name__ == '__main__':
    unittest.main()


class GateScreen(unittest.TestCase):
    def test_gate_replaces_stale_home(self):
        app = open('static/app.js', encoding='utf-8').read()
        ui = open('static/ui.js', encoding='utf-8').read()
        # 403 from any data call forces the gate over a stale page.
        self.assertIn("j.code==='password_change_required'", app)
        self.assertIn('function showGate()', app)
        self.assertIn('loadedSections.clear()', app)
        # render/go/popstate cannot bypass or dismiss the gate.
        self.assertIn('function render(){if(gated()){showGate();return}', app)
        self.assertIn("addEventListener('cancel'", app)
        self.assertIn('s.account_security?.must_change_password) return', ui)

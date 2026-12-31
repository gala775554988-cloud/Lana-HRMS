"""Remember-me session, identity fields, residency alerts, PWA shell."""
import base64
import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import core
import employee_details
import security
import ui_workspace

KEYS = {'MADAR_DATA_KEYS': '{"t1":"%s"}' % base64.b64encode(
    b'0123456789abcdef0123456789abcdef').decode(),
    'MADAR_DATA_ACTIVE_KEY': 't1'}
ROOT = Path(__file__).parent
TODAY = dt.date(2026, 12, 22)


def payload(number, expiry, **over):
    data = {'name_ar': 'موظف ' + number, 'department': 'الإنتاج',
            'identity_number': number, 'id_type': 'residency',
            'id_issue_place': 'الرياض', 'id_issue_date': '2020-01-01',
            'id_expiry_date': expiry, 'join_date': '2026-01-01',
            'base_sar': 3000}
    data.update(over)
    return data


class RememberResidencyPwa(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, KEYS)
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, 't.db')
        core.initialize(self.db)
        core.bootstrap(self.db, 'admin', 'initial-long-password')
        self.c = core.connect(self.db)
        core.set_context(self.c, system=True)
        self.admin = self.c.execute(
            "SELECT * FROM users WHERE username='admin'").fetchone()

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()
        self.env.stop()

    def test_session_30_days_idle_7_days_sliding(self):
        self.assertEqual(security.ABSOLUTE_SECONDS, 30 * 86400)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('MADAR_SESSION_IDLE_SECONDS', None)
            self.assertEqual(security.idle_seconds(), 7 * 86400)
        self.assertFalse(security.idle_expired(1000, 1000 + 7 * 86400))
        self.assertTrue(security.idle_expired(1000, 1000 + 7 * 86400 + 1))
        # opened() creates a 30-day session; touch slides the expiry.
        now = 1_700_000_000
        security.opened(self.c, self.admin, 'tok-hash', 'csrf', now,
                        'admin', '127.0.0.1')
        row = self.c.execute(
            "SELECT expires FROM sessions WHERE token='tok-hash'").fetchone()
        self.assertEqual(row[0], now + 30 * 86400)
        security.touch(self.c, 'tok-hash', now, now + 86400)
        row = self.c.execute(
            "SELECT expires FROM sessions WHERE token='tok-hash'").fetchone()
        self.assertEqual(row[0], now + 86400 + 30 * 86400)
        # Cookie carries the same 30-day max age.
        import server
        cookie = server.Handler.session_cookie(object(), 'x')
        self.assertIn('Max-Age=%d' % (30 * 86400), cookie)

    def test_identity_issue_fields_gone_expiry_kept(self):
        self.assertNotIn('id_issue_place', employee_details.PLAIN_KEYS)
        self.assertNotIn('id_issue_date', employee_details.PLAIN_KEYS)
        self.assertIn('id_expiry_date', employee_details.PLAIN_KEYS)
        form = (ROOT / 'static/employee-form.js').read_text()
        self.assertNotIn('id_issue_place', form)
        self.assertNotIn('id_issue_date', form)
        self.assertIn('تاريخ انتهاء الإقامة', form)
        created = employee_details.create(
            self.c, self.admin, payload('1111111111', '2027-01-15'))
        read = employee_details.read(
            self.c, self.admin, {'id': created['id']})
        self.assertNotIn('id_issue_place', read['details'])
        self.assertNotIn('id_issue_date', read['details'])
        self.assertEqual(read['details']['id_expiry_date'], '2027-01-15')

    def test_residency_alerts_buckets_scope_and_filter(self):
        cases = [('2222222222', '2026-12-10'),   # expired
                 ('3333333333', '2026-12-25'),   # 3 days -> 7
                 ('4444444444', '2027-01-10'),   # 19 -> 30
                 ('5555555555', '2027-02-01'),   # 41 -> 60
                 ('6666666666', '2027-03-01'),   # 69 -> 90
                 ('7777777777', '2027-12-01')]   # valid, no alert
        ids = [employee_details.create(self.c, self.admin,
                                       payload(n, e))['id']
               for n, e in cases]
        alerts = employee_details.residency_alerts(self.c, self.admin, TODAY)
        self.assertEqual([a['bucket'] for a in alerts],
                         ['expired', '7', '30', '60', '90'])
        # Employee sees only their own alert.
        own = self.c.execute(
            "SELECT * FROM users WHERE employee=?", (ids[0],)).fetchone()
        self.assertEqual(
            [a['employee'] for a in
             employee_details.residency_alerts(self.c, own, TODAY)],
            [ids[0]])
        # Finance sees none.
        finance = dict(self.admin)
        finance['role'] = 'finance'
        finance['system_role'] = 'finance'
        self.assertEqual(
            employee_details.residency_alerts(self.c, finance, TODAY), [])
        # Directory filter by bucket / soon.
        with patch.object(employee_details.dt, 'datetime') as fake:
            fake.now.return_value.date.return_value = TODAY
            soon = ui_workspace.dataset(
                self.c, self.admin,
                {'resource': 'employees', 'residency': 'soon'})
            expired = ui_workspace.dataset(
                self.c, self.admin,
                {'resource': 'employees', 'residency': 'expired'})
        self.assertEqual(soon['total'], 5)
        self.assertEqual(expired['total'], 1)
        self.assertEqual(expired['rows'][0]['id_expiry_date'], '2026-12-10')

    def test_pwa_shell_and_store_pack(self):
        manifest = json.loads(
            (ROOT / 'static/manifest.webmanifest').read_text())
        self.assertEqual(manifest['display'], 'standalone')
        sizes = {i['sizes'] for i in manifest['icons']}
        self.assertTrue({'192x192', '512x512'} <= sizes)
        for icon in manifest['icons']:
            self.assertTrue((ROOT / icon['src'].lstrip('/')).is_file())
        sw = (ROOT / 'static/sw.js').read_text()
        self.assertIn('"/api/"', sw)  # API never cached
        self.assertIn('startsWith("/api/")', sw)
        index = (ROOT / 'index.html').read_text()
        for marker in ('rel="manifest"', 'apple-touch-icon',
                       '30 يومًا', '7 أيام',
                       '/static/pwa.js'):
            self.assertIn(marker, index)
        self.assertNotIn('data-install-app', index)
        self.assertNotIn('تثبيت التطبيق', index)
        for name in ('static/pwa.js', 'static/help-bot.js'):
            src = (ROOT / name).read_text()
            self.assertNotIn('data-install-app', src)
            self.assertNotIn('تثبيت التطبيق', src)
            self.assertNotIn('الشاشة الرئيسية', src)
        server_src = (ROOT / 'server.py').read_text()
        for marker in ('/manifest.webmanifest', '/sw.js',
                       'Service-Worker-Allowed'):
            self.assertIn(marker, server_src)
        for name in ('README.md', 'twa-manifest.json', 'assetlinks.json',
                     'capacitor.config.ts', 'capacitor-package.json'):
            self.assertTrue((ROOT / 'deploy/stores' / name).is_file(), name)


if __name__ == '__main__':
    unittest.main()

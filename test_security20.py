"""Regression tests for the 2026-12-26 twenty-point security audit fixes."""
import base64
import json
import os
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

import activation
import core
import data_crypto
import documents
import employee_details
import permissions
import saas
import security
from test_employee_details import payload

ROOT = Path(__file__).resolve().parent
KEYS = {'MADAR_DATA_KEYS': '{"t1":"%s"}' % base64.b64encode(
    b'0123456789abcdef0123456789abcdef').decode(),
    'MADAR_DATA_ACTIVE_KEY': 't1'}


def pdf(body):
    raw = b'%PDF-1.4\n' + body + b'\n%%EOF'
    return base64.b64encode(raw).decode()


class PdfActiveContent(unittest.TestCase):
    def test_obfuscated_and_embedded_markers_rejected(self):
        for body in (b'1 0 obj<</Java#53cript 2 0 R>>endobj',
                     b'1 0 obj<</Open#41ction 2 0 R>>endobj',
                     b'1 0 obj<</EmbeddedFile 2 0 R>>endobj',
                     b'1 0 obj<</XFA 2 0 R>>endobj',
                     b'1 0 obj<</JS (app.alert(1))>>endobj'):
            with self.assertRaises(core.Error, msg=body):
                documents.decode_pdf(pdf(body))

    def test_compressed_stream_marker_rejected(self):
        stream = zlib.compress(b'<</JavaScript (app.alert(1))>>')
        body = (b'1 0 obj<</Length %d/Filter/FlateDecode>>stream\n' % len(stream)
                + stream + b'\nendstream endobj')
        with self.assertRaises(core.Error):
            documents.decode_pdf(pdf(body))

    def test_plain_pdf_accepted(self):
        self.assertTrue(documents.decode_pdf(pdf(b'1 0 obj<</Type/Page>>endobj')))


class AttachmentSealing(unittest.TestCase):
    def test_seal_required_fails_closed_without_keys(self):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith('MADAR_DATA')}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(core.Error):
                data_crypto.seal(b'x', 'documents/1/1', required=True)


class WebhookGate(unittest.TestCase):
    def test_disabled_saas_refuses_webhook(self):
        with patch.dict(os.environ, {'MADAR_SAAS_ENABLED': '0'}):
            with self.assertRaises(core.Error):
                saas.accept_webhook(None, 'prov', 'evt1', '0', 'sig', b'{}')


class SessionCap(unittest.TestCase):
    def test_sliding_renewal_capped_at_ninety_days(self):
        calls = []

        class Fake:
            def execute(self, sql, args=()):
                calls.append((sql, args))
        created = 1_000_000
        now = created + 89 * 86400
        security.touch(Fake(), 'tok', now - 3600, now, created)
        expiry = [a for sql, a in calls if 'UPDATE sessions' in sql][0][0]
        self.assertEqual(expiry, created + security.MAX_SESSION_SECONDS)


class StaticHardening(unittest.TestCase):
    def test_vercel_headers_cover_static(self):
        config = json.loads((ROOT / 'vercel.json').read_text())
        headers = {h['key'] for h in config['headers'][0]['headers']}
        self.assertTrue({'Content-Security-Policy', 'X-Frame-Options',
                         'X-Content-Type-Options'} <= headers)

    def test_no_hardcoded_trial_passwords_or_client_tokens(self):
        source = (ROOT / 'api/index.py').read_text()
        self.assertIn('MADAR_TRIAL_ROLE_PASSWORD', source)
        for path in (ROOT / 'static').rglob('*.js'):
            text = path.read_text(errors='ignore')
            self.assertNotIn('localStorage', text, str(path))
            if path.name != 'app.js':
                self.assertNotIn('sessionStorage', text, str(path))
        # sessionStorage holds form drafts only (owner-approved plan):
        # never tokens/passwords, enforced by draftSkip in app.js.
        app = (ROOT / 'static/app.js').read_text()
        self.assertIn('madar-draft:', app)
        self.assertIn('/password|code|token|card|iban/i', app)


class RoleBoundaries(unittest.TestCase):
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
            "SELECT * FROM users WHERE role='admin'").fetchone()
        created = employee_details.create(self.c, self.admin, payload())
        self.employee_id = created['id']
        self.c.commit()

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()
        self.env.stop()

    def user(self, username, role, employee=None):
        uid = core.add_user(self.c, self.admin, {
            'username': username, 'role': role,
            'password': 'very-long-password', 'employee': employee})
        self.c.commit()
        return self.c.execute('SELECT * FROM users WHERE id=?',
                              (uid,)).fetchone()

    def test_ordinary_hr_cannot_change_salary_or_grant_payroll(self):
        hr = self.user('hr1', 'hr')
        before = self.c.execute(
            'SELECT base FROM employees WHERE id=?',
            (self.employee_id,)).fetchone()[0]
        employee_details.update(self.c, hr, payload(
            id=self.employee_id, base_sar=99999))
        after = self.c.execute(
            'SELECT base FROM employees WHERE id=?',
            (self.employee_id,)).fetchone()[0]
        self.assertEqual(before, after)
        with self.assertRaises(core.Error):
            permissions.set_grants(self.c, hr, {
                'employees': [self.employee_id],
                'permissions': ['payroll.edit'], 'scope': 'all'})

    def test_activation_scope_and_reauth(self):
        grantee_emp = employee_details.create(self.c, self.admin, payload(
            name_ar='مانح', identity_number='2234567890'))['id']
        self.c.execute(
            'UPDATE users SET password=? WHERE org=? AND employee=?',
            (core.password_hash('very-long-password'),
             self.admin['org'], grantee_emp))
        grantee = self.c.execute(
            'SELECT * FROM users WHERE org=? AND employee=?',
            (self.admin['org'], grantee_emp)).fetchone()
        permissions.set_grants(self.c, self.admin, {
            'employees': [grantee_emp],
            'permissions': ['accounts.manage'], 'scope': 'own'})
        self.c.commit()
        # Out of scope (another employee) is refused before reauth.
        with self.assertRaises(core.Error):
            activation.reveal(self.c, grantee, {
                'id': self.employee_id,
                'confirm_password': 'very-long-password'})
        # In scope but without reauth is refused too.
        with self.assertRaises(core.Error):
            activation.reveal(self.c, grantee, {'id': grantee_emp})
        result = activation.reveal(self.c, grantee, {
            'id': grantee_emp, 'confirm_password': 'very-long-password'})
        self.assertIn('pending', result)


if __name__ == '__main__':
    unittest.main()

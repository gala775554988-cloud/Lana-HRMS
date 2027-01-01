"""Identity username + per-account activation code (owner direction)."""
import base64
import os
import tempfile
import unittest
from unittest.mock import patch

import activation
import core
import employee_details
import mfa
import permissions
import workforce
from test_employee_details import payload

KEYS = {'MADAR_DATA_KEYS': '{"t1":"%s"}' % base64.b64encode(
    b'0123456789abcdef0123456789abcdef').decode(),
    'MADAR_DATA_ACTIVE_KEY': 't1'}


class Activation(unittest.TestCase):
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

    def user(self, username):
        return self.c.execute('SELECT * FROM users WHERE username=?',
                              (username,)).fetchone()

    def test_identity_username_code_is_per_account(self):
        a = employee_details.create(self.c, self.admin, payload(
            identity_number='1111111111', mobile='0555000111'))
        b = employee_details.create(self.c, self.admin, payload(
            name_ar='ثانٍ', identity_number='2222222222',
            mobile='0555000222'))
        ua, ub = self.user('1111111111'), self.user('2222222222')
        self.assertIsNotNone(ua)
        self.assertIsNotNone(ub)
        # Identity itself is not the password for either account.
        self.assertFalse(core.verify('1111111111', ua['password']))
        self.assertFalse(core.verify('2222222222', ub['password']))
        code_a = activation.reveal(self.c, self.admin, {'id': a['id'], 'confirm_password': 'initial-long-password'})['code']
        code_b = activation.reveal(self.c, self.admin, {'id': b['id'], 'confirm_password': 'initial-long-password'})['code']
        self.assertTrue(code_a and code_b and code_a != code_b)
        self.assertEqual(len(code_a), 6)
        self.assertTrue(code_a.isalnum() and code_a.isupper())
        # Each code opens only its own account.
        self.assertTrue(core.verify(code_a, ua['password']))
        self.assertFalse(core.verify(code_a, ub['password']))
        self.assertTrue(core.verify(code_b, ub['password']))
        self.assertFalse(core.verify(code_b, ua['password']))
        # Non-admin cannot reveal codes.
        with self.assertRaises(core.Error):
            activation.reveal(self.c, ua, {'id': b['id']})
        # Forced change consumes the code.
        mfa.change_password(self.c, ua, {
            'password': code_a,
            'new_password': 'my-own-strong-password'})
        self.assertFalse(
            activation.reveal(self.c, self.admin, {'id': a['id'], 'confirm_password': 'initial-long-password'})['pending'])
        self.assertFalse(core.verify(
            code_a, self.user('1111111111')['password']))

    def test_migration_renames_and_reissues_only_pending(self):
        a = employee_details.create(self.c, self.admin, payload(
            identity_number='3333333333'))
        # Simulate the old scheme: username = employee number,
        # temporary password = identity, still must change.
        self.c.execute(
            'UPDATE users SET username=?,password=? WHERE employee=?',
            ('0001', core.temporary_password_hash('3333333333'), a['id']))
        self.c.execute('DELETE FROM activation_codes')
        renamed, reissued = activation.migrate_identity_usernames(self.c)
        self.assertEqual((renamed, reissued), (1, 1))
        user = self.user('3333333333')
        self.assertIsNotNone(user)
        self.assertFalse(core.verify('3333333333', user['password']))
        code = activation.reveal(self.c, self.admin, {'id': a['id'], 'confirm_password': 'initial-long-password'})['code']
        self.assertTrue(core.verify(code, user['password']))
        # Idempotent: second run changes nothing.
        self.assertEqual(activation.migrate_identity_usernames(self.c), (0, 0))


    def test_account_section_grant_and_archive(self):
        a = employee_details.create(self.c, self.admin, payload(
            identity_number='4444444444'))
        b = employee_details.create(self.c, self.admin, payload(
            name_ar='ثانٍ', identity_number='5555555555',
            mobile='0555000222'))
        ub = self.user('5555555555')
        # No section without admin/grant.
        self.assertIsNone(activation.account_info(self.c, ub, a['id']))
        permissions.set_grants(self.c, self.admin, {
            'employees': [b['id']], 'permissions': ['accounts.manage'],
            'scope': 'all'})
        info = activation.account_info(self.c, ub, a['id'])
        self.assertEqual(info['username'], '4444444444')
        self.assertTrue(info['activation_pending'])
        # Set-password needs actor re-confirmation.
        with self.assertRaises(core.Error):
            activation.set_password(self.c, ub, {
                'id': a['id'], 'new_password': 'brand-new-password-1',
                'confirm_password': 'wrong'})
        # ub still on activation code: confirm with it.
        code_b = activation.reveal(
            self.c, self.admin, {'id': b['id'], 'confirm_password': 'initial-long-password'})['code']
        activation.set_password(self.c, ub, {
            'id': a['id'], 'new_password': 'brand-new-password-1',
            'confirm_password': code_b})
        ua = self.user('4444444444')
        self.assertTrue(core.verify('brand-new-password-1', ua['password']))
        self.assertEqual(ua['must_change_password'], 1)
        # Archive disables account + sessions; restore re-enables.
        self.c.execute('INSERT INTO sessions VALUES (?,?,?,?)',
                       ('tok', ua['id'], 'csrf', 9999999999))
        workforce.archive(self.c, self.admin, {
            'id': a['id'], 'active': False, 'reason': 'انتهاء عقد'})
        self.assertEqual(self.c.execute(
            'SELECT disabled FROM account_controls WHERE user_id=?',
            (ua['id'],)).fetchone()[0], 1)
        self.assertEqual(self.c.execute(
            'SELECT count(*) FROM sessions WHERE user_id=?',
            (ua['id'],)).fetchone()[0], 0)
        workforce.archive(self.c, self.admin, {
            'id': a['id'], 'active': True, 'reason': 'عودة'})
        self.assertEqual(self.c.execute(
            'SELECT disabled FROM account_controls WHERE user_id=?',
            (ua['id'],)).fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()

"""Full employee file (schema v60): sections, sealing, masking, accounts."""
import base64
import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch

import core
import employee_details
import postgres_rls

KEYS = {'MADAR_DATA_KEYS': '{"t1":"%s"}' % base64.b64encode(
    b'0123456789abcdef0123456789abcdef').decode(),
    'MADAR_DATA_ACTIVE_KEY': 't1'}
IBAN = 'SA0380000000608010167519'  # synthetic, valid mod-97


def payload(**over):
    data = {
        'name_ar': 'موظف تجريبي', 'name_en': 'Test Employee',
        'gender': 'male', 'marital_status': 'married', 'religion': 'مسلم',
        'birth_date': '1990-05-01', 'nationality': 'سعودي',
        'work_email': 'test@example.com', 'personal_email': 'me@example.com',
        'mobile': '0555000111', 'id_type': 'national',
        'identity_number': '1234567890', 'id_issue_place': 'الرياض',
        'id_issue_date': '2020-01-01', 'id_expiry_date': '2030-01-01',
        'passport_number': 'A1234567', 'passport_issue_place': 'الرياض',
        'passport_issue_date': '2021-01-01',
        'passport_expiry_date': '2031-01-01',
        'national_address': 'حي تجريبي، شارع 1', 'city': 'الرياض',
        'emergency_name': 'قريب تجريبي', 'emergency_relation': 'أخ',
        'emergency_address': 'الرياض', 'emergency_mobile': '0555000222',
        'join_date': '2026-01-01', 'job_title': 'مشغّل',
        'job_type': 'full_time', 'department': 'الإنتاج', 'branch': 'المصنع',
        'unit': 'خط 1', 'grade': 'G3', 'role': 'employee',
        'contract_type': 'fixed', 'contract_duration_months': 24,
        'probation_months': 3, 'base_sar': 5000.50, 'housing_sar': 1250,
        'transport_sar': 500, 'social_insurance_cost_sar': 900,
        'fees_sar': 100, 'bank_name': 'بنك تجريبي', 'iban': IBAN,
        'insurance_company': 'تأمين تجريبي', 'insurance_class': 'A',
        'insurance_member_no': 'M-1', 'insurance_expiry': '2027-01-01',
        'leave_policy': 'القياسية', 'attendance_policy': 'بصمة',
        'opening_balance_days': 21,
    }
    data.update(over)
    return data


class EmployeeDetails(unittest.TestCase):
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

    def test_create_full_file_account_and_riyals(self):
        result = employee_details.create(self.c, self.admin, payload())
        self.assertEqual(result['number'], '0001')
        self.assertTrue(result['account_created'])
        row = self.c.execute('SELECT * FROM employees WHERE id=?',
                             (result['id'],)).fetchone()
        self.assertEqual((row['base'], row['allowance']), (500050, 175000))
        self.assertEqual(self.c.execute(
            'SELECT days FROM balances WHERE employee=?',
            (result['id'],)).fetchone()[0], 21)
        account = self.user('1234567890')
        self.assertEqual(account['role'], 'employee')
        self.assertEqual(account['must_change_password'], 1)
        self.assertFalse(core.verify('1234567890', account['password']))  # identity is username, never the password
        contract = self.c.execute('SELECT * FROM contracts WHERE employee=?',
                                  (result['id'],)).fetchone()
        self.assertEqual((contract['kind'], contract['start'],
                          contract['end']),
                         ('fixed', '2026-01-01', '2027-12-31'))
        # Sensitive values are sealed at rest, never plaintext.
        stored = self.c.execute('SELECT * FROM employee_details').fetchone()
        for column in ('identity_cipher', 'passport_cipher', 'iban_cipher'):
            self.assertTrue(bytes(stored[column]).startswith(
                b'MADAR-A256GCM-1:'))
        self.assertNotIn('1234567890', stored['details'])
        self.assertTrue(stored['identity_hmac'])

    def test_read_full_for_admin_masked_for_employee(self):
        result = employee_details.create(self.c, self.admin, payload())
        full = employee_details.read(self.c, self.admin,
                                     {'id': result['id']})
        self.assertTrue(full['can_edit'] and full['sensitive_full'])
        self.assertEqual(full['details']['identity_number'], '1234567890')
        self.assertEqual(full['details']['iban'], IBAN)
        self.assertEqual(full['details']['base_sar'], 5000.5)
        self.assertEqual(full['details']['cost_components'], {
            'base_sar': 5000.5, 'allowance_sar': 1750.0,
            'social_insurance_cost_sar': 900.0, 'fees_sar': 100.0})
        self.assertEqual(full['details']['total_cost_sar'], 7750.5)
        own = employee_details.read(self.c, self.user('1234567890'),
                                    {'id': result['id']})
        self.assertFalse(own['can_edit'] or own['sensitive_full'])
        self.assertEqual(own['details']['identity_number'], '••••7890')
        self.assertEqual(own['details']['passport_number'], '••••4567')
        self.assertEqual(own['details']['iban'], '••••7519')
        self.assertEqual(own['details']['name_en'], 'Test Employee')

    def test_identity_unique_including_legacy_private_fields(self):
        employee_details.create(self.c, self.admin, payload())
        with self.assertRaises(core.Error):
            employee_details.create(self.c, self.admin, payload(
                name_ar='آخر', mobile='0555000333'))
        # Legacy import row: identity only in private_employee_fields.
        legacy = core.add_employee(self.c, self.admin, {
            'name': 'قديم', 'department': 'الإنتاج', 'base': 100})
        import enterprise_security
        enterprise_security.private_set(self.c, self.admin, {
            'employee': legacy, 'kind': 'residency_id',
            'value': '9876543210'})
        with self.assertRaises(core.Error):
            employee_details.create(self.c, self.admin, payload(
                identity_number='9876543210'))
        # Legacy employee profile still reads identity/nationality fallback.
        enterprise_security.private_set(self.c, self.admin, {
            'employee': legacy, 'kind': 'nationality', 'value': 'مصري'})
        read = employee_details.read(self.c, self.admin, {'id': legacy})
        self.assertEqual(read['details']['identity_number'], '9876543210')
        self.assertEqual(read['details']['nationality'], 'مصري')

    def test_validation_rejects_bad_inputs(self):
        bad = [
            {'identity_number': '12345'},
            {'work_email': 'not-an-email'},
            {'mobile': '123'},
            {'id_expiry_date': 'not-a-date'},
            {'passport_expiry_date': '2020-01-01'},
            {'base_sar': -1},
            {'base_sar': 'abc'},
            {'base_sar': 10.001},
            {'birth_date': '2999-01-01'},
            {'iban': 'SA0000000000000000000000'},
            {'probation_months': 99},
            {'gender': 'x'},
            {'manager_id': 9999},
        ]
        for over in bad:
            with self.assertRaises(core.Error, msg=str(over)):
                employee_details.create(self.c, self.admin, payload(**over))
        self.assertEqual(self.c.execute(
            'SELECT count(*) FROM employees').fetchone()[0], 0)

    def test_update_keeps_sensitive_and_hr_cannot_create(self):
        result = employee_details.create(self.c, self.admin, payload())
        hr_id = core.add_user(self.c, self.admin, {
            'username': 'hr1', 'password': 'hr-long-password-1',
            'role': 'hr', 'employee': None})
        hr = self.c.execute('SELECT * FROM users WHERE id=?',
                            (hr_id,)).fetchone()
        with self.assertRaises(core.Error):
            employee_details.create(self.c, hr, payload(
                identity_number='1112223334'))
        employee_details.update(self.c, hr, payload(
            id=result['id'], identity_number='', passport_number='',
            iban='', job_title='مشرف خط', base_sar=6000, role='admin'))
        full = employee_details.read(self.c, self.admin,
                                     {'id': result['id']})
        self.assertEqual(full['details']['identity_number'], '1234567890')
        self.assertEqual(full['details']['job_title'], 'مشرف خط')
        self.assertEqual(full['details']['base_sar'], 5000.5)  # ordinary HR cannot change salary
        # HR edit does not elevate the account role.
        self.assertEqual(self.user('1234567890')['role'], 'employee')
        # Admin may change the role.
        employee_details.update(self.c, self.admin, payload(
            id=result['id'], identity_number='', passport_number='',
            iban='', role='hr'))
        self.assertEqual(self.user('1234567890')['role'], 'hr')

    def test_update_without_fees_keeps_stored_fees_hidden_from_ui(self):
        # Owner: no total-cost card and no "other monthly fees" field in
        # the UI; total salary shows instead. Stored fees must survive
        # an edit whose payload no longer carries fees_sar.
        result = employee_details.create(self.c, self.admin, payload())
        edit = payload(id=result['id'], job_title='مشرف خط')
        del edit['fees_sar']
        employee_details.update(self.c, self.admin, edit)
        full = employee_details.read(self.c, self.admin,
                                     {'id': result['id']})
        self.assertEqual(full['details']['fees_sar'], 100.0)
        self.assertEqual(full['details']['job_title'], 'مشرف خط')
        ui = pathlib.Path('static/employee-form.js').read_text(
            encoding='utf-8')
        self.assertNotIn('رسوم شهرية أخرى', ui)
        self.assertNotIn('التكلفة الإجمالية على المنشأة', ui)
        self.assertIn('إجمالي الراتب', ui)
        self.assertIn('data-salary-total', ui)

    def test_create_without_identity_no_account(self):
        result = employee_details.create(self.c, self.admin, payload(
            identity_number='', passport_number='', iban=''))
        self.assertFalse(result['account_created'])
        self.assertIsNone(self.user(result['number']))

    def test_schema_v61_and_rls_classification(self):
        self.assertEqual(self.c.execute(
            'SELECT max(version) FROM schema_migrations').fetchone()[0], __import__('migrations').CURRENT_VERSION)
        cols = {}
        for table, column in self.c.execute(
                "SELECT name, '' FROM sqlite_master WHERE type='table'"):
            cols[table] = {r[1] for r in self.c.execute(
                f'PRAGMA table_info({table})')}
        policies = postgres_rls.classify(cols)
        self.assertEqual(len(policies), 164)
        self.assertIn('org =', policies['employee_details'])


if __name__ == '__main__':
    unittest.main()


class EmployeePhoto(unittest.TestCase):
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
        self.c.close(); self.tmp.cleanup(); self.env.stop()

    def test_photo_roundtrip_keep_and_remove(self):
        # Structurally valid 1x1 JPEG (SOI/APP0/SOF0/SOS/EOI); the old
        # fixture was a malformed segment the sanitizer now rejects.
        jpeg = 'data:image/jpeg;base64,' + base64.b64encode(
            b'\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xc0\x00\x11\x08\x00\x01\x00\x01\x03\x01\x11\x00\x02\x11\x01\x03\x11\x01\xff\xda\x00\x0c\x03\x01\x00\x02\x11\x03\x11\x00?\x00\x00\xff\xd9').decode()
        made = employee_details.create(
            self.c, self.admin, payload(photo=jpeg))
        self.c.commit()
        read = employee_details.read(self.c, self.admin, {'id': made['id']})
        self.assertEqual(read['details']['photo'], jpeg)
        self.assertEqual(
            employee_details.photo_map(self.c, self.admin['org'])[made['id']],
            jpeg)
        # update without photo keeps it; remove_photo clears it
        employee_details.update(self.c, self.admin,
                                payload(id=made['id'], identity_number=''))
        self.c.commit()
        self.assertEqual(employee_details.read(
            self.c, self.admin, {'id': made['id']})['details']['photo'], jpeg)
        employee_details.update(
            self.c, self.admin,
            payload(id=made['id'], identity_number='', remove_photo=True))
        self.c.commit()
        self.assertEqual(employee_details.read(
            self.c, self.admin, {'id': made['id']})['details']['photo'], '')

    def test_photo_rejects_bad_format(self):
        with self.assertRaises(core.Error):
            employee_details.create(
                self.c, self.admin,
                payload(photo='data:image/jpeg;base64,aGVsbG8='))

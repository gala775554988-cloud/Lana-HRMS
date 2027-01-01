"""لوحة الامتثال والحاسبات النظامية وتحقق حماية الأجور — اصطناعي فقط."""
import base64
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import compliance
import core
import hospitals
import statutory_exports

KEYS = {'MADAR_DATA_KEYS': '{"t1":"%s"}' % base64.b64encode(
    b'0123456789abcdef0123456789abcdef').decode(),
    'MADAR_DATA_ACTIVE_KEY': 't1'}
PASSWORD = 'Synthetic-Pass-123!'


class CalculatorsTest(unittest.TestCase):
    def test_end_of_service_half_then_full_month(self):
        # أجر أخير 10,000 ريال، 7 سنوات: 0.5*5 + 1*2 = 4.5 شهر
        r = compliance.end_of_service(1_000_000, '7', 'employer')
        self.assertEqual(r['amount_halalas'], 4_500_000)
        # كسر سنة يُحسب بنسبة ما قُضي
        r = compliance.end_of_service(1_000_000, '0.5', 'contract_end')
        self.assertEqual(r['amount_halalas'], 250_000)

    def test_resignation_fractions(self):
        wage = 1_000_000
        self.assertEqual(compliance.end_of_service(
            wage, '1.9', 'resignation')['amount_halalas'], 0)
        third = compliance.end_of_service(wage, '5', 'resignation')
        self.assertEqual(third['amount_halalas'], 833_333)  # ثلث 2.5 شهر
        two = compliance.end_of_service(wage, '6', 'resignation')
        self.assertEqual(two['amount_halalas'], 2_333_333)  # ثلثا 3.5 شهر
        full = compliance.end_of_service(wage, '10', 'resignation')
        self.assertEqual(full['amount_halalas'], 7_500_000)

    def test_annual_and_maternity_leave(self):
        self.assertEqual(compliance.annual_leave('4.9')['days'], 21)
        self.assertEqual(compliance.annual_leave('5')['days'], 30)
        self.assertEqual(compliance.maternity_leave()['weeks'], 12)

    def test_overtime_two_parts(self):
        # فعلي 12,000 وأساسي 10,000: ساعة فعلية 50 + 50% أساسية 20.83
        r = compliance.overtime(1_200_000, 1_000_000, '10')
        self.assertEqual(r['actual_hourly_halalas'], 5_000)
        self.assertEqual(r['overtime_hourly_halalas'], 7_083)
        self.assertEqual(r['amount_halalas'], 70_833)

    def test_gosi_systems_and_cap(self):
        old = compliance.gosi_estimate(500_000, 100_000, True, False)
        self.assertEqual((old['employee_halalas'],
                          old['employer_halalas']), (58_500, 70_500))
        new = compliance.gosi_estimate(500_000, 100_000, True, True)
        self.assertEqual((new['employee_halalas'],
                          new['employer_halalas']), (64_500, 76_500))
        non = compliance.gosi_estimate(500_000, 100_000, False, False)
        self.assertEqual((non['employee_halalas'],
                          non['employer_halalas']), (0, 12_000))
        capped = compliance.gosi_estimate(5_000_000, 0, True, False)
        self.assertTrue(capped['capped'])
        self.assertEqual(capped['subject_wage_halalas'], 4_500_000)

    def test_named_rejections(self):
        with self.assertRaises(core.Error) as ctx:
            compliance.end_of_service(100, '3', 'unknown')
        self.assertIn('سبب إنهاء الخدمة', str(ctx.exception))
        with self.assertRaises(core.Error):
            compliance.overtime(100, 100, '-1')


class DashboardTest(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, KEYS)
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, 't.db')
        core.bootstrap(self.db, 'admin', PASSWORD)
        self.c = core.connect(self.db)
        self.admin = self.c.execute(
            "SELECT * FROM users WHERE username='admin'").fetchone()
        self.emp = {}
        # سعودي موثق أجر خاضع 6,000 (وزن كامل)، سعودي غير موثق (صفر)،
        # غير سعودي منتهية إقامته، ومؤرشف يجب ألا يظهر
        for key, base in [('saudi_ok', 500_000), ('saudi_undoc', 500_000),
                          ('expat', 400_000), ('archived', 400_000)]:
            self.emp[key] = core.add_employee(self.c, self.admin, {
                'number': key.upper(), 'name': 'موظف وهمي ' + key,
                'department': 'التمريض', 'base': base})
        self.ha = hospitals.create(self.c, self.admin, {
            'code': 'HOSP-A', 'name': 'مستشفى وهمي أ'})['id']
        self.hb = hospitals.create(self.c, self.admin, {
            'code': 'HOSP-B', 'name': 'مستشفى وهمي ب'})['id']
        for key in ('saudi_ok', 'saudi_undoc', 'archived'):
            hospitals.assign(self.c, self.admin, {
                'employee': self.emp[key], 'hospital': self.ha})
        hospitals.assign(self.c, self.admin, {
            'employee': self.emp['expat'], 'hospital': self.hb})
        details = {
            'saudi_ok': {'nationality': 'سعودي', 'id_type': 'national',
                         'housing_sar': 1000,
                         'contract_qiwa_documented': 'yes',
                         'scfhs_license_expiry': '2027-01-20',
                         'bls_expiry': '2028-06-01'},
            'saudi_undoc': {'nationality': 'سعودي', 'housing_sar': 1000,
                            'contract_qiwa_documented': 'no'},
            'expat': {'nationality': 'مصري', 'id_type': 'residency',
                      'id_expiry_date': '2026-12-15',
                      'contract_qiwa_documented': 'yes'},
            'archived': {'nationality': 'سعودي',
                         'id_expiry_date': '2026-01-01'},
        }
        for key, plain in details.items():
            self.c.execute(
                'INSERT INTO employee_details(org,employee,details,'
                'updated_by) VALUES (?,?,?,?)',
                (self.admin['org'], self.emp[key], json.dumps(plain),
                 self.admin['id']))
        self.c.execute('UPDATE employees SET active=0 WHERE id=?',
                       (self.emp['archived'],))
        self.users = {'admin': self.admin}
        for username, role, emp_key in [
                ('hr1', 'hr', None), ('empa', 'employee', 'saudi_ok'),
                ('mgra', 'manager', 'saudi_ok')]:
            uid = core.add_user(self.c, self.admin, {
                'username': username, 'password': PASSWORD, 'role': role,
                'employee': self.emp[emp_key] if emp_key else None})
            self.users[role] = self.c.execute(
                'SELECT * FROM users WHERE id=?', (uid,)).fetchone()
        self.c.commit()

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()
        self.env.stop()

    def test_dashboard_buckets_undocumented_and_weighted_saudization(self):
        d = compliance.dashboard(self.c, self.admin,
                                 {'today': '2027-01-01'})
        self.assertEqual(d['employees'], 3)  # المؤرشف محذوف
        self.assertEqual(d['counts']['id_expiry_date']['expired'], 1)
        self.assertEqual(d['counts']['scfhs_license_expiry']['d30'], 1)
        self.assertEqual(
            [x['number'] for x in d['undocumented_contracts']],
            ['SAUDI_UNDOC'])
        # وزن كامل واحد مقابل غير سعودي واحد = 50%
        self.assertEqual(d['saudization']['saudi_weight'], 1.0)
        self.assertEqual(d['saudization']['percent'], 50.0)
        blob = json.dumps(d, ensure_ascii=False)
        self.assertNotIn('iban', blob.lower())

    def test_scope_and_employee_refusal(self):
        d = compliance.dashboard(self.c, self.users['manager'],
                                 {'today': '2027-01-01'})
        self.assertEqual(d['employees'], 2)  # مستشفاه فقط
        with self.assertRaises(core.Error) as ctx:
            compliance.dashboard(self.c, self.users['manager'],
                                 {'hospital': self.hb})
        self.assertIn('خارج نطاقك', str(ctx.exception))
        with self.assertRaises(core.Error):
            compliance.dashboard(self.c, self.users['employee'], {})


class WpsValidationTest(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, KEYS)
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, 't.db')
        core.bootstrap(self.db, 'admin', PASSWORD)
        self.c = core.connect(self.db)
        self.admin = self.c.execute(
            "SELECT * FROM users WHERE username='admin'").fetchone()
        self.emp = core.add_employee(self.c, self.admin, {
            'number': '001', 'name': 'موظف وهمي', 'department': 'التمريض',
            'base': 300_000})
        self.run = self.c.execute(
            "INSERT INTO payroll(org,period,status,created_by) "
            "VALUES (?,'2027-01','approved',?)",
            (self.admin['org'], self.admin['id'])).lastrowid
        self.c.execute(
            'INSERT INTO payroll_lines(org,run,employee,base,allowance,'
            'deduction,net) VALUES (?,?,?,?,0,0,?)',
            (self.admin['org'], self.run, self.emp, 300_000, 300_000))
        self.c.commit()

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()
        self.env.stop()

    def test_validate_names_gaps_and_blocks_export(self):
        check = statutory_exports.validate_wps(
            self.c, self.admin, {'run': self.run})
        self.assertFalse(check['ready'])
        gaps = check['problems'][0]['gaps']
        self.assertIn('لا يوجد آيبان معتمد', gaps)
        self.assertIn('رقم الهوية/الإقامة غير مسجل في الملف', gaps)
        with self.assertRaises(core.Error) as ctx:
            statutory_exports.prepare_wps(
                self.c, self.admin, {'run': self.run})
        self.assertIn('موظف وهمي (001)', str(ctx.exception))
        # إكمال النقص: آيبان معتمد + هوية مسجلة (وجود فقط)
        self.c.execute(
            "INSERT INTO bank_accounts(org,employee,iban_cipher,last4,"
            "status,creator) VALUES (?,?,?,?,'approved',?)",
            (self.admin['org'], self.emp, 'sealed', '1234',
             self.admin['id']))
        self.c.execute(
            'INSERT INTO employee_details(org,employee,details,'
            'identity_hmac,updated_by) VALUES (?,?,?, ?,?)',
            (self.admin['org'], self.emp, '{}', 'hmac', self.admin['id']))
        self.c.commit()
        check = statutory_exports.validate_wps(
            self.c, self.admin, {'run': self.run})
        self.assertTrue(check['ready'])
        result = statutory_exports.prepare_wps(
            self.c, self.admin, {'run': self.run})
        self.assertFalse(result['official'])


if __name__ == '__main__':
    unittest.main()

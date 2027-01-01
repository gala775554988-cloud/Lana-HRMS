"""Payroll UX regressions (owner complaint 2026-12-27).

The payroll page opened on the opaque variable-items form, errors were
generic, there was no clear path to a full run or an employee payslip,
and account details sat at the bottom of the employee file. These tests
pin the guided flow's server contract and UI structure; the live flow
itself is exercised with synthetic data in a real browser harness.
"""
import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch
import base64

import core
import payroll_extra
import employee_details

ROOT = pathlib.Path(__file__).parent
KEYS = {'MADAR_DATA_KEYS': '{"t1":"%s"}' % base64.b64encode(
    b'0123456789abcdef0123456789abcdef').decode(),
    'MADAR_DATA_ACTIVE_KEY': 't1'}


class PayrollUxServer(unittest.TestCase):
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
        self.e = core.add_employee(self.c, self.admin, {
            'number': '1', 'name': 'Synthetic', 'department': 'D',
            'base': 500000, 'allowance': 100000})
        core.add_user(self.c, self.admin, {
            'username': 'fin', 'password': 'finance-long-password',
            'role': 'finance', 'employee': None})
        core.add_user(self.c, self.admin, {
            'username': 'hr', 'password': 'hr-long-password-1',
            'role': 'hr', 'employee': None})
        self.fin = self.c.execute(
            "SELECT * FROM users WHERE username='fin'").fetchone()
        self.hr = self.c.execute(
            "SELECT * FROM users WHERE username='hr'").fetchone()
        self.c.commit()

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()
        self.env.stop()

    def adjust(self, **over):
        data = {'employee': self.e, 'period': '2026-12', 'kind': 'bonus',
                'amount': 30000, 'note': 'مكافأة إنجاز'}
        data.update(over)
        return payroll_extra.create(self.c, self.admin, data)

    def test_reference_is_generated_not_typed(self):
        first = self.adjust()
        second = self.adjust()
        refs = [r[0] for r in self.c.execute(
            'SELECT reference FROM payroll_adjustments ORDER BY id')]
        self.assertEqual(len(set(refs)), 2)
        self.assertTrue(all(r.startswith('ADJ-2026-12-') for r in refs))
        self.assertNotEqual(first, second)

    def test_each_bad_field_is_named(self):
        cases = [
            ({'note': ''}, 'note'),
            ({'note': '   '}, 'note'),
            ({'amount': 0}, 'amount'),
            ({'amount': -5}, 'amount'),
            ({'kind': 'nope'}, 'kind'),
            ({'period': ''}, 'period'),
            ({'period': 'December 2026'}, 'period'),
            ({'employee': 99999}, 'employee'),
            ({'reference': 'x' * 101}, 'reference'),
        ]
        for over, field in cases:
            with self.subTest(field=field, over=over):
                with self.assertRaises(core.Error) as ctx:
                    self.adjust(**over)
                self.assertEqual(ctx.exception.field, field)
                self.assertNotIn('بيانات غير صالحة', str(ctx.exception))

    def test_duplicate_reference_names_reference_field(self):
        self.adjust(reference='R-1')
        with self.assertRaises(core.Error) as ctx:
            self.adjust(reference='R-1')
        self.assertEqual(ctx.exception.field, 'reference')

    def test_adjustment_after_run_names_period_field(self):
        core.draft(self.c, self.admin, {'period': '2026-12'})
        with self.assertRaises(core.Error) as ctx:
            self.adjust()
        self.assertEqual(ctx.exception.field, 'period')

    def test_duplicate_run_names_period_field(self):
        core.draft(self.c, self.admin, {'period': '2026-12'})
        with self.assertRaises(core.Error) as ctx:
            core.draft(self.c, self.fin, {'period': '2026-12'})
        self.assertEqual(ctx.exception.field, 'period')
        self.assertIn('يوجد مسير لهذا الشهر', str(ctx.exception))

    def test_payslip_shortcut_flag_scoped(self):
        self.assertTrue(employee_details.read(
            self.c, self.admin, {'id': self.e})['can_view_payslip'])
        self.assertTrue(employee_details.read(
            self.c, self.fin, {'id': self.e})['can_view_payslip'])
        self.assertFalse(employee_details.read(
            self.c, self.hr, {'id': self.e})['can_view_payslip'])

    def test_account_section_hidden_from_hr(self):
        self.assertIsNone(employee_details.read(
            self.c, self.hr, {'id': self.e})['account'])
        self.assertIsNotNone(employee_details.read(
            self.c, self.admin, {'id': self.e})['account'])


class PayrollUxStatic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = (ROOT / 'static/app.js').read_text(encoding='utf-8')
        cls.ui = (ROOT / 'static/ui.js').read_text(encoding='utf-8')
        cls.finance = (ROOT / 'static/views/finance.js').read_text(
            encoding='utf-8')

    def test_guided_steps_and_primary_button(self):
        self.assertIn('payroll-steps', self.app)
        self.assertIn('إنشاء مسير رواتب', self.app)
        self.assertIn('payrollPreview', self.app)
        self.assertIn('الخطوة التالية', self.app)

    def test_variable_items_are_optional_and_folded(self):
        self.assertIn('بنود لمرة واحدة (اختياري)', self.app)
        self.assertIn('details class="payroll-optional', self.app)
        # No manual reference field anywhere on the payroll page.
        payroll = self.app[self.app.index("if(page==='payroll'){"):]
        payroll = payroll[:payroll.index("if(page==='users')")]
        self.assertNotIn('name="reference"', payroll)
        self.assertNotIn("input('reference'", payroll)

    def test_payslip_finder_and_download(self):
        for marker in ('slipEmployee', 'slipPeriod', 'slipDownload',
                       'data-publish-run', 'data-prepare-run'):
            self.assertIn(marker, self.app)
        self.assertIn('خطاب تعريف الراتب', self.finance)
        self.assertIn('slipDownload', self.finance)

    def test_account_section_before_profile_sections(self):
        account = self.ui.index('section(text("بيانات الحساب")')
        sections = self.ui.index('EmployeeForm.profileSections(full.details)')
        self.assertLess(account, sections)
        self.assertIn('data-profile-payslip', self.ui)


if __name__ == '__main__':
    unittest.main()

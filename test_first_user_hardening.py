"""First-real-user hardening (owner-approved plan 2026-12-26).

Critical: routed_requests crash on leave/loans pages, duplicate loans.
Medium: drafts, Arabic digits + field errors, retry, named confirms.
Simple: empty-home first step, rejection messages naming field/limit.
Synthetic data only.
"""
import tempfile
import unittest
from pathlib import Path

import approvals
import core
import employee_details
import idempotency
import loans
import validation

ROOT = Path(__file__).parent


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = Path(self.tmp.name) / 'test.db'
        core.bootstrap(self.p, 'admin', 'very-long-password')
        self.c = core.connect(self.p)
        self.admin = self.c.execute('SELECT * FROM users').fetchone()
        self.e = core.add_employee(
            self.c, self.admin,
            {'number': '1', 'name': 'أحمد اختبار', 'department': 'HR',
             'base': 500000, 'allowance': 0})
        self.emp = self.user('emp', 'employee', self.e)
        self.fin = self.user('fin', 'finance')
        self.hr = self.user('hr', 'hr')

    def user(self, name, role, employee=None):
        uid = core.add_user(self.c, self.admin,
                            {'username': name, 'role': role,
                             'employee': employee,
                             'password': 'very-long-password'})
        return self.c.execute(
            'SELECT * FROM users WHERE id=?', (uid,)).fetchone()

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()


class RoutedRequestsTest(Base):
    def test_leave_and_loans_sections_carry_routed_requests(self):
        leave_id = core.leave(self.c, self.emp,
                              {'start': '2027-01-03', 'end': '2027-01-04',
                               'note': 'x'})
        loan_id = loans.request(
            self.c, self.emp,
            {'principal': 10000, 'months': 2, 'first_period': '2027-02',
             'reason': 'حاجة'})
        for kind, target in (('leave', leave_id), ('loan', loan_id)):
            self.c.execute(
                'INSERT INTO approval_cases'
                '(org,kind,target,employee,creator,manager) '
                'VALUES (?,?,?,?,?,?)',
                (self.admin['org'], kind, target, self.e,
                 self.emp['id'], self.e))
        # Opening leave (time) / loans (payroll) before approvals (work)
        # must not crash and must carry routed ids.
        time_state = core.snapshot_section(self.c, self.hr, 'time')
        self.assertIn(leave_id, time_state['routed_requests']['leave'])
        payroll_state = core.snapshot_section(self.c, self.fin, 'payroll')
        self.assertIn(loan_id, payroll_state['routed_requests']['loan'])
        self.assertEqual(approvals.routed_requests(self.c, self.admin),
                         {'leave': [leave_id], 'loan': [loan_id]})

    def test_frontend_guards_routed_requests(self):
        js = (ROOT / 'static/app.js').read_text()
        self.assertIn("state.routed_requests?.leave||[]", js)
        self.assertIn("state.routed_requests?.loan||[]", js)
        self.assertNotIn('state.routed_requests.leave.includes', js)
        self.assertNotIn('state.routed_requests.loan.includes', js)


class DuplicateTest(Base):
    def loan(self, **kw):
        d = {'principal': 5000000, 'months': 10,
             'first_period': '2027-03', 'reason': 'سيارة'}
        d.update(kw)
        return loans.request(self.c, self.emp, d)

    def test_identical_pending_loan_not_duplicated(self):
        first = self.loan()
        for _ in range(2):
            with self.assertRaises(core.Error) as ctx:
                self.loan()
            self.assertIn('متماثل', str(ctx.exception))
        self.assertEqual(
            self.c.execute('SELECT count(*) FROM loans').fetchone()[0], 1)
        # A different loan is legitimate.
        self.assertNotEqual(self.loan(principal=6000000), first)
        # After rejection the same request may be sent again.
        loans.decide(self.c, self.fin,
                     {'id': first, 'status': 'rejected', 'note': 'لا'})
        self.assertTrue(self.loan())

    def test_idempotency_replay_and_conflict(self):
        data = {'principal': 100}
        self.assertIsNone(idempotency.replay(
            self.c, self.emp, '/api/loans', 'key-12345678', data))
        idempotency.store(self.c, self.emp, '/api/loans',
                          'key-12345678', data, {'id': 7, 'result': 7})
        self.assertEqual(idempotency.replay(
            self.c, self.emp, '/api/loans', 'key-12345678', data),
            {'id': 7, 'result': 7})
        with self.assertRaises(core.Error):
            idempotency.replay(self.c, self.emp, '/api/loans',
                               'key-12345678', {'principal': 200})
        # Read-only routes are never replayed; other users never replay.
        self.assertIsNone(idempotency.replay(
            self.c, self.emp, '/api/ui/data', 'key-12345678', data))
        self.assertIsNone(idempotency.replay(
            self.c, self.fin, '/api/loans', 'key-12345678', data))
        with self.assertRaises(core.Error):
            idempotency.extract({'_idem': 'bad key!'})


class ArabicDigitsAndFieldErrorsTest(Base):
    def test_loan_amount_arabic_digits(self):
        i = loans.request(self.c, self.emp,
                          {'principal': '٥٠٠٠٠', 'months': '٥',
                           'first_period': '٢٠٢٧-٠٣', 'reason': 'اختبار'})
        row = self.c.execute(
            'SELECT principal,months,first_period FROM loans WHERE id=?',
            (i,)).fetchone()
        self.assertEqual(tuple(row), (50000, 5, '2027-03'))

    def test_salary_arabic_digits(self):
        self.assertEqual(
            employee_details.riyals_to_halalas('٧٠٠٠', 'base_sar'), 700000)
        self.assertEqual(core.nonnegative('٧٠٠٠', field='base'), 7000)

    def test_field_errors_named(self):
        cases = [
            ({'principal': '-٥', 'months': 5, 'first_period': '2027-03',
              'reason': 'x'}, 'principal'),
            ({'principal': '', 'months': 5, 'first_period': '2027-03',
              'reason': 'x'}, 'principal'),
            ({'principal': 'abc', 'months': 5, 'first_period': '2027-03',
              'reason': 'x'}, 'principal'),
            ({'principal': 1000, 'months': 'x', 'first_period': '2027-03',
              'reason': 'x'}, 'months'),
            ({'principal': 1000, 'months': 5, 'first_period': '2027-03',
              'reason': ''}, 'reason'),
        ]
        for data, field in cases:
            with self.assertRaises(core.Error) as ctx:
                loans.request(self.c, self.emp, data)
            self.assertEqual(ctx.exception.field, field, data)

    def test_name_limit_names_field_and_limit(self):
        with self.assertRaises(core.Error) as ctx:
            validation.text({'name': 'ا' * 300}, 'name', limit=150)
        self.assertEqual(ctx.exception.field, 'name')
        self.assertIn('الاسم', str(ctx.exception))
        self.assertIn('150', str(ctx.exception))

    def test_payload_normalization_keeps_passwords(self):
        out = idempotency.normalize_payload(
            {'username': '١٢٣', 'password': '١٢٣', 'nested': {'n': '٤٥'}})
        self.assertEqual(out['username'], '123')
        self.assertEqual(out['password'], '١٢٣')
        self.assertEqual(out['nested']['n'], '45')


class FrontendHardeningTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = (ROOT / 'static/app.js').read_text()
        cls.ui = (ROOT / 'static/ui.js').read_text()
        cls.reports = (ROOT / 'static/views/reports.js').read_text()

    def test_drafts_session_storage_no_secrets(self):
        self.assertIn('sessionStorage.setItem(draftKey(f)', self.app)
        self.assertIn('restoreDraft(f)', self.app)
        self.assertIn('clearDraft(f)', self.app)
        self.assertIn("draftSkip", self.app)
        self.assertIn("/password|code|token|card|iban/i", self.app)
        self.assertNotIn('localStorage', self.app)

    def test_retry_and_busy_and_idem(self):
        self.assertIn('إعادة المحاولة', self.app)
        self.assertIn('err.network=true', self.app)
        self.assertIn('_idem:idem', self.app)
        self.assertIn('جارٍ الإرسال…', self.app)
        self.assertIn('btn.disabled=true', self.app)
        self.assertIn('AbortController', self.reports)
        self.assertIn('60000', self.ui)  # Excel export timeout

    def test_named_confirmations(self):
        self.assertIn('اعتماد نهائي لصرف مسير', self.app)
        self.assertIn('إجمالي صافي', self.app)
        self.assertIn('حذف قاعدة «', self.app)
        self.assertIn('سيتعطل حسابه وجلساته فورًا', self.app)

    def test_empty_home_first_step(self):
        self.assertIn('أضف أول موظف', self.ui)
        self.assertIn('لا توجد سجلات بعد. أضف أول سجل', self.ui)


if __name__ == '__main__':
    unittest.main()

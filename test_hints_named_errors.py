"""Owner directive 2026-12-29 regressions.

1. Explanations only behind "!" hints (single hintify mechanism).
2. Every rejection names the field, the reason and the limit/required
   value, and carries field= so the UI shows it under the field.
   No generic "بيانات غير صالحة" anywhere in server or UI sources.
3. Loan amount is entered in riyals; the server converts to halalas.
"""
import re
import tempfile
import unittest
from pathlib import Path

import core
import loans

ROOT = Path(__file__).parent


class LoanRiyalsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = Path(self.tmp.name) / 'test.db'
        core.bootstrap(self.p, 'admin', 'very-long-password')
        self.c = core.connect(self.p)
        self.admin = self.c.execute('SELECT * FROM users').fetchone()
        self.e = core.add_employee(
            self.c, self.admin,
            {'number': '1', 'name': 'Test', 'department': 'HR',
             'base': 500000, 'allowance': 100000})
        uid = core.add_user(
            self.c, self.admin,
            {'username': 'emp', 'role': 'employee', 'employee': self.e,
             'password': 'very-long-password'})
        self.emp = self.c.execute(
            'SELECT * FROM users WHERE id=?', (uid,)).fetchone()

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()

    def test_owner_case_5000_riyals_5_installments(self):
        # Owner case: 5000 (riyals), 5 installments, reason "ضروريه".
        i = loans.request(self.c, self.emp, {
            'principal_riyals': '5000', 'months': 5,
            'first_period': '2027-02', 'reason': 'ضروريه'})
        row = self.c.execute(
            'SELECT principal,months FROM loans WHERE id=?', (i,)).fetchone()
        self.assertEqual((row['principal'], row['months']), (500000, 5))

    def test_owner_case_december_2026_month_formats(self):
        # Owner case 2026-12-30: 5000 riyals, 5 installments, first
        # installment December 2026, reason «ضروريه» was refused with a
        # generic banner. The browser month input displays
        # "December 2026" and submits "2026-12"; some browsers/locales
        # send the displayed text back. Both must succeed and store
        # the canonical month.
        for first_period in ('2026-12', 'December 2026'):
            i = loans.request(self.c, self.emp, {
                'principal_riyals': '5000', 'months': 5,
                'first_period': first_period, 'reason': 'ضروريه'})
            row = self.c.execute(
                'SELECT principal,months,first_period,reason '
                'FROM loans WHERE id=?', (i,)).fetchone()
            self.assertEqual(
                tuple(row), (500000, 5, '2026-12', 'ضروريه'))
            self.c.execute('DELETE FROM loans WHERE id=?', (i,))
        # A genuinely wrong month is refused naming first_period, so
        # the UI renders it under the field, never a generic banner.
        with self.assertRaises(core.Error) as ctx:
            loans.request(self.c, self.emp, {
                'principal_riyals': '5000', 'months': 5,
                'first_period': 'Smarch 2026', 'reason': 'ضروريه'})
        self.assertEqual(ctx.exception.field, 'first_period')
        self.assertIn('شهر أول قسط', str(ctx.exception))

    def test_riyals_decimal_and_legacy_halalas(self):
        i = loans.request(self.c, self.emp, {
            'principal_riyals': '1250.75', 'months': 2,
            'first_period': '2027-02', 'reason': 'x'})
        self.assertEqual(self.c.execute(
            'SELECT principal FROM loans WHERE id=?', (i,)).fetchone()[0],
            125075)
        j = loans.request(self.c, self.emp, {
            'principal': 100001, 'months': 3,
            'first_period': '2027-03', 'reason': 'legacy'})
        self.assertEqual(self.c.execute(
            'SELECT principal FROM loans WHERE id=?', (j,)).fetchone()[0],
            100001)

    def test_every_loan_rejection_names_its_field(self):
        cases = [
            ({'principal_riyals': '', 'months': 5,
              'first_period': '2027-02', 'reason': 'x'}, 'principal'),
            ({'principal_riyals': 'abc', 'months': 5,
              'first_period': '2027-02', 'reason': 'x'}, 'principal'),
            ({'principal_riyals': '0', 'months': 5,
              'first_period': '2027-02', 'reason': 'x'}, 'principal'),
            ({'principal_riyals': '-10', 'months': 5,
              'first_period': '2027-02', 'reason': 'x'}, 'principal'),
            ({'principal_riyals': '10.001', 'months': 5,
              'first_period': '2027-02', 'reason': 'x'}, 'principal'),
            ({'principal_riyals': '0.03', 'months': 5,
              'first_period': '2027-02', 'reason': 'x'}, 'principal'),
            ({'principal_riyals': '5000', 'months': 0,
              'first_period': '2027-02', 'reason': 'x'}, 'months'),
            ({'principal_riyals': '5000', 'months': 61,
              'first_period': '2027-02', 'reason': 'x'}, 'months'),
            ({'principal_riyals': '5000', 'months': 5,
              'first_period': '', 'reason': 'x'}, 'first_period'),
            ({'principal_riyals': '5000', 'months': 5,
              'first_period': '2027-13', 'reason': 'x'}, 'first_period'),
            ({'principal_riyals': '5000', 'months': 5,
              'reason': 'x'}, 'first_period'),
            ({'principal_riyals': '5000', 'months': 5,
              'first_period': '2027-02', 'reason': ''}, 'reason'),
            ({'principal_riyals': '5000', 'months': 5,
              'first_period': '2027-02', 'reason': 'x' * 501}, 'reason'),
        ]
        for payload, field in cases:
            with self.subTest(field=field, payload=payload):
                with self.assertRaises(core.Error) as ctx:
                    loans.request(self.c, self.emp, payload)
                self.assertEqual(ctx.exception.field, field)
                self.assertIn(':', str(ctx.exception))
                self.assertNotIn('غير صال', str(ctx.exception))


class NoGenericRejectionTest(unittest.TestCase):
    GENERIC = ('بيانات غير صالحة', 'طلب غير صالح', 'بيانات الدخول غير صحيحة')

    def test_no_generic_rejection_in_server_or_ui_sources(self):
        offenders = []
        for path in sorted(ROOT.glob('*.py')):
            if path.name.startswith('test_'):
                continue
            text = path.read_text(encoding='utf-8')
            for phrase in self.GENERIC:
                if phrase in text:
                    offenders.append(f'{path.name}: {phrase}')
            # No bare "X غير صالح/غير صالحة" validation message remains:
            # every such rejection was rewritten to name field+limit.
            for m in re.finditer(r"Error\(f?'[^']*غير صال[^']*'", text):
                offenders.append(f'{path.name}: {m.group(0)[:80]}')
        for path in [ROOT / 'static/app.js', ROOT / 'static/ui.js',
                     ROOT / 'static/employee-form.js',
                     *sorted((ROOT / 'static/views').glob('*.js'))]:
            text = path.read_text(encoding='utf-8')
            for phrase in self.GENERIC:
                if phrase in text:
                    offenders.append(f'{path.name}: {phrase}')
        self.assertEqual(offenders, [])

    def test_loan_ui_is_riyals_not_halalas(self):
        app = (ROOT / 'static/app.js').read_text(encoding='utf-8')
        self.assertIn('مبلغ السلفة (ريال)', app)
        self.assertIn('principal_riyals', app)
        for path in [ROOT / 'static/app.js',
                     *sorted((ROOT / 'static/views').glob('*.js'))]:
            self.assertNotIn('(هللة)', path.read_text(encoding='utf-8'),
                             path.name)
            self.assertNotIn('بالهللة', path.read_text(encoding='utf-8'),
                             path.name)


class HintMechanismTest(unittest.TestCase):
    def test_single_hint_mechanism_wired_everywhere(self):
        ui = (ROOT / 'static/ui.js').read_text(encoding='utf-8')
        css = (ROOT / 'static/app.css').read_text(encoding='utf-8')
        # One mechanism: hint button + popover + hintify transformer.
        for token in ('function hintify', 'function toggleHint',
                      'function closeHint', 'hint-btn', 'hint-pop',
                      'Escape'):
            self.assertIn(token, ui)
        self.assertIn('.hint-btn', css)
        self.assertIn('.hint-pop', css)
        # Wired into page refresh, dialogs and the login screen, and
        # the page description is a hint beside the heading.
        self.assertIn('hintify($("content"))', ui)
        self.assertIn('hintify($("login"))', ui)
        self.assertIn('attachHint(heading, desc)', ui)
        # Error/success/status/data are never converted into hints.
        self.assertIn('[role=alert]', ui)
        self.assertIn('.field-error', ui)


if __name__ == '__main__':
    unittest.main()

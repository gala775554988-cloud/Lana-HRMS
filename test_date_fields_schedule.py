import tempfile, unittest
from pathlib import Path
import core, loans, validation


class DateFieldsTest(unittest.TestCase):
    def test_month_formats(self):
        for value in ('2026-12', 'December 2026', 'ديسمبر 2026', '12/2026', '2026-12-01'):
            self.assertEqual(
                validation.month_value(value, field='first_period', name='شهر أول قسط'),
                '2026-12')

    def test_date_formats(self):
        for value in ('2026-12-30', '30/12/2026', '30 December 2026',
                      '30 ديسمبر 2026', '٢٠٢٦-١٢-٣٠'):
            self.assertEqual(
                core.date_value(value, 'day', 'التاريخ').isoformat(), '2026-12-30')

    def test_time_formats(self):
        for value in ('17:00', '5:00 PM', '٥:٠٠ م'):
            self.assertEqual(core.time_value(value, 'end', 'الانصراف').strftime('%H:%M'), '17:00')

    def test_named_rejections(self):
        for fn, field in (
                (lambda: core.date_value('31/02/2026', 'day', 'التاريخ'), 'day'),
                (lambda: core.time_value('25:99', 'end', 'الانصراف'), 'end'),
                (lambda: validation.month_value('شهر وهمي 2026', field='first_period', name='شهر أول قسط'), 'first_period')):
            with self.assertRaises(core.Error) as caught:
                fn()
            self.assertEqual(caught.exception.field, field)

    def test_owner_loan_values_and_schedule(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'x.db'
            core.bootstrap(path, 'admin', 'very-long-password')
            c = core.connect(path)
            admin = c.execute('SELECT * FROM users').fetchone()
            emp = core.add_employee(c, admin, {'number': '1', 'name': 'Synthetic',
                                              'department': 'HR', 'base': 500000,
                                              'allowance': 0})
            loan_id = loans.request(c, admin, {
                'employee': emp, 'principal_riyals': '5000', 'months': 5,
                'first_period': 'December 2026', 'reason': 'ضروريه'})
            row = c.execute('SELECT principal,months,first_period FROM loans WHERE id=?',
                            (loan_id,)).fetchone()
            self.assertEqual(tuple(row), (500000, 5, '2026-12'))
            self.assertEqual(
                loans.schedule(500000, 5, '2026-12'),
                [('2026-12', 100000), ('2027-01', 100000), ('2027-02', 100000),
                 ('2027-03', 100000), ('2027-04', 100000)])
            c.close()


if __name__ == '__main__':
    unittest.main()

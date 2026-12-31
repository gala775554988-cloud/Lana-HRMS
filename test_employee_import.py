"""Bulk employee Excel/CSV import + bulk archive/delete (synthetic)."""
import base64
import os
import tempfile
import unittest
from unittest.mock import patch

import core
import employee_import
import reports
import workforce

KEYS = {'MADAR_DATA_KEYS': '{"t1":"%s"}' % base64.b64encode(
    b'0123456789abcdef0123456789abcdef').decode(),
    'MADAR_DATA_ACTIVE_KEY': 't1'}
IBAN = 'SA0380000000608010167519'


def upload(rows, filename='employees.xlsx', headers=None):
    book = reports.xlsx({'title': 't', 'headers': headers or
                         employee_import.HEADERS, 'rows': rows})
    return {'filename': filename,
            'content': base64.b64encode(book).decode()}


def owner_row(name='موظف تجريبي', number=91, identity='1234567890',
              job='مشغّل', dept='العمليات', base=5000, housing=1250,
              other=500, total=6750, iban=IBAN):
    return [name, number, identity, job, dept, 'مدد', base, housing,
            other, total, iban]


OWNER_HEADERS = ['اسم الموظف', 'الرقم الوظيفي', 'رقم الهوية',
                 'مهنة الموظف', 'قسم الموظف', 'نوع التحويل',
                 'الراتب الأساسي', 'بدل السكن', 'بدلات أخرى',
                 'إجمالي الراتب', 'ايبان الموظف']


class EmployeeImport(unittest.TestCase):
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

    def test_owner_format_preview_apply_update_no_duplicate(self):
        data = upload([owner_row(), owner_row(
            'ثانٍ تجريبي', 92, '2234567890', housing='-')],
            headers=OWNER_HEADERS)
        preview = employee_import.preview(self.c, self.admin, data)
        self.assertEqual(preview['counts'],
                         {'create': 2, 'update': 0, 'error': 0})
        result = employee_import.apply(self.c, self.admin, data)
        self.assertEqual(len(result['created']), 2)
        self.assertTrue(all(r['account_created']
                            for r in result['created']))
        row = self.c.execute('SELECT * FROM employees WHERE number=?',
                             ('91',)).fetchone()
        self.assertEqual((row['base'], row['allowance']), (500000, 175000))
        self.assertTrue(self.c.execute(
            'SELECT 1 FROM activation_codes WHERE org=?',
            (self.admin['org'],)).fetchone())
        # Re-upload with a changed department: update in place, no dup.
        data2 = upload([owner_row(dept='الصيانة')], headers=OWNER_HEADERS)
        preview2 = employee_import.preview(self.c, self.admin, data2)
        self.assertEqual(preview2['counts']['update'], 1)
        employee_import.apply(self.c, self.admin, data2)
        self.assertEqual(self.c.execute(
            'SELECT COUNT(*) FROM employees WHERE org=?',
            (self.admin['org'],)).fetchone()[0], 2)
        self.assertEqual(self.c.execute(
            'SELECT department FROM employees WHERE number=?',
            ('91',)).fetchone()[0], 'الصيانة')

    def test_errors_named_by_row_and_field_and_csv_arabic(self):
        csv_text = ('اسم الموظف,الرقم الوظيفي,رقم الهوية,مهنة الموظف,'
                    'قسم الموظف,نوع التحويل,الراتب الأساسي,بدل السكن,'
                    'بدلات أخرى,إجمالي الراتب,ايبان الموظف\n'
                    'تجريبي,٩٣,٣٢٣٤٥٦٧٨٩٠,مشغّل,العمليات,مدد,٥٠٠٠,'
                    '١٠٠٠,٠,٦٠٠٠,' + IBAN + '\n'
                    'خاطئ,94,123,مشغّل,العمليات,مدد,5000,0,0,5000,\n')
        data = {'filename': 'e.csv', 'content': base64.b64encode(
            csv_text.encode('utf-8-sig')).decode()}
        preview = employee_import.preview(self.c, self.admin, data)
        self.assertEqual(preview['counts'],
                         {'create': 1, 'update': 0, 'error': 1})
        bad = [r for r in preview['rows'] if r['action'] == 'error'][0]
        self.assertEqual(bad['line'], 3)
        self.assertIn('الهوية', bad['errors'][0]['field'])
        result = employee_import.apply(self.c, self.admin, data)
        self.assertEqual(len(result['created']), 1)
        self.assertEqual(len(result['failed']), 1)

    def test_hr_cannot_import_salary_and_template_export_roundtrip(self):
        uid = self.c.execute(
            "INSERT INTO users(org,username,password,role) VALUES "
            "(?,?,?,'hr')", (self.admin['org'], 'hr1',
                             core.password_hash('hr-long-password'))
            ).lastrowid
        hr = self.c.execute('SELECT * FROM users WHERE id=?',
                            (uid,)).fetchone()
        preview = employee_import.preview(
            self.c, hr, upload([owner_row()], headers=OWNER_HEADERS))
        self.assertEqual(preview['counts']['error'], 1)
        self.assertIn('الرواتب', preview['rows'][0]['errors'][0]['reason'])
        with self.assertRaises(core.Error):
            employee_import.preview(self.c, {'role': 'employee',
                                             'org': 1, 'id': 9,
                                             'employee': 1},
                                    upload([owner_row()],
                                           headers=OWNER_HEADERS))
        template = employee_import.template(self.c, self.admin)
        self.assertTrue(template.startswith(b'PK'))
        employee_import.apply(self.c, self.admin,
                              upload([owner_row()], headers=OWNER_HEADERS))
        exported = employee_import.export(self.c, self.admin)
        data = {'filename': 'export.xlsx',
                'content': base64.b64encode(exported).decode()}
        preview = employee_import.preview(self.c, self.admin, data)
        self.assertEqual(preview['counts'],
                         {'create': 0, 'update': 1, 'error': 0})

    def test_bulk_archive_and_delete_guards(self):
        employee_import.apply(self.c, self.admin, upload(
            [owner_row(), owner_row('ثانٍ', 92, '2234567890')],
            headers=OWNER_HEADERS))
        ids = [r[0] for r in self.c.execute(
            'SELECT id FROM employees ORDER BY id')]
        result = workforce.bulk_archive(
            self.c, self.admin, {'ids': ids, 'reason': 'تجربة'})
        self.assertEqual(len(result['done']), 2)
        self.assertEqual(self.c.execute(
            'SELECT COUNT(*) FROM employees WHERE active=1').fetchone()[0],
            0)
        # Self / last-admin guards.
        mine = employee_import.apply(self.c, self.admin, upload(
            [owner_row('مدير تجريبي', 95, '5234567890')],
            headers=OWNER_HEADERS))['created'][0]
        self.c.execute("UPDATE users SET role='admin' WHERE employee=?",
                       (mine['id'],))
        actor = self.c.execute('SELECT * FROM users WHERE employee=?',
                               (mine['id'],)).fetchone()
        result = workforce.bulk_archive(
            self.c, actor, {'ids': [mine['id']], 'reason': 'تجربة'})
        self.assertEqual(len(result['failed']), 1)
        self.assertIn('نفسك', result['failed'][0]['reason'])
        # Delete: clean employee goes, one with a contract is refused.
        clean = employee_import.apply(self.c, self.admin, upload(
            [owner_row('للحذف', 96, '6234567890', iban='')],
            headers=OWNER_HEADERS))['created'][0]
        result = workforce.bulk_delete(
            self.c, self.admin, {'ids': [clean['id'], ids[0]],
                                 'reason': 'تجربة'})
        self.assertEqual([d['id'] for d in result['done']], [clean['id']])
        self.assertEqual(len(result['failed']), 1)  # archived has history

    def test_delete_admin_only_archive_stays_for_hr(self):
        # Owner rule: hard delete is system-admin only (HR and HR
        # manager refused server-side); archive/selection stay for HR.
        created = employee_import.apply(self.c, self.admin, upload(
            [owner_row('هدف تجريبي', 97, '7234567890', iban='')],
            headers=OWNER_HEADERS))['created'][0]
        for system_role in (None, 'hr_manager'):
            hr = dict(self.admin)
            hr['role'] = 'hr'
            hr['system_role'] = system_role
            with self.assertRaises(core.Error):
                workforce.bulk_delete(
                    self.c, hr, {'ids': [created['id']],
                                 'reason': 'تجربة'})
        self.assertEqual(self.c.execute(
            'SELECT COUNT(*) FROM employees WHERE id=?',
            (created['id'],)).fetchone()[0], 1)
        hr = dict(self.admin)
        hr['role'] = 'hr'
        result = workforce.bulk_archive(
            self.c, hr, {'ids': [created['id']], 'reason': 'تجربة'})
        self.assertEqual(len(result['done']), 1)


if __name__ == '__main__':
    unittest.main()

"""قسم المستشفيات: عزل نطاق، نقل بسجل، فلتر، رفع جماعي، أرشفة.

بيانات اصطناعية فقط.
"""
import base64
import os
import tempfile
import unittest
from unittest.mock import patch

import core
import employee_import
import hospitals
import reports
import ui_workspace

KEYS = {'MADAR_DATA_KEYS': '{"t1":"%s"}' % base64.b64encode(
    b'0123456789abcdef0123456789abcdef').decode(),
    'MADAR_DATA_ACTIVE_KEY': 't1'}
PASSWORD = 'synthetic-long-password-1'


class HospitalsTest(unittest.TestCase):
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
        for key, name in [('mgr_a', 'مدير مستشفى أ الوهمي'),
                          ('sup_a', 'مشرف أ الوهمي'),
                          ('emp_a', 'موظف أ الوهمي'),
                          ('mgr_b', 'مدير مستشفى ب الوهمي'),
                          ('emp_b', 'موظف ب الوهمي')]:
            self.emp[key] = core.add_employee(self.c, self.admin, {
                'number': key.upper(), 'name': name,
                'department': 'التمريض', 'base': 500000})
        self.ha = hospitals.create(self.c, self.admin, {
            'code': 'HOSP-A', 'name': 'مستشفى وهمي أ', 'city': 'الرياض',
            'manager_employee': self.emp['mgr_a'], 'beds': 40,
            'odoo_branch_ref': 'ODOO-BRANCH-A'})['id']
        self.hb = hospitals.create(self.c, self.admin, {
            'code': 'HOSP-B', 'name': 'مستشفى وهمي ب', 'city': 'جدة',
            'manager_employee': self.emp['mgr_b']})['id']
        self.da = hospitals.department_create(
            self.c, self.admin, {'hospital': self.ha,
                                 'name': 'غسيل الكلى'})['id']
        self.db_ = hospitals.department_create(
            self.c, self.admin, {'hospital': self.hb,
                                 'name': 'الطوارئ'})['id']
        for key in ('mgr_a', 'sup_a', 'emp_a'):
            hospitals.assign(self.c, self.admin, {
                'employee': self.emp[key], 'hospital': self.ha,
                'hospital_department': self.da})
        for key in ('mgr_b', 'emp_b'):
            hospitals.assign(self.c, self.admin, {
                'employee': self.emp[key], 'hospital': self.hb,
                'hospital_department': self.db_})
        # سلسلة إشراف: مدير أ ← مشرف أ ← موظف أ
        import structure
        branch = structure.branch(self.c, self.admin, {
            'code': 'BR1', 'name': 'فرع وهمي', 'city': 'الرياض'})
        dept = structure.department(self.c, self.admin, {
            'branch': branch, 'name': 'غسيل الكلى'})
        pos = structure.position(self.c, self.admin, {
            'department': dept, 'title': 'أخصائي'})
        structure.assign(self.c, self.admin, {
            'employee': self.emp['sup_a'], 'position': pos,
            'manager': self.emp['mgr_a']})
        structure.assign(self.c, self.admin, {
            'employee': self.emp['emp_a'], 'position': pos,
            'manager': self.emp['sup_a']})
        self.users = {'admin': self.admin}
        for username, role, emp_key in [
                ('hrm', 'hr_manager', None), ('hr1', 'hr', None),
                ('fin1', 'finance', None), ('pay1', 'payroll', None),
                ('mgra', 'manager', 'mgr_a'),
                ('supa', 'supervisor', 'sup_a'),
                ('empa', 'employee', 'emp_a')]:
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

    def test_scope_isolation_per_role(self):
        for role in ('admin', 'hr_manager', 'hr', 'finance', 'payroll'):
            names = {h['name'] for h in
                     hospitals.snapshot(self.c, self.users[role])
                     ['hospitals']}
            self.assertEqual(names, {'مستشفى وهمي أ', 'مستشفى وهمي ب'}, role)
        for role in ('manager', 'supervisor', 'employee'):
            names = {h['name'] for h in
                     hospitals.snapshot(self.c, self.users[role])
                     ['hospitals']}
            self.assertEqual(names, {'مستشفى وهمي أ'}, role)
            with self.assertRaises(core.Error) as ctx:
                hospitals.detail(self.c, self.users[role], {'id': self.hb})
            self.assertIn('خارج نطاقك', str(ctx.exception), role)
        # الموظف يرى نفسه فقط في تفاصيل مستشفاه
        detail = hospitals.detail(self.c, self.users['employee'],
                                  {'id': self.ha})
        self.assertEqual([e['id'] for e in detail['staff']],
                         [self.emp['emp_a']])

    def test_scoped_grant_restricts_hr(self):
        hospitals.set_scope(self.c, self.admin, {
            'user_id': self.users['hr']['id'], 'hospital_ids': [self.ha]})
        names = {h['name'] for h in
                 hospitals.snapshot(self.c, self.users['hr'])['hospitals']}
        self.assertEqual(names, {'مستشفى وهمي أ'})
        with self.assertRaises(core.Error):
            hospitals.detail(self.c, self.users['hr'], {'id': self.hb})
        with self.assertRaises(core.Error):
            hospitals.assign(self.c, self.users['hr'], {
                'employee': self.emp['emp_b'], 'hospital': self.ha,
                'reason': 'نقل'})
        hospitals.set_scope(self.c, self.admin, {
            'user_id': self.users['hr']['id'], 'hospital_ids': []})
        self.assertEqual(len(hospitals.snapshot(
            self.c, self.users['hr'])['hospitals']), 2)

    def test_transfer_keeps_history(self):
        hospitals.assign(self.c, self.admin, {
            'employee': self.emp['emp_a'], 'hospital': self.hb,
            'hospital_department': self.db_, 'reason': 'احتياج تشغيلي',
            'effective_date': '2026-12-31'})
        rows = self.c.execute(
            'SELECT from_hospital,to_hospital,reason,approved_by FROM '
            'hospital_transfers WHERE employee=? ORDER BY id',
            (self.emp['emp_a'],)).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[1][0], rows[1][1]), (self.ha, self.hb))
        self.assertEqual(rows[1][2], 'احتياج تشغيلي')
        self.assertEqual(rows[1][3], self.admin['id'])
        with self.assertRaises(core.Error):  # نقل بلا سبب
            hospitals.assign(self.c, self.admin, {
                'employee': self.emp['emp_a'], 'hospital': self.ha})

    def test_filter_and_dataset_and_payroll_grouping(self):
        rows = hospitals.filter_employees(
            self.c, self.admin, {'hospital': self.ha})['rows']
        self.assertEqual({r['id'] for r in rows},
                         {self.emp[k] for k in ('mgr_a', 'sup_a', 'emp_a')})
        data = ui_workspace.dataset(self.c, self.admin, {
            'resource': 'employees', 'hospital': self.hb})
        self.assertEqual({r['id'] for r in data['rows']},
                         {self.emp['mgr_b'], self.emp['emp_b']})
        self.assertTrue(all(r['hospital'] == 'مستشفى وهمي ب'
                            for r in data['rows']))
        with self.assertRaises(core.Error):
            ui_workspace.dataset(self.c, self.users['manager'], {
                'resource': 'employees', 'hospital': self.hb})
        core.draft(self.c, self.admin, {'period': '2026-12'})
        groups = {g['hospital_name']: g for g in
                  hospitals.payroll_by_hospital(self.c, self.users['finance'])}
        self.assertEqual(groups['مستشفى وهمي أ']['employees'], 3)
        self.assertEqual(groups['مستشفى وهمي ب']['employees'], 2)
        self.assertGreater(groups['مستشفى وهمي أ']['net'], 0)

    def test_archive_bulk_named_outcomes(self):
        result = hospitals.archive_bulk(self.c, self.admin, {
            'ids': [self.ha, self.hb], 'active': False})
        self.assertEqual(result['done'], [])
        self.assertEqual(len(result['failed']), 2)
        self.assertIn('موظف نشط', result['failed'][0]['reason'])
        empty = hospitals.create(self.c, self.admin, {
            'code': 'HOSP-C', 'name': 'مستشفى وهمي ج'})['id']
        result = hospitals.archive_bulk(self.c, self.admin, {
            'ids': [empty], 'active': False})
        self.assertEqual(result['done'],
                         [{'id': empty, 'name': 'مستشفى وهمي ج'}])
        with self.assertRaises(core.Error):
            hospitals.assign(self.c, self.admin, {
                'employee': self.emp['emp_a'], 'hospital': empty,
                'reason': 'نقل'})

    def _upload(self, rows):
        headers = ['اسم الموظف', 'الرقم الوظيفي', 'رقم الهوية',
                   'قسم الموظف', 'المستشفى', 'قسم المستشفى']
        book = reports.xlsx({'title': 't', 'headers': headers,
                             'rows': rows})
        return {'filename': 'employees.xlsx',
                'content': base64.b64encode(book).decode()}

    def test_bulk_import_hospital_column(self):
        data = self._upload([
            ['موظف رفع وهمي', 'IMP1', '1234567890', 'غسيل الكلى',
             'مستشفى وهمي أ', 'غسيل الكلى'],
            ['موظف مرفوض وهمي', 'IMP2', '2234567890', 'التمريض',
             'مستشفى غير موجود', 'التمريض'],
        ])
        preview = employee_import.preview(self.c, self.admin, data)
        self.assertEqual(preview['counts'],
                         {'create': 1, 'update': 0, 'error': 1})
        error = [r for r in preview['rows'] if r['action'] == 'error'][0]
        self.assertEqual(error['line'], 3)
        self.assertIn('غير موجود', error['errors'][0]['reason'])
        result = employee_import.apply(self.c, self.admin, data)
        self.assertEqual(result['counts']['create'], 1)
        self.assertEqual(result['counts']['error'], 1)
        link = self.c.execute(
            'SELECT eh.hospital FROM employee_hospital eh JOIN employees e '
            'ON e.id=eh.employee WHERE e.number=?', ('IMP1',)).fetchone()
        self.assertEqual(link[0], self.ha)
        # إنشاء الناقص خيار صريح فقط
        result = employee_import.apply(
            self.c, self.admin,
            {**data, 'create_missing_hospitals': True})
        self.assertEqual(result['counts']['error'], 0)
        self.assertIsNotNone(hospitals.by_name_or_code(
            self.c, self.admin['org'], 'مستشفى غير موجود'))

    def test_duplicate_code_and_department_mismatch_named(self):
        with self.assertRaises(core.Error) as ctx:
            hospitals.create(self.c, self.admin, {
                'code': 'HOSP-A', 'name': 'مكرر'})
        self.assertIn('مستخدم', str(ctx.exception))
        with self.assertRaises(core.Error) as ctx:
            hospitals.assign(self.c, self.admin, {
                'employee': self.emp['emp_b'], 'hospital': self.ha,
                'hospital_department': self.db_, 'reason': 'نقل'})
        self.assertIn('ليس من أقسام', str(ctx.exception))


if __name__ == '__main__':
    unittest.main()

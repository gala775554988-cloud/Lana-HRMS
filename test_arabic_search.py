"""Tolerant Arabic search: أإآ/ة/ى folding, diacritics, tatweel.

Synthetic data only. Covers the global search, the dataset lists
(employees SQL-scoped + attendance in-memory) and the role picker,
plus Latin case and digit search staying intact and tenant isolation.
"""
import os
import tempfile
import unittest

import core
import role_scope
import text_search
import ui_workspace
import workforce


class Normalize(unittest.TestCase):
    def test_folding_rules(self):
        self.assertEqual(text_search.normalize('أحمد'), 'احمد')
        self.assertEqual(text_search.normalize('إبراهيم'), 'ابراهيم')
        self.assertEqual(text_search.normalize('آدم'), 'ادم')
        self.assertEqual(text_search.normalize('فاطمة'), 'فاطمه')
        self.assertEqual(text_search.normalize('موسى'), 'موسي')
        self.assertEqual(text_search.normalize('مُحَمَّد'), 'محمد')
        self.assertEqual(text_search.normalize('ســارة'), 'ساره')
        self.assertEqual(text_search.normalize('John SMITH'), 'john smith')
        self.assertEqual(text_search.normalize('EMP-١٠٦'), 'emp-106')
        self.assertEqual(text_search.normalize(None), '')
        self.assertEqual(text_search.normalize(106), '106')


class ArabicSearch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, 't.db')
        core.initialize(self.db)
        core.bootstrap(self.db, 'admin', 'initial-long-password')
        self.c = core.connect(self.db)
        self.admin = self.c.execute(
            "SELECT * FROM users WHERE username='admin'").fetchone()
        self.ids = {}
        people = [
            ('ahmad', 'EMP-101', 'أحمد الشريف', 'الإدارة', 7000),
            ('fatima', 'EMP-102', 'فاطمة الزهراء', 'الموارد البشرية', 8000),
            ('musa', 'EMP-103', 'موسى الحربي', 'العمليات', 6000),
            ('mohammed', 'EMP-104', 'مُحَمَّد النور', 'العمليات', 6500),
            ('sara', 'EMP-105', 'ســارة خالد', 'الإدارة', 5500),
            ('john', 'EMP-106', 'John Smith', 'Operations', 9000),
            ('ibrahim', 'EMP-107', 'إبراهيم آدم', 'المالية', 7500),
        ]
        for key, number, name, department, base in people:
            self.ids[key] = core.add_employee(self.c, self.admin, {
                'number': number, 'name': name, 'department': department,
                'base': base, 'balance': 21})
        # Six more أحمدs so a tolerant search still pages correctly.
        for i in range(1, 7):
            core.add_employee(self.c, self.admin, {
                'number': f'EMP-20{i}', 'name': f'أحمد رقم {i}',
                'department': 'العمليات', 'base': 1000, 'balance': 21})
        # Same folded name in another tenant: must never leak across.
        other = self.c.execute(
            "INSERT INTO organizations(name) VALUES ('Tenant B')").lastrowid
        other_admin_id = self.c.execute(
            "INSERT INTO users(org,username,password,role) "
            "VALUES (?,?,?,'admin')",
            (other, 'admin-b',
             core.password_hash('synthetic-password-only'))).lastrowid
        other_admin = self.c.execute(
            'SELECT * FROM users WHERE id=?', (other_admin_id,)).fetchone()
        core.add_employee(self.c, other_admin, {
            'number': 'EMP-101', 'name': 'أحمد غريب',
            'department': 'الإدارة', 'base': 1, 'balance': 21})
        # Username with Latin case for the role picker.
        core.add_user(self.c, self.admin, {
            'username': 'Ahmad101', 'password': 'synthetic-password-only',
            'role': 'employee', 'employee': self.ids['ahmad']})
        workforce.attendance(self.c, self.admin, {
            'employee': self.ids['fatima'], 'day': '2026-01-05',
            'arrival': '09:00', 'departure': '17:00'})
        self.c.commit()

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()

    def global_titles(self, query):
        result = ui_workspace.search(self.c, self.admin, {'query': query})
        return [r['title'] for r in result['results']]

    def dataset_names(self, query, resource='employees', **extra):
        result = ui_workspace.dataset(
            self.c, self.admin,
            {'resource': resource, 'search': query, **extra})
        return result, [r['name'] for r in result['rows']]

    def test_global_search_folds_variants(self):
        self.assertIn('أحمد الشريف', self.global_titles('احمد'))
        self.assertIn('فاطمة الزهراء', self.global_titles('فاطمه'))
        self.assertIn('موسى الحربي', self.global_titles('موسي'))
        self.assertIn('مُحَمَّد النور', self.global_titles('محمد'))
        self.assertIn('ســارة خالد', self.global_titles('ساره'))
        self.assertIn('إبراهيم آدم', self.global_titles('ابراهيم'))
        self.assertIn('إبراهيم آدم', self.global_titles('ادم'))
        # Query carrying diacritics/tatweel finds the plain stored name.
        self.assertIn('فاطمة الزهراء', self.global_titles('فَاطِمَة'))
        self.assertIn('موسى الحربي', self.global_titles('مــوسى'))
        # Department and position-style text fold too.
        self.assertIn('الإدارة', self.global_titles('الاداره'))

    def test_global_search_latin_digits_and_isolation(self):
        self.assertIn('John Smith', self.global_titles('JOHN'))
        self.assertIn('John Smith', self.global_titles('smith'))
        self.assertIn('John Smith', self.global_titles('EMP-106'))
        self.assertIn('John Smith', self.global_titles('١٠٦'))
        self.assertNotIn('أحمد غريب', self.global_titles('احمد'))
        self.assertEqual(self.global_titles('ززز'), [])

    def test_dataset_employees_folds_variants(self):
        for query, expected in [
                ('احمد الشريف', 'أحمد الشريف'),
                ('فاطمه', 'فاطمة الزهراء'),
                ('موسي', 'موسى الحربي'),
                ('محمد', 'مُحَمَّد النور'),
                ('ساره', 'ســارة خالد'),
                ('ابراهيم ادم', 'إبراهيم آدم'),
                ('JOHN', 'John Smith'),
                ('emp-106', 'John Smith'),
                ('١٠٢', 'فاطمة الزهراء')]:
            with self.subTest(query=query):
                result, names = self.dataset_names(query)
                self.assertEqual(names, [expected])
                self.assertEqual(result['total'], 1)
        # Tenant isolation and no-match stay exact.
        _, names = self.dataset_names('غريب')
        self.assertEqual(names, [])
        result, names = self.dataset_names('ززز')
        self.assertEqual((result['total'], names), (0, []))

    def test_dataset_search_totals_paging_and_export(self):
        result, _ = self.dataset_names('فاطمه')
        self.assertEqual(result['totals'].get('base'), 8000)
        page0, names0 = self.dataset_names('احمد', size=5, page=0)
        page1, names1 = self.dataset_names('احمد', size=5, page=1)
        self.assertEqual(page0['total'], 7)
        self.assertEqual(len(names0), 5)
        self.assertEqual(len(names1), 2)
        self.assertFalse(set(names0) & set(names1))
        exported = ui_workspace.dataset(
            self.c, self.admin, {'resource': 'employees', 'search': 'احمد'},
            export=True)
        self.assertEqual(exported['total'], 7)
        self.assertEqual(len(exported['rows']), 7)

    def test_dataset_attendance_folds_variants(self):
        result, names = self.dataset_names('فاطمه', resource='attendance')
        self.assertEqual(names, ['فاطمة الزهراء'])
        self.assertEqual(result['total'], 1)
        _, names = self.dataset_names('احمد', resource='attendance')
        self.assertEqual(names, [])

    def test_role_picker_folds_variants(self):
        def picker(query, **extra):
            return role_scope.search_employees(
                self.c, self.admin, {'q': query, **extra})
        self.assertEqual(picker('فاطمه')['rows'][0]['name'],
                         'فاطمة الزهراء')
        self.assertEqual(picker('موسي')['total'], 1)
        self.assertEqual(picker('محمد')['rows'][0]['name'], 'مُحَمَّد النور')
        self.assertEqual(picker('احمد')['total'], 7)
        self.assertEqual(picker('ahmad101')['rows'][0]['name'],
                         'أحمد الشريف')
        self.assertEqual(picker('EMP-106')['rows'][0]['name'], 'John Smith')
        self.assertEqual(picker('غريب')['total'], 0)
        # Role filter still composes with the tolerant text match.
        self.assertEqual(picker('احمد', role='employee')['total'], 1)


if __name__ == '__main__':
    unittest.main()

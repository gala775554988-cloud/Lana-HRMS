"""Search-first employee picker at 1600+ staff: capped, paged, fast."""
import os
import tempfile
import time
import unittest

import core
import role_scope

TOTAL = 1650


class EmployeeSearch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, 't.db')
        core.initialize(self.db)
        core.bootstrap(self.db, 'admin', 'initial-long-password')
        self.c = core.connect(self.db)
        self.admin = self.c.execute(
            "SELECT * FROM users WHERE username='admin'").fetchone()
        org = self.admin['org']
        self.c.executemany(
            'INSERT INTO employees(org,number,name,department,base) '
            'VALUES (?,?,?,?,0)',
            [(org, f'{i:04d}', f'Synthetic Employee {i}',
              'Ops' if i % 3 else 'Prod') for i in range(1, TOTAL + 1)])
        self.c.executemany(
            'INSERT INTO users(org,username,password,role,employee) '
            'VALUES (?,?,?,?,?)',
            [(org, f'{i:04d}', 'x', 'employee', i)
             for i in range(1, TOTAL + 1)])
        self.c.commit()

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()

    def test_overview_never_dumps_directory(self):
        data = role_scope.overview(self.c, self.admin)
        self.assertEqual(data['role_employees'], [])
        self.assertEqual(data['employee_total'], TOTAL)
        self.assertEqual(set(data['employee_departments']),
                         {'Ops', 'Prod'})

    def test_search_capped_paged_and_fast(self):
        start = time.perf_counter()
        page1 = role_scope.search_employees(
            self.c, self.admin, {'department': 'Ops', 'page': 1})
        elapsed = time.perf_counter() - start
        self.assertEqual(len(page1['rows']), 20)
        self.assertEqual(page1['limit'], 20)
        self.assertGreater(page1['total'], 1000)
        self.assertEqual(page1['pages'],
                         (page1['total'] + 19) // 20)
        page2 = role_scope.search_employees(
            self.c, self.admin, {'department': 'Ops', 'page': 2})
        self.assertNotEqual([r['id'] for r in page1['rows']],
                            [r['id'] for r in page2['rows']])
        self.assertLess(elapsed, 2.0)

    def test_search_by_name_number_and_role(self):
        by_name = role_scope.search_employees(
            self.c, self.admin, {'q': 'Employee 1649'})
        self.assertEqual(by_name['total'], 1)
        self.assertEqual(by_name['rows'][0]['number'], '1649')
        by_number = role_scope.search_employees(
            self.c, self.admin, {'q': '0007'})
        self.assertTrue(any(r['number'] == '0007'
                            for r in by_number['rows']))
        employees = role_scope.search_employees(
            self.c, self.admin, {'role': 'employee'})
        self.assertEqual(employees['total'], TOTAL)
        self.assertEqual(len(employees['rows']), 20)
        none = role_scope.search_employees(
            self.c, self.admin, {'role': 'none'})
        self.assertEqual(none['total'], 0)

    def test_plain_employee_cannot_search(self):
        user = self.c.execute(
            "SELECT * FROM users WHERE username='0001'").fetchone()
        with self.assertRaises(core.Error):
            role_scope.search_employees(self.c, user, {'q': 'a'})


if __name__ == '__main__':
    unittest.main()

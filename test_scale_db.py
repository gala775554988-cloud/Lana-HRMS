"""Scale review (items 1-5, 8): indexes, pagination, N+1, pooling,
narrow columns, and the org-scoped process cache. Synthetic local
SQLite only; query counts are asserted, not wall-clock timings."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import core
import migrations
import postgres
import role_scope
import ui_workspace


class Count:
    """Connection proxy counting execute() calls."""
    def __init__(self, c):
        self.c = c
        self.n = 0
        self.sql = []

    def execute(self, sql, params=()):
        self.n += 1
        self.sql.append(sql)
        return self.c.execute(sql, params)

    def __getattr__(self, key):
        return getattr(self.c, key)


class ScaleDbTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'scale.db'
        core.initialize(self.path)
        self.c = core.connect(self.path)
        self.addCleanup(self.c.close)
        c = self.c
        c.execute("INSERT INTO organizations(id,name) VALUES(1,'Org One'),(2,'Org Two')")
        c.execute("INSERT INTO users(id,org,username,password,role,system_role)"
                  " VALUES(1,1,'admin','x','admin','admin'),"
                  "(2,2,'admin2','x','admin','admin')")
        self.admin = dict(c.execute('SELECT * FROM users WHERE id=1').fetchone())
        self.admin2 = dict(c.execute('SELECT * FROM users WHERE id=2').fetchone())
        n = 300
        c.executemany(
            "INSERT INTO employees(id,org,number,name,department,base,allowance,active)"
            " VALUES(?,1,?,?,?,500000,50000,1)",
            [(i, f'{i:05d}', f'موظف {i:04d}', f'قسم {i % 10}')
             for i in range(1, n + 1)])
        c.executemany(
            "INSERT INTO employees(id,org,number,name,department,base,allowance,active)"
            " VALUES(?,2,?,?,?,500000,50000,1)",
            [(1000 + i, f'{i:05d}', f'آخر {i}', 'قسم بعيد')
             for i in range(1, 51)])
        # Org chart: employee 1 manages 2..41; 2 manages 42..51, so 1 is
        # a manager and 2 a supervisor with reports of its own.
        c.execute("INSERT INTO branches(id,org,code,name,city)"
                  " VALUES(1,1,'HQ','الرئيسي','الرياض')")
        c.executemany("INSERT INTO departments(id,org,branch,name) VALUES(?,1,1,?)",
                      [(i, f'قسم {i}') for i in range(1, 11)])
        c.executemany("INSERT INTO positions(id,org,department,title) VALUES(?,1,?,?)",
                      [(i, i, f'مسمى {i}') for i in range(1, 11)])
        def manager(i):
            if i == 1:
                return None
            if i <= 41:
                return 1
            if i <= 51:
                return 2
            return 3
        c.executemany(
            "INSERT INTO org_assignments(org,employee,position,manager,updated_at)"
            " VALUES(1,?,?,?,'2026-01-01')",
            [(i, (i % 10) + 1, manager(i)) for i in range(1, n + 1)])
        c.executemany(
            "INSERT INTO contracts(org,employee,kind,start,end,reference)"
            " VALUES(1,?,'fixed','2024-01-01','2027-01-01',?)",
            [(i, f'C{i}') for i in range(1, n + 1)])
        c.execute("INSERT INTO users(id,org,username,password,role,employee)"
                  " VALUES(3,1,'mgr','x','employee',1),(4,1,'emp','x','employee',100),"
                  "(5,1,'sup','x','employee',2)")
        self.mgr = dict(c.execute('SELECT * FROM users WHERE id=3').fetchone())
        self.emp = dict(c.execute('SELECT * FROM users WHERE id=4').fetchone())
        self.sup = dict(c.execute('SELECT * FROM users WHERE id=5').fetchone())
        c.executemany(
            "INSERT INTO requests(org,employee,start,end,days,status)"
            " VALUES(1,?,'2026-01-01','2026-01-03',3,?)",
            [((i % n) + 1, ('pending', 'approved', 'rejected')[i % 3])
             for i in range(6000)])
        c.executemany(
            "INSERT INTO attendance(org,employee,day,arrival,departure,source)"
            " VALUES(1,?,?, '09:00','17:00','manual')",
            [(e, f'2026-01-{(d % 28) + 1:02d}')
             for e in range(1, 101) for d in range(20)])
        c.executemany(
            "INSERT INTO approval_cases(id,org,kind,target,employee,creator,"
            "manager,stage,status) VALUES(?,1,'leave',?,1,1,1,1,'pending')",
            [(i, i) for i in range(1, 2001)])
        c.executemany(
            "INSERT INTO approval_notices(org,recipient,case_id,message,at)"
            " VALUES(1,1,?,'msg','2026-01-01')",
            [(i,) for i in range(1, 2001)])
        c.executemany(
            "INSERT INTO work_tasks(id,org,assignee,issuer,title,description,"
            "due,priority,status) VALUES(?,1,1,1,'مهمة','','2026-02-01',"
            "'normal','open')",
            [(i,) for i in range(1, 501)])
        c.executemany(
            "INSERT INTO task_history(org,task,actor,event,note,at)"
            " VALUES(1,?,1,'created','','2026-01-01')",
            [((i % 500) + 1,) for i in range(5000)])
        c.execute("INSERT INTO payroll(id,org,period,status,created_by)"
                  " VALUES(1,1,'2026-01','approved',1),(2,1,'2026-02','draft',1)")
        c.executemany(
            "INSERT INTO payroll_lines(org,run,employee,base,allowance,net)"
            " VALUES(1,1,?,500000,50000,550000)",
            [(e,) for e in range(1, 101)])
        c.commit()

    # -- item 1: indexes / migration ---------------------------------
    def test_v63_migration_idempotent_and_indexes_exist(self):
        self.assertEqual(migrations.CURRENT_VERSION, 63)
        # Re-running initialize (which applies migrations.SCHEMA) is a
        # no-op, not an error, on an already-migrated database.
        core.initialize(self.path)
        core.initialize(self.path)
        version = self.c.execute(
            'SELECT max(version) FROM schema_migrations').fetchone()[0]
        self.assertEqual(version, 63)
        names = {r[0] for r in self.c.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
        for expected in ('employees_org_name', 'requests_org_id',
                         'requests_org_status', 'approval_cases_org_status',
                         'approval_notices_org_recipient',
                         'automation_notices_org_recipient',
                         'contracts_org_employee_start', 'task_history_org_task',
                         'work_tasks_org_status', 'loans_org_status',
                         'employee_history_org_employee', 'shift_days_org_day',
                         'sessions_expires'):
            self.assertIn(expected, names)

    def test_heavy_queries_use_v63_indexes(self):
        self.c.execute('ANALYZE')
        cases = [
            ("SELECT id FROM employees WHERE org=1 ORDER BY name,id LIMIT 25",
             'employees_org_name'),
            ("SELECT id FROM requests WHERE org=1 AND status='pending'"
             " ORDER BY id DESC LIMIT 100", 'requests_org_status'),
            ("SELECT id FROM requests WHERE org=1 ORDER BY id DESC LIMIT 100",
             'requests_org_id'),
            ("SELECT id,message FROM approval_notices WHERE org=1"
             " AND recipient=1 ORDER BY id DESC LIMIT 100",
             'approval_notices_org_recipient'),
            ("SELECT event FROM task_history WHERE org=1 AND task=7 ORDER BY id",
             'task_history_org_task'),
            ("SELECT min(start) FROM contracts WHERE org=1 AND employee=7",
             'contracts_org_employee_start'),
        ]
        for sql, index in cases:
            plan = ' | '.join(r[3] for r in
                               self.c.execute('EXPLAIN QUERY PLAN ' + sql))
            self.assertIn(index, plan, f'{sql} :: {plan}')
            self.assertNotIn('SCAN', plan.replace('SCAN USING', ''), plan)

    # -- items 2+3: dataset pagination / N+1 --------------------------
    def test_dataset_employees_query_count_is_page_size_independent(self):
        small = Count(self.c)
        rows = ui_workspace.dataset(
            small, self.admin, {'resource': 'employees', 'size': 25})['rows']
        self.assertEqual(len(rows), 25)
        self.assertEqual(rows[0]['title'], 'مسمى 2')
        self.assertEqual(rows[0]['branch'], 'الرئيسي')
        self.assertEqual(rows[0]['contract_start'], '2024-01-01')
        large = Count(self.c)
        ui_workspace.dataset(large, self.admin,
                             {'resource': 'employees', 'size': 100})
        self.assertLessEqual(small.n, 14)
        self.assertLessEqual(large.n, small.n + 2)
        exported = Count(self.c)
        result = ui_workspace.dataset(exported, self.admin,
                                      {'resource': 'employees'}, export=True)
        self.assertEqual(result['total'], 300)
        self.assertLessEqual(exported.n, 16)

    def test_dataset_leave_direct_sql_pagination_and_scope(self):
        counted = Count(self.c)
        page0 = ui_workspace.dataset(counted, self.admin,
                                     {'resource': 'leave', 'size': 25})
        self.assertEqual(page0['total'], 6000)
        self.assertEqual(len(page0['rows']), 25)
        self.assertLessEqual(counted.n, 12)
        page1 = ui_workspace.dataset(self.c, self.admin,
                                     {'resource': 'leave', 'size': 25, 'page': 1})
        self.assertFalse({r['id'] for r in page0['rows']}
                         & {r['id'] for r in page1['rows']})
        # Employee sees only own requests; manager only the subtree.
        own = ui_workspace.dataset(self.c, self.emp, {'resource': 'leave'})
        self.assertEqual(own['total'], 20)
        team = ui_workspace.dataset(self.c, self.sup, {'resource': 'leave'})
        self.assertLess(team['total'], 6000)
        self.assertGreater(team['total'], own['total'])
        # Search + department + date filters keep their contract.
        found = ui_workspace.dataset(
            self.c, self.admin,
            {'resource': 'leave', 'search': 'موظف 0100'})
        self.assertEqual(found['total'], 20)
        dept = ui_workspace.dataset(
            self.c, self.admin, {'resource': 'leave', 'department': 'قسم 1'})
        self.assertEqual(dept['total'], 600)
        dated = ui_workspace.dataset(
            self.c, self.admin,
            {'resource': 'leave', 'start': '2026-06-01', 'end': '2026-06-30'})
        self.assertEqual(dated['total'], 0)
        with self.assertRaises(core.Error):
            ui_workspace.dataset(self.c, self.admin,
                                 {'resource': 'leave'}, export=True)

    def test_dataset_attendance_contracts_payroll(self):
        att = ui_workspace.dataset(self.c, self.admin,
                                   {'resource': 'attendance', 'size': 10})
        self.assertEqual(att['total'], 2000)
        self.assertEqual(len(att['rows']), 10)
        contracts = ui_workspace.dataset(self.c, self.admin,
                                         {'resource': 'contracts', 'size': 10})
        self.assertEqual(contracts['total'], 300)
        payroll = ui_workspace.dataset(self.c, self.admin,
                                       {'resource': 'payroll'})
        self.assertEqual(payroll['total'], 2)
        self.assertEqual(payroll['totals']['net'], 100 * 550000)
        jan = [r for r in payroll['rows'] if r['period'] == '2026-01'][0]
        self.assertEqual(jan['employees'], 100)
        # Prior contract: payroll + department filter yields no rows.
        filtered = ui_workspace.dataset(
            self.c, self.admin,
            {'resource': 'payroll', 'department': 'قسم 1'})
        self.assertEqual(filtered['total'], 0)

    def test_core_snapshot_requests_bounded(self):
        self.c.executemany(
            "INSERT INTO requests(org,employee,start,end,days,status)"
            " VALUES(2,1001,'2026-01-01','2026-01-02',2,'approved')",
            [() for _ in range(5100)])
        state = core.snapshot_section(self.c, self.admin2, 'people')
        self.assertEqual(len(state['requests']), 5000)
        ids = [r['id'] for r in state['requests']]
        self.assertEqual(ids, sorted(ids, reverse=True))

    # -- item 3: persona / bootstrap / routed N+1 ---------------------
    def test_persona_and_bootstrap_query_counts_bounded(self):
        counted = Count(self.c)
        self.assertEqual(role_scope.persona(counted, self.mgr), 'manager')
        self.assertLessEqual(counted.n, 1)
        for user in (self.admin, self.mgr, self.emp):
            counted = Count(self.c)
            scope = role_scope.scope(counted, user)
            self.assertTrue(scope['allowed_pages'])
            self.assertLessEqual(counted.n, 16, (user['username'], counted.n))

    def test_filter_state_routed_requests_batched(self):
        targets = list(range(1, 501))
        data = {'routed_requests': {'leave': targets, 'loan': []},
                'employees': [{'id': 1}, {'id': 250}]}
        counted = Count(self.c)
        out = role_scope.filter_state(counted, self.sup, data)
        self.assertLessEqual(counted.n, 8)
        self.assertTrue(all(isinstance(t, int)
                            for t in out['routed_requests']['leave']))
        self.assertLess(len(out['routed_requests']['leave']), len(targets))

    # -- items 5+8: brand narrow columns, cache, isolation ------------
    def test_brand_cache_invalidation_and_tenant_isolation(self):
        ui_workspace.save_brand(self.c, self.admin,
                                {'revision': 0, 'display_name': 'Brand One'})
        ui_workspace.save_brand(self.c, self.admin2,
                                {'revision': 0, 'display_name': 'Brand Two'})
        first = Count(self.c)
        self.assertEqual(ui_workspace.brand(first, self.admin)['display_name'],
                         'Brand One')
        second = Count(self.c)
        self.assertEqual(ui_workspace.brand(second, self.admin)['display_name'],
                         'Brand One')
        self.assertFalse(any('ui_company_brand' in sql for sql in second.sql),
                         second.sql)
        # Other tenant never receives org 1's cached identity.
        self.assertEqual(ui_workspace.brand(self.c, self.admin2)['display_name'],
                         'Brand Two')
        self.assertEqual(ui_workspace.brand(self.c, self.admin)['display_name'],
                         'Brand One')
        # Write invalidates: next read sees the new name immediately.
        ui_workspace.save_brand(self.c, self.admin,
                                {'revision': 1, 'display_name': 'Brand One v2'})
        self.assertEqual(ui_workspace.brand(self.c, self.admin)['display_name'],
                         'Brand One v2')
        # Brand reads never select the logo BLOB / SELECT *.
        counted = Count(self.c)
        core.cache_invalidate(self.c, 'brand', 1)
        ui_workspace.brand(counted, self.admin)
        brand_sql = [s for s in counted.sql if 'ui_company_brand' in s]
        self.assertTrue(brand_sql)
        self.assertTrue(all('SELECT *' not in s and 'length(logo)' in s
                            for s in brand_sql), brand_sql)

    def test_cache_isolated_between_databases_same_org_id(self):
        ui_workspace.save_brand(self.c, self.admin,
                                {'revision': 0, 'display_name': 'DB One Brand'})
        self.assertEqual(ui_workspace.brand(self.c, self.admin)['display_name'],
                         'DB One Brand')
        other_path = Path(self.tmp.name) / 'other.db'
        core.initialize(other_path)
        with core.connect(other_path) as other:
            other.execute("INSERT INTO organizations(id,name) VALUES(1,'Other Org')")
            other.execute("INSERT INTO users(id,org,username,password,role,system_role)"
                          " VALUES(1,1,'admin','x','admin','admin')")
            user = dict(other.execute('SELECT * FROM users WHERE id=1').fetchone())
            # Same org id, different database: no leak from DB one's cache.
            self.assertEqual(ui_workspace.brand(other, user)['display_name'],
                             'Other Org')
            self.assertEqual(
                role_scope.overview(other, user)['employee_departments'], [])
        self.assertEqual(ui_workspace.brand(self.c, self.admin)['display_name'],
                         'DB One Brand')
        departments = role_scope.overview(self.c, self.admin)['employee_departments']
        self.assertEqual(len(departments), 10)

    # -- item 4: pooling configuration --------------------------------
    def test_pool_config_serverless_defaults_and_env(self):
        with patch.dict(os.environ, {}, clear=True):
            config = postgres.pool_config()
        self.assertEqual(config['min_size'], 0)
        self.assertEqual(config['max_size'], 8)
        self.assertEqual(config['max_idle'], 60.0)
        self.assertEqual(config['max_lifetime'], 1800.0)
        self.assertEqual(config['num_workers'], 1)
        self.assertIsNone(config['kwargs']['prepare_threshold'])
        with patch.dict(os.environ, {'MADAR_POOL_SIZE': '4',
                                     'MADAR_POOL_MIN': '2',
                                     'MADAR_POOL_TIMEOUT': '3'}):
            config = postgres.pool_config()
        self.assertEqual((config['min_size'], config['max_size'],
                          config['timeout']), (2, 4, 3))
        with patch.dict(os.environ, {'MADAR_POOL_SIZE': 'bogus',
                                     'MADAR_POOL_MIN': '99'}):
            config = postgres.pool_config()
        self.assertEqual(config['max_size'], 8)
        self.assertLessEqual(config['min_size'], config['max_size'])


if __name__ == '__main__':
    unittest.main()

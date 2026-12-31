"""Explicit system roles: owner picks, persona/pages/MFA follow."""
import base64
import os
import tempfile
import unittest
from unittest.mock import patch

import core
import employee_details
import mfa
import role_scope
from test_employee_details import payload

KEYS = {'MADAR_DATA_KEYS': '{"t1":"%s"}' % base64.b64encode(
    b'0123456789abcdef0123456789abcdef').decode(),
    'MADAR_DATA_ACTIVE_KEY': 't1', 'MADAR_MFA_ENFORCEMENT': 'on'}


class Roles(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, KEYS)
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, 't.db')
        core.initialize(self.db)
        core.bootstrap(self.db, 'admin', 'initial-long-password')
        self.c = core.connect(self.db)
        self.admin = self.c.execute(
            "SELECT * FROM users WHERE username='admin'").fetchone()

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()
        self.env.stop()

    def make(self, identity, role='employee', **over):
        result = employee_details.create(
            self.c, self.admin,
            payload(identity_number=identity, role=role, **over))
        user = self.c.execute('SELECT * FROM users WHERE employee=?',
                              (result['id'],)).fetchone()
        return result['id'], user

    def test_each_role_pages(self):
        expected = {
            'employee': ('selfService', 'employees'),
            'supervisor': ('employees', 'payroll'),
            'manager': ('structure', 'payroll'),
            'hr': ('recruitment', 'payroll'),
            'finance': ('ledger', 'recruitment'),
            'payroll': ('payroll', 'ledger'),
            'admin': ('users', None),
        }
        for index, (role, (has, lacks)) in enumerate(expected.items()):
            _, user = self.make(f'100000000{index}', role)
            self.assertEqual(role_scope.persona(self.c, user), role)
            pages = role_scope.allowed_pages(self.c, user)
            self.assertIn(has, pages, role)
            if lacks:
                self.assertNotIn(lacks, pages, role)
        payroll_pages = role_scope.PERSONA_PAGES['payroll']
        for banned in ('employees', 'attendance', 'leave', 'users',
                       'access', 'saas'):
            self.assertNotIn(banned, payroll_pages)

    def test_payroll_mfa_and_route_fence(self):
        _, user = self.make('2000000001', 'payroll')
        self.assertTrue(mfa.required(self.c, user))
        role_scope.guard_route(self.c, user, '/api/payroll')
        role_scope.guard_route(self.c, user, '/api/banking/prepare')
        role_scope.guard_route(self.c, user, '/api/exports/wps')
        for path in ('/api/employees/full', '/api/attendance',
                     '/api/leave/decide', '/api/accounting/create',
                     '/api/users', '/api/access/save'):
            with self.assertRaises(core.Error):
                role_scope.guard_route(self.c, user, path)

    def test_explicit_role_beats_org_chart(self):
        boss_id, boss = self.make('2000000002', 'employee')
        worker_id, _ = self.make('2000000003', 'employee')
        import structure
        branch = structure.branch(self.c, self.admin,
                                  {'code': 'A', 'name': 'A', 'city': 'X'})
        dep = structure.department(self.c, self.admin,
                                   {'branch': branch, 'name': 'Ops'})
        pos = structure.position(self.c, self.admin,
                                 {'department': dep, 'title': 'Member'})
        structure.assign(self.c, self.admin,
                         {'employee': worker_id, 'position': pos,
                          'manager': boss_id})
        boss = self.c.execute('SELECT * FROM users WHERE id=?',
                              (boss['id'],)).fetchone()
        # Explicit employee wins even though he has a direct report.
        self.assertEqual(role_scope.persona(self.c, boss), 'employee')
        role_scope.set_employee_role(
            self.c, self.admin, {'employee': boss_id, 'role': 'supervisor'})
        boss = self.c.execute('SELECT * FROM users WHERE id=?',
                              (boss['id'],)).fetchone()
        self.assertEqual(role_scope.persona(self.c, boss), 'supervisor')

    def test_only_admin_changes_and_last_admin_protected(self):
        emp_id, user = self.make('2000000004', 'hr')
        hr_user = user
        with self.assertRaises(core.Error):
            role_scope.set_employee_role(
                self.c, hr_user, {'employee': emp_id, 'role': 'admin'})
        # Admin cannot demote himself.
        admin_emp, admin_user = self.make('2000000005', 'admin')
        with self.assertRaises(core.Error):
            role_scope.apply_role(self.c, admin_user, admin_user, 'employee')
        # Nor remove the last remaining admin (bootstrap admin has no
        # employee; demote the second admin first, then the last refuses).
        role_scope.apply_role(self.c, self.admin, admin_user, 'employee')
        with self.assertRaises(core.Error):
            role_scope.apply_role(
                self.c, admin_user, self.admin, 'employee')
        # HR editing the file cannot change the role (silently kept).
        employee_details.update(
            self.c, hr_user,
            payload(identity_number='2000000004', role='admin', id=emp_id))
        kept = self.c.execute('SELECT system_role FROM users WHERE id=?',
                              (hr_user['id'],)).fetchone()[0]
        self.assertEqual(kept, 'hr')

    def test_overview_lists_roles_and_employees(self):
        self.make('2000000006', 'payroll')
        data = role_scope.overview(self.c, self.admin)
        self.assertEqual([r['key'] for r in data['roles_overview']],
                         list(role_scope.SYSTEM_ROLES))
        self.assertEqual(data['role_employees'], [])
        found = role_scope.search_employees(
            self.c, self.admin, {'role': 'payroll'})
        row = found['rows'][0]
        self.assertEqual(row['role_label'], 'مسؤول الرواتب')
        self.assertTrue(row['explicit'])
        for role in data['roles_overview']:
            self.assertGreater(role['pages'], 0)
            self.assertTrue(role['sees'] and role['hidden'])


    def test_hierarchy_subtree_scope(self):
        import reports
        import structure
        import ui_workspace
        mgr_id, mgr = self.make('3000000001', 'manager')
        sup_id, sup = self.make('3000000002', 'supervisor')
        w1_id, w1 = self.make('3000000003', 'employee')
        w2_id, _ = self.make('3000000004', 'employee')
        out_id, _ = self.make('3000000005', 'employee')
        branch = structure.branch(self.c, self.admin,
                                  {'code': 'B', 'name': 'B', 'city': 'X'})
        dep = structure.department(self.c, self.admin,
                                   {'branch': branch, 'name': 'Ops'})
        pos = structure.position(self.c, self.admin,
                                 {'department': dep, 'title': 'Member'})
        for emp, manager in ((sup_id, mgr_id), (w1_id, sup_id),
                             (w2_id, sup_id)):
            structure.assign(self.c, self.admin,
                             {'employee': emp, 'position': pos,
                              'manager': manager})
        # Attendance + leave rows for worker and outsider.
        for emp in (w1_id, out_id):
            self.c.execute(
                'INSERT INTO attendance(org,employee,day,arrival) '
                'VALUES (?,?,?,?)',
                (self.admin['org'], emp, '2026-12-22', '08:00'))
            self.c.execute(
                'INSERT INTO requests(org,employee,start,end,days) '
                'VALUES (?,?,?,?,1)',
                (self.admin['org'], emp, '2026-12-23', '2026-12-23'))
        # Supervisor: self + direct reports only.
        people = core.snapshot_section(self.c, sup, 'people')
        self.assertEqual({e['id'] for e in people['employees']},
                         {sup_id, w1_id, w2_id})
        self.assertEqual({r['employee'] for r in people['requests']},
                         {w1_id})
        self.assertEqual({r['employee'] for r in people['attendance']},
                         {w1_id})
        # Manager: full subtree, not the outsider.
        people = core.snapshot_section(self.c, mgr, 'people')
        self.assertEqual({e['id'] for e in people['employees']},
                         {mgr_id, sup_id, w1_id, w2_id})
        self.assertNotIn(out_id,
                         {r['employee'] for r in people['attendance']})
        # Employee: self only.
        people = core.snapshot_section(self.c, w1, 'people')
        self.assertEqual({e['id'] for e in people['employees']}, {w1_id})
        # Directory dataset follows the same scope.
        data = ui_workspace.dataset(self.c, sup, {'resource': 'employees'})
        self.assertEqual({r['id'] for r in data['rows']},
                         {sup_id, w1_id, w2_id})
        data = ui_workspace.dataset(self.c, mgr, {'resource': 'employees'})
        self.assertEqual(data['total'], 4)
        # Reports are subtree-scoped for manager/supervisor.
        report = reports.build(self.c, mgr, {'kind': 'employees'})
        self.assertEqual(len(report['rows']), 4)
        report = reports.build(
            self.c, sup,
            {'kind': 'leave', 'start': '2026-12-01', 'end': '2026-12-31'})
        self.assertEqual(len(report['rows']), 1)
        # Profile read: supervisor reads direct report, not outsider;
        # manager reads the whole subtree.
        employee_details.read(self.c, sup, {'id': w1_id})
        employee_details.read(self.c, mgr, {'id': w2_id})
        with self.assertRaises(core.Error):
            employee_details.read(self.c, sup, {'id': out_id})
        with self.assertRaises(core.Error):
            employee_details.read(self.c, mgr, {'id': out_id})

if __name__ == '__main__':
    unittest.main()

"""Sidebar scope regression: bootstrap pages = role + grants - hidden.

The sidebar, groups, search, dashboard shortcuts and home cards all
render from scope()['allowed_pages'], so that list must be the
effective one, never the raw persona list. Also: the flexible-forms
probe must not poison a PostgreSQL transaction (the self-service
503), and self-service must open with the owner's own data for any
role linked to an employee record.
"""
import unittest

import core
import flexible
import permissions
import portal
import role_scope
from test_grants_visibility_flex import Base


class NavScope(Base):
    def test_scope_reflects_grants_and_hidden(self):
        emp_id, emp = self.make('employee')
        base = role_scope.scope(self.c, emp)['allowed_pages']
        self.assertEqual(base, role_scope.allowed_pages(self.c, emp))
        for banned in ('employees', 'contracts', 'payroll', 'users',
                       'access', 'security', 'itAdmin', 'saas'):
            self.assertNotIn(banned, base)
        # Grant adds the page to the sidebar list itself.
        permissions.set_grants(self.c, self.admin, {
            'employees': [emp_id], 'permissions': ['reports.view'],
            'scope': 'own', 'action': 'grant'})
        granted = role_scope.scope(self.c, emp)
        self.assertIn('reports', granted['allowed_pages'])
        self.assertIn('reports', granted['page_sections'])
        # Visibility-hidden removes it from the list (and sections).
        permissions.set_visibility(self.c, self.admin, {
            'role': 'employee',
            'rules': {'page:reports': False, 'page:leave': False}})
        hidden = role_scope.scope(self.c, emp)
        self.assertNotIn('reports', hidden['allowed_pages'])
        self.assertNotIn('leave', hidden['allowed_pages'])
        self.assertNotIn('leave', hidden['page_sections'])
        self.assertEqual(hidden['allowed_pages'],
                         role_scope.allowed_pages(self.c, emp))
        self.assertEqual(set(hidden['state_sections']),
                         set(role_scope.allowed_sections(self.c, emp)))

    def test_each_role_sidebar_pages(self):
        expected_counts = {'employee': 15, 'supervisor': 23,
                           'manager': 29, 'hr': 33, 'finance': 23,
                           'payroll': 13, 'admin': 50}
        for role, count in expected_counts.items():
            if role == 'admin':
                user = self.admin
            else:
                _, user = self.make(role)
            scope = role_scope.scope(self.c, user)
            self.assertEqual(scope['persona'], role)
            self.assertEqual(len(scope['allowed_pages']), count, role)
            self.assertIn('selfService', scope['allowed_pages'], role)

    def test_self_service_own_data_for_linked_roles(self):
        for role in ('employee', 'hr', 'finance', 'payroll'):
            emp_id, user = self.make(role)
            data = portal.snapshot(self.c, user)
            self.assertIsNotNone(data['employee_portal'], role)
            self.assertEqual(data['employee_portal']['profile']['id'],
                             emp_id)
        # Unlinked admin: no portal, but no error either.
        self.assertIsNone(
            portal.snapshot(self.c, self.admin)['employee_portal'])

    def test_flexible_probe_never_poisons_transaction(self):
        # Simulate PostgreSQL: sqlite_master does not exist and a failed
        # statement aborts the transaction unless rolled back to a
        # savepoint. _ensure must leave the connection usable.
        class PgLike:
            def __init__(self, real):
                self.real = real
                self.aborted = False

            def execute(self, sql, args=()):
                upper = sql.strip().upper()
                if upper.startswith('ROLLBACK TO'):
                    self.aborted = False
                    return self.real.execute(sql, args)
                if self.aborted:
                    raise core.sqlite3.OperationalError('25P02')
                if 'sqlite_master' in sql:
                    self.aborted = True
                    raise core.sqlite3.OperationalError('42P01')
                return self.real.execute(sql, args)

        wrapped = PgLike(self.c)
        flexible._ensure(wrapped)
        self.assertFalse(wrapped.aborted)
        # The connection still answers afterwards.
        self.assertEqual(
            wrapped.execute('SELECT 1').fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main()

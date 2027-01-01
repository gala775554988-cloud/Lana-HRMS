"""Sidebar simplification 48 -> ~28 (owner decision 2026-12-26).

Default-hidden pages leave the sidebar only: they stay allowed and
searchable for roles that may open them, server refusals for roles
that may not are unchanged, and an explicit visibility-matrix show
puts a page back in the menu (matrix hide still removes access).
"""
import unittest

import core
import permissions
import role_scope
from test_grants_visibility_flex import Base

MENU_COUNTS = {'admin': 28, 'hr_manager': 25, 'hr': 19, 'manager': 21,
               'supervisor': 18, 'finance': 13, 'employee': 13,
               'payroll': 11}
ALLOWED_COUNTS = {'admin': 48, 'hr_manager': 39, 'hr': 31,
                  'manager': 27, 'supervisor': 21, 'finance': 21,
                  'employee': 15, 'payroll': 11}


class SidebarMenu(Base):
    def user_for(self, role):
        if role == 'admin':
            return self.admin
        return self.make(role)[1]

    def test_menu_counts_and_allowed_unchanged(self):
        for role, count in MENU_COUNTS.items():
            scope = role_scope.scope(self.c, self.user_for(role))
            self.assertEqual(scope['persona'], role)
            self.assertEqual(len(scope['allowed_pages']),
                             ALLOWED_COUNTS[role], role)
            self.assertEqual(len(scope['menu_pages']), count, role)
            self.assertTrue(set(scope['menu_pages'])
                            <= set(scope['allowed_pages']), role)

    def test_admin_menu_is_the_daily_28(self):
        menu = role_scope.menu_pages(self.c, self.admin)
        for page in ('home', 'employees', 'payroll', 'attendance',
                     'leave', 'reviewInbox', 'tasks', 'reports',
                     'users', 'access', 'security', 'organization'):
            self.assertIn(page, menu)
        for page in role_scope.MENU_HIDDEN_DEFAULT + ('saas',):
            self.assertNotIn(page, menu)
            # Still allowed: reachable via search, guards unchanged.
            self.assertIn(page,
                          role_scope.allowed_pages(self.c, self.admin))

    def test_employee_keeps_daily_services(self):
        _, emp = self.make('employee')
        menu = role_scope.menu_pages(self.c, emp)
        for page in ('home', 'selfService', 'notices', 'leave',
                     'attendanceRequests', 'payslips', 'banking',
                     'loans', 'expenses', 'tasks', 'documents',
                     'training', 'flex'):
            self.assertIn(page, menu)
        # Menu-hidden but still allowed/searchable.
        for page in ('accounts', 'benefits'):
            self.assertNotIn(page, menu)
            self.assertIn(page, role_scope.allowed_pages(self.c, emp))

    def test_matrix_show_overrides_default_and_hide_removes(self):
        _, emp = self.make('employee')
        permissions.set_visibility(self.c, self.admin, {
            'role': 'employee', 'rules': {'page:benefits': True}})
        self.assertIn('benefits', role_scope.menu_pages(self.c, emp))
        # Back to default: menu-hidden again, access kept.
        permissions.set_visibility(self.c, self.admin, {
            'role': 'employee', 'rules': {'page:benefits': None}})
        self.assertNotIn('benefits', role_scope.menu_pages(self.c, emp))
        self.assertIn('benefits', role_scope.allowed_pages(self.c, emp))
        # Matrix hide still removes the page and refuses its routes.
        permissions.set_visibility(self.c, self.admin, {
            'role': 'employee', 'rules': {'page:leave': False}})
        self.assertNotIn('leave', role_scope.allowed_pages(self.c, emp))
        with self.assertRaises(core.Error):
            permissions.guard_page(self.c, emp, '/api/leave')

    def test_admin_matrix_row_controls_menu_only(self):
        permissions.set_visibility(self.c, self.admin, {
            'role': 'admin', 'rules': {'page:archive': True,
                                       'page:reports': False}})
        menu = role_scope.menu_pages(self.c, self.admin)
        self.assertIn('archive', menu)
        self.assertNotIn('reports', menu)
        # Access is never removed for admin.
        self.assertIn('reports',
                      role_scope.allowed_pages(self.c, self.admin))
        permissions.guard_page(self.c, self.admin, '/api/reports/run')
        with self.assertRaises(core.Error):
            permissions.set_visibility(self.c, self.admin, {
                'role': 'admin', 'rules': {'field:salary': False}})
        permissions.set_visibility(self.c, self.admin, {
            'role': 'admin', 'reset': True})
        self.assertEqual(len(role_scope.menu_pages(self.c, self.admin)),
                         28)

    def test_granted_page_shows_in_menu(self):
        emp_id, emp = self.make('employee')
        permissions.set_grants(self.c, self.admin, {
            'employees': [emp_id],
            'permissions': ['attendance.manage'],
            'scope': 'own', 'action': 'grant'})
        self.assertIn('attendance', role_scope.menu_pages(self.c, emp))

    def test_preview_reflects_shortened_menu(self):
        preview = role_scope.preview_roles(self.c, self.admin)
        self.assertEqual(len(preview['executive']['pages']), 48)
        self.assertEqual(len(preview['executive']['menu_pages']), 28)
        self.assertEqual(len(preview['employees']['pages']), 15)
        self.assertEqual(len(preview['employees']['menu_pages']), 13)
        self.assertIn('benefits', preview['employees']['pages'])
        self.assertNotIn('benefits',
                         preview['employees']['menu_pages'])

    def test_matrix_preview_shows_menu(self):
        result = permissions.preview_visibility(self.c, self.admin, {
            'role': 'employee', 'rules': {}})
        self.assertEqual(result['page_count'], 13)
        result = permissions.preview_visibility(self.c, self.admin, {
            'role': 'employee', 'rules': {'page:benefits': True}})
        self.assertEqual(result['page_count'], 14)
        self.assertIn('benefits', result['pages'])


if __name__ == '__main__':
    unittest.main()

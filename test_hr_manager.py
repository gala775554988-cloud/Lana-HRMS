"""HR Manager role: all HR + full payroll, no system administration."""
import unittest

import core
import mfa
import permissions
import role_scope
import ui_workspace
from test_roles import Roles


class HrManager(Roles):
    def test_pages_preview_and_mfa(self):
        _, user = self.make('3000000001', 'hr_manager')
        self.assertEqual(user['role'], 'hr')
        self.assertEqual(role_scope.persona(self.c, user), 'hr_manager')
        pages = role_scope.allowed_pages(self.c, user)
        self.assertEqual(len(pages), 39)
        for page in ('employees', 'contracts', 'attendance', 'leave',
                     'recruitment', 'access', 'payroll', 'payslips',
                     'banking', 'insurance', 'loans', 'reports'):
            self.assertIn(page, pages)
        for page in ('saas', 'itAdmin', 'organization', 'branding',
                     'users', 'security', 'automation', 'ledger'):
            self.assertNotIn(page, pages)
        self.assertTrue(mfa.required(self.c, user))
        self.assertIsNone(role_scope.scope_employee_ids(self.c, user))
        preview = role_scope.preview_roles(self.c, self.admin)
        self.assertEqual(preview['hr_manager']['label'],
                         'مدير الموارد البشرية')
        self.assertEqual(len(preview['hr_manager']['pages']), 39)
        board = ui_workspace.dashboard(
            self.c, self.admin, {'view': 'hr_manager'})
        self.assertIn('hr_manager', board['allowed_views'])

    def test_payroll_authority_without_admin(self):
        _, user = self.make('3000000002', 'hr_manager')
        # Finance-guarded payroll authority passes; admin does not.
        core.require(user, 'admin', 'finance')
        core.require(user, 'admin', 'hr')
        with self.assertRaises(core.Error):
            core.require(user, 'admin')
        # Payroll state section is populated (finance producer proxy).
        section = core.snapshot_section(self.c, user, 'payroll')
        self.assertIn('payroll_adjustments', section)
        self.assertIn('loans', section)
        # Grants: HR manager can grant, like HR.
        self.assertTrue(permissions._can_grant(self.c, user))
        # Roles overview + visibility matrix include the new role.
        overview = role_scope.overview(self.c, user)
        keys = [r['key'] for r in overview['roles_overview']]
        self.assertIn('hr_manager', keys)
        vis = permissions.visibility_snapshot(self.c, self.admin)
        self.assertIn('hr_manager',
                      [r['key'] for r in vis['visibility']['roles']])


if __name__ == '__main__':
    unittest.main()

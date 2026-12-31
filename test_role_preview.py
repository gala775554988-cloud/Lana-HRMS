"""Admin role preview: board pages = role pages - visibility-hidden."""
import unittest

import permissions
import role_scope
from test_grants_visibility_flex import Base


class RolePreview(Base):
    def test_preview_counts_and_scope(self):
        preview = role_scope.scope(self.c, self.admin)['preview_roles']
        counts = {view: len(info['pages'])
                  for view, info in preview.items()}
        self.assertEqual(counts, {'executive': 48, 'hr': 31,
                                  'hr_manager': 39,
                                  'finance': 21, 'managers': 27,
                                  'supervisors': 21, 'employees': 15,
                                  'it': 13})
        for banned in ('employees', 'payroll', 'users', 'access',
                       'security', 'itAdmin', 'saas', 'attendance'):
            self.assertNotIn(banned, preview['employees']['pages'])
        self.assertIn('employees', preview['supervisors']['pages'])
        self.assertNotIn('payroll', preview['supervisors']['pages'])
        self.assertIn('itAdmin', preview['it']['pages'])
        self.assertNotIn('payroll', preview['it']['pages'])
        # Non-admins get no preview payload at all.
        _, emp = self.make('employee')
        self.assertEqual(
            role_scope.scope(self.c, emp)['preview_roles'], {})

    def test_preview_applies_visibility_matrix(self):
        permissions.set_visibility(self.c, self.admin, {
            'role': 'employee',
            'rules': {'page:leave': False, 'page:loans': False}})
        permissions.set_visibility(self.c, self.admin, {
            'role': 'supervisor', 'rules': {'page:assets': False}})
        preview = role_scope.preview_roles(self.c, self.admin)
        self.assertEqual(len(preview['employees']['pages']), 13)
        self.assertNotIn('leave', preview['employees']['pages'])
        self.assertEqual(len(preview['supervisors']['pages']), 20)
        self.assertNotIn('assets', preview['supervisors']['pages'])
        # Admin's own pages are untouched by the preview payload.
        self.assertEqual(
            len(role_scope.scope(self.c, self.admin)['allowed_pages']),
            48)


if __name__ == '__main__':
    unittest.main()

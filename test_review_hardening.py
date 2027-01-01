"""Review hardening: root-hide at the API, exact grant routes, fonts."""
import os
import unittest

import access
import core
import permissions
import role_scope
from test_grants_visibility_flex import Base


class ReviewHardening(Base):
    def test_full_state_only_allowed_sections(self):
        _, emp = self.make()
        state = core.snapshot(self.c, emp)
        # Employee sections are people/time/payroll/work/talent/ops via
        # self-service pages, but never the admin section producers.
        self.assertNotIn('access_profiles', state)
        self.assertNotIn('saas_plans', state)
        _, payroll = self.make('payroll')
        state = core.snapshot(self.c, payroll)
        self.assertNotIn('candidates', state)
        self.assertNotIn('access_profiles', state)

    def test_scoped_filter_drops_org_wide_keys(self):
        sup_id, sup = self.make('supervisor')
        data = {'candidates': [{'id': 1}], 'notify_outbox': [{'id': 2}],
                'statutory_exports': [{'id': 3, 'content': 'x'}],
                'employees': [{'id': sup_id}]}
        out = role_scope.filter_state(self.c, sup, data)
        self.assertEqual(out['candidates'], [])
        self.assertEqual(out['notify_outbox'], [])
        self.assertEqual(out['statutory_exports'], [])

    def test_grant_routes_are_exact(self):
        emp_id, emp = self.make()
        permissions.set_grants(self.c, self.admin, {
            'employees': [emp_id], 'permissions': ['payroll.edit'],
            'scope': 'team', 'action': 'grant'})
        self.assertEqual(
            permissions.route_proxy(self.c, emp, '/api/payroll'),
            'finance')
        self.assertIsNone(permissions.route_proxy(
            self.c, emp, '/api/payroll/approve-final'))
        self.assertIsNone(permissions.route_proxy(
            self.c, emp, '/api/payroll/review'))

    def test_hidden_page_refused_at_api(self):
        _, hr = self.make('hr')
        permissions.set_visibility(self.c, self.admin, {
            'role': 'hr', 'rules': {'page:recruitment': False}})
        with self.assertRaises(core.Error):
            permissions.guard_page(
                self.c, hr, '/api/recruitment/candidate')
        permissions.guard_page(self.c, self.admin,
                               '/api/recruitment/candidate')

    def test_restricted_profile_cannot_open_full_profile(self):
        _, hr = self.make('hr')
        profile_id = access.save(self.c, self.admin, {
            'name': 'مقيّد', 'base_role': 'hr',
            'permissions': ['directory.read']})
        access.assign(self.c, self.admin,
                      {'user': hr['id'], 'profile': profile_id})
        with self.assertRaises(access.Denied):
            access.guard(self.c, hr, '/api/ui/profile', {})

    def test_fonts_embedded_and_present(self):
        import fonts_embedded
        for name in ('ibm-plex-sans-arabic-arabic-400-normal.woff2',
                     'ibm-plex-sans-arabic-arabic-600-normal.woff2',
                     'ibm-plex-sans-arabic-latin-400-normal.woff2',
                     'ibm-plex-sans-arabic-latin-600-normal.woff2'):
            data = fonts_embedded.font_bytes(name)
            self.assertTrue(data and data[:4] == b'wOF2', name)
            self.assertTrue(os.path.isfile(
                os.path.join('static', 'fonts', name)), name)


if __name__ == '__main__':
    unittest.main()

"""HR grants, visibility matrix, custom request builder (Jisr-style)."""
import base64
import os
import tempfile
import unittest
from unittest.mock import patch

import core
import employee_details
import flexible
import mfa
import permissions
import role_scope
import structure
from test_employee_details import payload

KEYS = {'MADAR_DATA_KEYS': '{"t1":"%s"}' % base64.b64encode(
    b'0123456789abcdef0123456789abcdef').decode(),
    'MADAR_DATA_ACTIVE_KEY': 't1', 'MADAR_MFA_ENFORCEMENT': 'on'}


class Base(unittest.TestCase):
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
        self.seq = 0

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()
        self.env.stop()

    def make(self, role='employee', **over):
        self.seq += 1
        result = employee_details.create(
            self.c, self.admin,
            payload(identity_number=f'40000000{self.seq:02d}',
                    role=role, **over))
        user = self.c.execute('SELECT * FROM users WHERE employee=?',
                              (result['id'],)).fetchone()
        return result['id'], user


class Grants(Base):
    def test_hr_grants_bulk_scope_pages_mfa_audit(self):
        hr_id, hr = self.make('hr_manager')
        a_id, a = self.make()
        b_id, b = self.make()
        permissions.set_grants(self.c, hr, {
            'employees': [a_id, b_id],
            'permissions': ['payroll.view', 'attendance.manage'],
            'scope': 'all', 'action': 'grant'})
        for user in (a, b):
            pages = role_scope.allowed_pages(self.c, user)
            self.assertIn('payroll', pages)
            self.assertIn('attendance', pages)
            self.assertTrue(mfa.required(self.c, user))
        audit = self.c.execute(
            "SELECT count(*) FROM audit WHERE event='permissions.grant'"
        ).fetchone()[0]
        self.assertEqual(audit, 1)
        # HR cannot grant themselves; employee cannot grant at all.
        with self.assertRaises(core.Error):
            permissions.set_grants(self.c, hr, {
                'employees': [hr_id], 'permissions': ['payroll.view'],
                'scope': 'all', 'action': 'grant'})
        with self.assertRaises(core.Error):
            permissions.set_grants(self.c, a, {
                'employees': [b_id], 'permissions': ['payroll.view'],
                'scope': 'all', 'action': 'grant'})
        # Revoke removes pages immediately.
        permissions.set_grants(self.c, hr, {
            'employees': [a_id], 'permissions': ['payroll.view'],
            'scope': 'all', 'action': 'revoke'})
        self.assertNotIn('payroll', role_scope.allowed_pages(self.c, a))


class Visibility(Base):
    def test_hide_page_field_action_server_side(self):
        hr_id, hr = self.make('hr')
        emp_id, emp = self.make()
        permissions.set_visibility(self.c, self.admin, {
            'role': 'hr',
            'rules': {'page:recruitment': False, 'field:salary': False,
                      'field:bank': False, 'action:export': False}})
        self.assertNotIn('recruitment',
                         role_scope.allowed_pages(self.c, hr))
        full = employee_details.read(self.c, hr, {'id': emp_id})
        self.assertNotIn('base_sar', full['details'])
        self.assertNotIn('iban', full['details'])
        self.assertNotIn('total_cost_sar', full['details'])
        with self.assertRaises(core.Error):
            permissions.guard_action(self.c, hr, '/api/ui/export')
        # Admin unaffected; preview reflects draft; reset restores.
        self.assertIn('recruitment',
                      role_scope.allowed_pages(self.c, self.admin))
        preview = permissions.preview_visibility(self.c, self.admin, {
            'role': 'employee', 'rules': {'field:identity': False}})
        self.assertIn('الهوية / الإقامة', preview['hidden_fields'])
        permissions.set_visibility(self.c, self.admin,
                                   {'role': 'hr', 'reset': True})
        self.assertIn('recruitment',
                      role_scope.allowed_pages(self.c, hr))
        with self.assertRaises(core.Error):
            permissions.set_visibility(self.c, hr, {
                'role': 'employee', 'rules': {'page:leave': False}})
        # Admin row is menu-only now (sidebar simplification): page
        # rules are accepted, field/action rules still refused, and
        # his access is never removed.
        permissions.set_visibility(self.c, self.admin, {
            'role': 'admin', 'rules': {'page:leave': False}})
        self.assertNotIn('leave',
                         role_scope.menu_pages(self.c, self.admin))
        self.assertIn('leave',
                      role_scope.allowed_pages(self.c, self.admin))
        with self.assertRaises(core.Error):
            permissions.set_visibility(self.c, self.admin, {
                'role': 'admin', 'rules': {'field:salary': False}})


class FlexBuilder(Base):
    def chain(self):
        mgr_id, mgr = self.make('manager')
        sup_id, sup = self.make('supervisor')
        w_id, worker = self.make()
        branch = structure.branch(self.c, self.admin,
                                  {'code': 'B', 'name': 'B', 'city': 'X'})
        dep = structure.department(self.c, self.admin,
                                   {'branch': branch, 'name': 'Ops'})
        pos = structure.position(self.c, self.admin,
                                 {'department': dep, 'title': 'Member'})
        structure.assign(self.c, self.admin,
                         {'employee': sup_id, 'position': pos,
                          'manager': mgr_id})
        structure.assign(self.c, self.admin,
                         {'employee': w_id, 'position': pos,
                          'manager': sup_id})
        return mgr, sup, worker

    def test_custom_type_eligibility_condition_chain(self):
        mgr, sup, worker = self.chain()
        hr_id, hr = self.make('hr')
        form_id = flexible.save(self.c, hr, {
            'name': 'طلب تجريبي', 'name_en': 'Test request',
            'description': 'وصف', 'icon': 'star', 'color': '#123456',
            'enabled': True,
            'eligibility': {'mode': 'roles', 'roles': ['employee']},
            'fields': [
                {'key': 'amount', 'label': 'المبلغ', 'type': 'money',
                 'required': True},
                {'key': 'detail', 'label': 'تفاصيل', 'type': 'textarea',
                 'required': True,
                 'show_if': {'field': 'amount', 'equals': 100}},
                {'key': 'choices', 'label': 'خيارات',
                 'type': 'multiselect', 'required': False,
                 'options': ['أ', 'ب']},
            ],
            'steps': [
                {'type': 'manager'},
                {'type': 'role', 'value': 'manager',
                 'condition': {'field': 'amount', 'op': 'gt',
                               'value': 1000}},
                {'type': 'role', 'value': 'hr'},
            ]})
        form = [f for f in flexible.snapshot(self.c, worker)['flex_forms']
                if f['id'] == form_id][0]
        # HR manages types (sees it in the builder) but is not eligible
        # to submit it; a non-manager ineligible role does not see it.
        self.assertFalse(flexible.eligible(
            self.c, hr, flexible.definition(self.c.execute(
                'SELECT * FROM flex_forms WHERE id=?',
                (form_id,)).fetchone())))
        with self.assertRaises(core.Error):
            flexible.submit(self.c, hr, {
                'form_id': form_id, 'version': form['version'],
                'answers': {'amount': 50}})
        # Small amount: manager step skipped by condition (2 stages).
        small = flexible.submit(self.c, worker, {
            'form_id': form_id, 'version': form['version'],
            'answers': {'amount': 50, 'choices': ['أ']}})
        row = self.c.execute('SELECT * FROM flex_requests WHERE id=?',
                             (small,)).fetchone()
        self.assertEqual(len(__import__('json').loads(row['route'])), 2)
        flexible.decide(self.c, sup, {'id': small, 'stage': 1,
                                      'decision': 'approved',
                                      'note': 'تمام'})
        flexible.decide(self.c, hr, {'id': small, 'stage': 2,
                                     'decision': 'approved', 'note': ''})
        row = self.c.execute('SELECT status FROM flex_requests WHERE id=?',
                             (small,)).fetchone()
        self.assertEqual(row[0], 'approved')
        # Large amount: conditional manager step included (3 stages),
        # notifications recorded for approvers.
        large = flexible.submit(self.c, worker, {
            'form_id': form_id, 'version': form['version'],
            'answers': {'amount': 5000}})
        row = self.c.execute('SELECT * FROM flex_requests WHERE id=?',
                             (large,)).fetchone()
        self.assertEqual(len(__import__('json').loads(row['route'])), 3)
        notices = self.c.execute(
            'SELECT count(*) FROM automation_notices WHERE target=?',
            (large,)).fetchone()[0]
        self.assertGreater(notices, 0)

    def test_examples_and_auto_step(self):
        mgr, sup, worker = self.chain()
        created = flexible.examples(self.c, self.admin, {})['created']
        self.assertEqual(len(created), 3)
        self.assertEqual(flexible.examples(self.c, self.admin, {})
                         ['created'], [])
        form_id = flexible.save(self.c, self.admin, {
            'name': 'تلقائي', 'description': '', 'enabled': True,
            'fields': [{'key': 'note', 'label': 'ملاحظة', 'type': 'text',
                        'required': True}],
            'steps': [{'type': 'role', 'value': 'hr',
                       'auto': 'approved'}]})
        form = [f for f in flexible.snapshot(self.c, worker)['flex_forms']
                if f['id'] == form_id][0]
        req = flexible.submit(self.c, worker, {
            'form_id': form_id, 'version': form['version'],
            'answers': {'note': 'x'}})
        status = self.c.execute(
            'SELECT status FROM flex_requests WHERE id=?',
            (req,)).fetchone()[0]
        self.assertEqual(status, 'approved')


if __name__ == '__main__':
    unittest.main()

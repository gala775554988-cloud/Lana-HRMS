"""Employee documents section in the profile (replaces archiving log).

Synthetic data only. Covers upload of PDF/JPG/PNG/WebP, preview bytes
equal to download bytes, delete, employee/finance/payroll isolation,
supervisor/manager subtree scope, documents.manage grant scopes,
named field errors, genuinely optional expiry, and the profile
payload (documents + can_manage_documents, no history).
"""
import base64
import os
import tempfile
import unittest
from pathlib import Path

import core
import documents as d
import structure
import ui_workspace

PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII=')
JPG = b'\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9'
WEBP = b'RIFF\x10\x00\x00\x00WEBPVP8 \x04\x00\x00\x00\x00\x00\x00\x00'
PDF = b'%PDF-1.4\n%%EOF'


def b64(raw):
    return base64.b64encode(raw).decode()


class EmployeeDocumentsTest(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault(
            'MADAR_DATA_KEYS',
            '{"t1":"' + base64.b64encode(
                b'0123456789abcdef0123456789abcdef').decode() + '"}')
        os.environ.setdefault('MADAR_DATA_ACTIVE_KEY', 't1')
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'db'
        core.bootstrap(self.path, 'admin', 'very-long-password')
        self.c = core.connect(self.path)
        self.admin = self.c.execute('SELECT * FROM users').fetchone()
        branch = structure.branch(self.c, self.admin,
                                  {'code': 'B', 'name': 'B', 'city': 'R'})
        dept = structure.department(self.c, self.admin,
                                    {'branch': branch, 'name': 'D'})
        self.position = structure.position(
            self.c, self.admin, {'department': dept, 'title': 'P'})

        def make(name, role='employee', system_role=None):
            emp = core.add_employee(self.c, self.admin, {
                'number': name, 'name': name, 'department': 'D',
                'base': 100})
            uid = core.add_user(self.c, self.admin, {
                'username': name, 'password': 'very-long-password',
                'role': role, 'employee': emp})
            if system_role:
                self.c.execute(
                    'UPDATE users SET system_role=? WHERE id=?',
                    (system_role, uid))
            user = self.c.execute(
                'SELECT * FROM users WHERE id=?', (uid,)).fetchone()
            return emp, user

        # Org chart: mgr -> sup -> worker; outsider stands alone.
        self.mgr_emp, self.mgr = make('mgr')
        self.sup_emp, self.sup = make('sup')
        self.worker_emp, self.worker = make('worker')
        self.outsider_emp, self.outsider = make('outsider')
        for emp, manager in ((self.mgr_emp, None), (self.sup_emp, self.mgr_emp),
                             (self.worker_emp, self.sup_emp),
                             (self.outsider_emp, None)):
            structure.assign(self.c, self.admin, {
                'employee': emp, 'position': self.position,
                'manager': manager})
        _, self.hr = make('hr', role='hr')
        _, self.finance = make('finance', role='finance')
        _, self.payroll = make('payroll', role='finance',
                               system_role='payroll')

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()

    def upload(self, user, employee, raw=PDF, **over):
        data = {'employee': employee, 'kind': 'identity',
                'reference': 'هوية تجريبية', 'content': b64(raw)}
        data.update(over)
        return d.upload(self.c, user, data)

    def grant(self, user, scope):
        self.c.execute(
            'INSERT INTO permission_grants'
            '(org,user_id,permission,scope,granted_by) VALUES (?,?,?,?,?)',
            (user['org'], user['id'], 'documents.manage', scope,
             self.admin['id']))

    def test_upload_image_and_pdf_preview_equals_download(self):
        cases = [(PDF, 'application/pdf'), (PNG, 'image/png'),
                 (JPG, 'image/jpeg'), (WEBP, 'image/webp')]
        for raw, mime in cases:
            with self.subTest(mime=mime):
                i = self.upload(self.hr, self.worker_emp, raw,
                                reference=mime)
                preview_bytes, preview_mime = d.preview(self.c, self.hr, i)
                download_bytes, download_mime = d.download_file(
                    self.c, self.hr, i)
                self.assertEqual(preview_bytes, raw)
                self.assertEqual(download_bytes, raw)
                self.assertEqual(preview_mime, mime)
                self.assertEqual(download_mime, mime)
                self.assertEqual(d.download(self.c, self.hr, i), raw)
                stored = self.c.execute(
                    'SELECT content,mime FROM documents WHERE id=?',
                    (i,)).fetchone()
                self.assertEqual(stored['mime'], mime)
                # Existing encryption envelope still seals the content.
                self.assertTrue(bytes(stored['content']).startswith(
                    b'MADAR-A256GCM-1:'))
        rows = d.list_for_employee(self.c, self.hr, self.worker_emp)
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(r['employee'] == self.worker_emp for r in rows))
        self.assertTrue(all('content' not in r for r in rows))

    def test_delete_and_list_refresh(self):
        i = self.upload(self.worker, self.worker_emp)
        self.assertEqual(
            [r['id'] for r in d.list_for_employee(
                self.c, self.worker, self.worker_emp)], [i])
        self.assertEqual(d.delete(self.c, self.worker, {'id': i}), i)
        self.assertEqual(
            d.list_for_employee(self.c, self.worker, self.worker_emp), [])
        with self.assertRaises(core.Error):
            d.download(self.c, self.worker, i)
        with self.assertRaises(core.Error):
            d.delete(self.c, self.worker, {'id': i})

    def test_employee_isolation_and_finance_payroll_denied(self):
        i = self.upload(self.worker, self.worker_emp)
        for user in (self.outsider, self.finance, self.payroll):
            with self.subTest(user=user['username']):
                self.assertFalse(d.can_manage(self.c, user, self.worker_emp))
                with self.assertRaises(core.Error):
                    d.list_for_employee(self.c, user, self.worker_emp)
                with self.assertRaises(core.Error):
                    d.download(self.c, user, i)
                with self.assertRaises(core.Error):
                    d.preview(self.c, user, i)
                with self.assertRaises(core.Error):
                    d.delete(self.c, user, {'id': i})
                if user is self.outsider:
                    # Legacy self-service: a plain employee's upload is
                    # filed under themself, never under the named other
                    # employee.
                    filed = self.upload(user, self.worker_emp)
                    self.assertEqual(self.c.execute(
                        'SELECT employee FROM documents WHERE id=?',
                        (filed,)).fetchone()[0], self.outsider_emp)
                else:
                    with self.assertRaises(core.Error):
                        self.upload(user, self.worker_emp)
        filed = self.upload(self.worker, self.outsider_emp)
        self.assertEqual(self.c.execute(
            'SELECT employee FROM documents WHERE id=?',
            (filed,)).fetchone()[0], self.worker_emp)
        # Finance/payroll cannot manage even their own documents.
        self.assertFalse(d.can_manage(
            self.c, self.finance, self.finance['employee']))
        self.assertEqual(d.snapshot(self.c, self.finance)['documents'], [])
        self.assertEqual(d.snapshot(self.c, self.payroll)['documents'], [])

    def test_admin_hr_all_and_manager_supervisor_subtree(self):
        i = self.upload(self.mgr, self.worker_emp)  # manager, in subtree
        self.assertEqual(d.download(self.c, self.sup, i), PDF)
        self.assertEqual(
            [r['id'] for r in d.list_for_employee(
                self.c, self.sup, self.worker_emp)], [i])
        for user in (self.admin, self.hr):
            self.assertTrue(d.can_manage(self.c, user, self.outsider_emp))
            self.assertEqual(d.download(self.c, user, i), PDF)
        # Outside the tree: manager/supervisor have no authority.
        for user, employee in ((self.mgr, self.outsider_emp),
                               (self.sup, self.outsider_emp),
                               (self.sup, self.mgr_emp)):
            with self.subTest(user=user['username'], employee=employee):
                self.assertFalse(d.can_manage(self.c, user, employee))
                with self.assertRaises(core.Error):
                    self.upload(user, employee)
                with self.assertRaises(core.Error):
                    d.list_for_employee(self.c, user, employee)
        with self.assertRaises(core.Error):
            d.download(self.c, self.sup, self.upload(
                self.hr, self.outsider_emp))
        # Supervisor snapshot carries team documents, not outsiders'.
        snap_ids = {r['employee']
                    for r in d.snapshot(self.c, self.sup)['documents']}
        self.assertIn(self.worker_emp, snap_ids)
        self.assertNotIn(self.outsider_emp, snap_ids)
        # Manager may delete inside the subtree.
        self.assertEqual(d.delete(self.c, self.mgr, {'id': i}), i)

    def test_documents_manage_grant_scopes(self):
        # 'own' grant does not widen past the employee themself.
        self.grant(self.outsider, 'own')
        self.assertTrue(d.can_manage(
            self.c, self.outsider, self.outsider_emp))
        self.assertFalse(d.can_manage(
            self.c, self.outsider, self.worker_emp))
        # 'all' grant widens to every employee.
        self.c.execute(
            "UPDATE permission_grants SET scope='all' WHERE user_id=?",
            (self.outsider['id'],))
        self.assertTrue(d.can_manage(
            self.c, self.outsider, self.worker_emp))
        i = self.upload(self.outsider, self.worker_emp)
        self.assertEqual(d.download(self.c, self.outsider, i), PDF)
        self.assertEqual(d.delete(self.c, self.outsider, {'id': i}), i)
        # 'team' grant: explicit-employee lead gains their subtree only.
        lead_emp, lead = self.sup_emp, None
        self.c.execute(
            "UPDATE users SET system_role='employee' WHERE id=?",
            (self.sup['id'],))
        lead = self.c.execute('SELECT * FROM users WHERE id=?',
                              (self.sup['id'],)).fetchone()
        self.assertFalse(d.can_manage(self.c, lead, self.worker_emp))
        self.grant(lead, 'team')
        self.assertTrue(d.can_manage(self.c, lead, self.worker_emp))
        self.assertFalse(d.can_manage(self.c, lead, self.outsider_emp))
        self.assertEqual(lead_emp, self.sup_emp)

    def test_named_field_errors(self):
        cases = [
            ({'content': b64(b'not a document')}, 'file'),
            ({'content': b64(b'GIF89a' + b'\x00' * 20)}, 'file'),
            ({'content': '!!!not-base64!!!'}, 'file'),
            ({'content': b64(b'%PDF-1.4\n' + b'x' * (1024 * 1024))}, 'file'),
            ({'kind': 'visa'}, 'kind'),
            ({'kind': ''}, 'kind'),
            ({'reference': ''}, 'reference'),
            ({'reference': 'x' * 101}, 'reference'),
            ({'expires': '2027-13-01'}, 'expires'),
            ({'issued': '2027-01-02', 'expires': '2027-01-01'}, 'expires'),
        ]
        for over, field in cases:
            with self.subTest(field=field, over=list(over)):
                with self.assertRaises(core.Error) as ctx:
                    self.upload(self.hr, self.worker_emp, **over)
                self.assertEqual(ctx.exception.field, field)
                self.assertIn(':', str(ctx.exception))

    def test_expiry_genuinely_optional(self):
        # Identity without any expiry: stored as NULL, approvable, and
        # produces no expiry alert.
        i = self.upload(self.worker, self.worker_emp, kind='identity',
                        expires='')
        row = self.c.execute(
            'SELECT expires,status FROM documents WHERE id=?',
            (i,)).fetchone()
        self.assertIsNone(row['expires'])
        d.decide(self.c, self.hr, {'id': i, 'status': 'approved'})
        alerts = d.snapshot(self.c, self.hr)['expiry_alerts']
        self.assertNotIn(i, [a['id'] for a in alerts])
        # Missing key entirely is optional too.
        j = d.upload(self.c, self.worker, {
            'employee': self.worker_emp, 'kind': 'residency',
            'reference': 'إقامة', 'content': b64(PNG)})
        self.assertIsNone(self.c.execute(
            'SELECT expires FROM documents WHERE id=?', (j,)).fetchone()[0])

    def test_profile_payload_documents_without_history(self):
        i = self.upload(self.hr, self.worker_emp, PNG)
        profile = ui_workspace.employee_profile(
            self.c, self.hr, {'id': self.worker_emp})
        self.assertNotIn('history', profile)
        self.assertTrue(profile['can_manage_documents'])
        self.assertEqual([r['id'] for r in profile['documents']], [i])
        own = ui_workspace.employee_profile(
            self.c, self.worker, {'id': self.worker_emp})
        self.assertTrue(own['can_manage_documents'])
        self.assertEqual([r['id'] for r in own['documents']], [i])
        finance = ui_workspace.employee_profile(
            self.c, self.finance, {'id': self.worker_emp})
        self.assertFalse(finance['can_manage_documents'])
        self.assertEqual(finance['documents'], [])
        # Archiving history data itself is untouched by the profile.
        self.assertIsNotNone(self.c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='employee_history'").fetchone())

    def test_delete_route_registered(self):
        import server
        self.assertIs(server.MUTATION_ROUTES['/api/documents/delete'],
                      d.delete)


if __name__ == '__main__':
    unittest.main()

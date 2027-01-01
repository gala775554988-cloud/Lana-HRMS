"""Item 25: «بلّغ عن مشكلة» internal problem reports (synthetic data).

Cycle: employee reports from a page -> org system admin sees it (page,
role, time recorded server-side) with an internal notice -> admin moves
status new/in_progress/closed. HR and other employees get 403 on the
list/status routes, empty descriptions are refused with a named error,
and a second organization is fully isolated.
"""
import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

os.environ.setdefault('MADAR_MFA_ENFORCEMENT', 'off')

import access
import core
import postgres_rls
import problem_reports
import role_scope
import server


class ProblemReportsBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / 'db')
        core.bootstrap(self.db, 'admin', 'synthetic-password')
        self.c = core.connect(self.db)
        self.admin = self.c.execute(
            "SELECT * FROM users WHERE username='admin'").fetchone()
        self.employee = self.make_user('worker', 'employee')
        self.other = self.make_user('other', 'employee')
        self.hr = self.make_user('hruser', 'hr')
        # Second organization with its own admin + employee.
        org2 = self.c.execute(
            'INSERT INTO organizations(name) VALUES (?)',
            ('منشأة ثانية اصطناعية',)).lastrowid
        self.org2 = org2
        self.admin2 = self.raw_user(org2, 'admin2', 'admin', 'admin')
        emp2 = self.c.execute(
            'INSERT INTO employees(org,number,name,department,base) '
            'VALUES (?,?,?,?,?)',
            (org2, '9001', 'موظف المنشأة الثانية', 'D', 100)).lastrowid
        self.employee2 = self.raw_user(
            org2, 'worker2', 'employee', None, employee=emp2)
        self.c.commit()

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()

    def make_user(self, name, role):
        emp = core.add_employee(
            self.c, self.admin,
            dict(number=name, name=name, department='D', base=100))
        uid = core.add_user(
            self.c, self.admin,
            dict(username=name, password='synthetic-password',
                 role=role, employee=emp))
        return self.c.execute(
            'SELECT * FROM users WHERE id=?', (uid,)).fetchone()

    def raw_user(self, org, name, role, system_role, employee=None):
        uid = self.c.execute(
            'INSERT INTO users(org,username,password,role,employee,'
            'system_role) VALUES (?,?,?,?,?,?)',
            (org, name, self.admin['password'], role, employee,
             system_role)).lastrowid
        return self.c.execute(
            'SELECT * FROM users WHERE id=?', (uid,)).fetchone()

    def notices(self, user):
        return self.c.execute(
            'SELECT * FROM automation_notices WHERE org=? AND '
            'recipient=? AND kind=?',
            (user['org'], user['id'], 'problem_report')).fetchall()


class ProblemReportCycle(ProblemReportsBase):
    def test_employee_reports_admin_sees_notice_and_closes(self):
        result = problem_reports.submit(self.c, self.employee, {
            'description': 'زر الحفظ لا يستجيب في صفحة الإجازات',
            'category': 'bug', 'page': 'leave',
            # Spoofed client identity must be ignored server-side.
            'role': 'admin', 'user_id': self.admin['id'],
            'org': self.org2, 'employee': self.other['employee'],
        })
        self.assertEqual(result['message'], 'تم إرسال بلاغك')
        report_id = result['id']
        row = self.c.execute(
            'SELECT * FROM problem_reports WHERE id=?',
            (report_id,)).fetchone()
        self.assertEqual(row['org'], self.admin['org'])
        self.assertEqual(row['user_id'], self.employee['id'])
        self.assertEqual(row['employee'], self.employee['employee'])
        self.assertEqual(row['role'], 'employee')
        self.assertEqual(row['page'], 'leave')
        self.assertEqual(row['category'], 'bug')
        self.assertEqual(row['status'], 'new')
        self.assertTrue(row['created_at'])

        listed = problem_reports.list_reports(self.c, self.admin)
        self.assertEqual([r['id'] for r in listed], [report_id])
        self.assertEqual(listed[0]['reporter_name'], 'worker')
        self.assertEqual(listed[0]['role_label'], 'الموظف')
        self.assertEqual(listed[0]['page'], 'leave')
        self.assertEqual(listed[0]['status_label'], 'جديد')
        self.assertEqual(listed[0]['created_at'], row['created_at'])
        self.assertEqual(
            problem_reports.snapshot(self.c, self.admin)
            ['problem_reports'][0]['id'], report_id)

        admin_notices = self.notices(self.admin)
        self.assertEqual(len(admin_notices), 1)
        self.assertEqual(admin_notices[0]['target'], report_id)
        self.assertIn('#%d' % report_id, admin_notices[0]['message'])
        self.assertEqual(self.notices(self.hr), [])
        self.assertEqual(self.notices(self.other), [])
        self.assertEqual(self.notices(self.admin2), [])

        for status, label in (('in_progress', 'قيد المعالجة'),
                              ('closed', 'مغلق')):
            changed = problem_reports.set_status(
                self.c, self.admin,
                {'id': report_id, 'status': status})
            self.assertEqual(changed['status_label'], label)
        self.assertEqual(
            problem_reports.list_reports(self.c, self.admin)
            [0]['status'], 'closed')
        events = [r[0] for r in self.c.execute(
            "SELECT event FROM audit WHERE org=? AND event LIKE "
            "'problem_report.%' ORDER BY id", (self.admin['org'],))]
        self.assertEqual(events, ['problem_report.created',
                                  'problem_report.status',
                                  'problem_report.status'])

    def test_non_admin_cannot_list_or_change_status(self):
        report_id = problem_reports.submit(
            self.c, self.employee,
            {'description': 'بطء عند فتح التقارير',
             'category': 'slow', 'page': 'reports'})['id']
        for user in (self.hr, self.other, self.employee):
            with self.assertRaises(access.Denied):
                problem_reports.list_reports(self.c, user)
            with self.assertRaises(access.Denied):
                problem_reports.set_status(
                    self.c, user,
                    {'id': report_id, 'status': 'closed'})
            self.assertEqual(problem_reports.snapshot(self.c, user), {})

    def test_empty_long_and_bad_input_refused_with_named_errors(self):
        for payload in ({}, {'description': ''},
                        {'description': '   '},
                        {'description': 42}):
            with self.assertRaises(core.Error) as caught:
                problem_reports.submit(self.c, self.employee, payload)
            self.assertIn('وصف المشكلة إلزامي', str(caught.exception))
        with self.assertRaises(core.Error) as caught:
            problem_reports.submit(
                self.c, self.employee,
                {'description': 'x' * 2001})
        self.assertIn('أطول من المسموح', str(caught.exception))
        with self.assertRaises(core.Error) as caught:
            problem_reports.submit(
                self.c, self.employee,
                {'description': 'وصف', 'category': 'whatever'})
        self.assertIn('نوع المشكلة غير صالح', str(caught.exception))
        self.assertEqual(self.c.execute(
            'SELECT count(*) FROM problem_reports').fetchone()[0], 0)

    def test_optional_category_and_page_whitelist(self):
        report_id = problem_reports.submit(
            self.c, self.hr,
            {'description': 'اقتراح تحسين', 'page': 'https://evil.example'}
        )['id']
        row = self.c.execute(
            'SELECT category,page,role FROM problem_reports WHERE id=?',
            (report_id,)).fetchone()
        self.assertEqual(tuple(row), ('other', '', 'hr'))

    def test_second_organization_is_isolated(self):
        report_id = problem_reports.submit(
            self.c, self.employee2,
            {'description': 'مشكلة في المنشأة الثانية',
             'category': 'data', 'page': 'employees'})['id']
        self.assertEqual(
            problem_reports.list_reports(self.c, self.admin), [])
        self.assertEqual(
            [r['id'] for r in
             problem_reports.list_reports(self.c, self.admin2)],
            [report_id])
        self.assertEqual(len(self.notices(self.admin2)), 1)
        self.assertEqual(self.notices(self.admin), [])
        with self.assertRaises(core.Error):
            problem_reports.set_status(
                self.c, self.admin,
                {'id': report_id, 'status': 'closed'})

    def test_admin_report_notifies_other_admins_not_self(self):
        second = self.raw_user(
            self.admin['org'], 'admin-b', 'admin', 'admin')
        problem_reports.submit(
            self.c, self.admin,
            {'description': 'ملاحظة من مدير النظام', 'page': 'security'})
        self.assertEqual(len(self.notices(second)), 1)
        self.assertEqual(self.notices(self.admin), [])

    def test_every_persona_can_report_and_guards_allow_submit_only(self):
        users = {'employee': self.employee, 'hr': self.hr,
                 'admin': self.admin}
        for role in ('supervisor', 'manager', 'hr_manager',
                     'finance', 'payroll'):
            users[role] = self.make_user('u-' + role, role)
        for role, user in users.items():
            result = problem_reports.submit(
                self.c, user,
                {'description': 'بلاغ من دور ' + role, 'page': 'home'})
            recorded = self.c.execute(
                'SELECT role FROM problem_reports WHERE id=?',
                (result['id'],)).fetchone()[0]
            self.assertEqual(recorded, role)
        # Payroll persona fence: submit passes, list/status refused.
        role_scope.guard_route(
            self.c, users['payroll'], '/api/problem-reports/submit')
        with self.assertRaises(core.Error):
            role_scope.guard_route(
                self.c, users['payroll'], '/api/problem-reports/list')
        # Restricted access profile: submit passes, list refused.
        profile = access.save(self.c, self.admin, {
            'name': 'مقيد اصطناعي', 'base_role': 'hr',
            'permissions': ['directory.read']})
        access.assign(self.c, self.admin,
                      {'profile': profile, 'user': self.hr['id']})
        access.guard(self.c, self.hr, '/api/problem-reports/submit', {})
        with self.assertRaises(access.Denied):
            access.guard(self.c, self.hr, '/api/problem-reports/list', {})

    def test_schema_v61_and_rls_org_policy(self):
        self.assertEqual(self.c.execute(
            'SELECT max(version) FROM schema_migrations')
            .fetchone()[0], 62)
        cols = {r[1] for r in self.c.execute(
            'PRAGMA table_info(problem_reports)')}
        self.assertTrue(
            {'org', 'user_id', 'employee', 'role', 'page', 'category',
             'description', 'status', 'created_at'} <= cols)
        policy = postgres_rls.classify({'problem_reports': cols})
        self.assertIn('org =', policy['problem_reports'])
        self.assertIn('madar.org_id', policy['problem_reports'])


class ProblemReportHTTP(ProblemReportsBase):
    def setUp(self):
        super().setUp()
        self.c.execute(
            'UPDATE users SET password=?, must_change_password=0',
            (core.password_hash('synthetic-password'),))
        self.c.commit()
        self.old = server.DB
        server.DB = self.db
        self.http = server.ThreadingHTTPServer(
            ('127.0.0.1', 0), server.Handler)
        threading.Thread(
            target=self.http.serve_forever, daemon=True).start()

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        server.DB = self.old
        super().tearDown()

    def request(self, path, data=None, headers=None):
        conn = http.client.HTTPConnection(
            '127.0.0.1', self.http.server_port, timeout=5)
        try:
            conn.request(
                'GET' if data is None else 'POST', path,
                None if data is None else json.dumps(data),
                {'Content-Type': 'application/json', **(headers or {})})
            response = conn.getresponse()
            return (response.status, json.loads(response.read()),
                    response.getheader('Set-Cookie'))
        finally:
            conn.close()

    def login(self, name):
        code, _, cookie = self.request(
            '/api/login',
            {'username': name, 'password': 'synthetic-password'})
        self.assertEqual(code, 200, name)
        headers = {'Cookie': cookie.split(';')[0]}
        code, state, _ = self.request(
            '/api/state/bootstrap', headers=headers)
        self.assertEqual(code, 200)
        return {**headers, 'X-CSRF-Token': state['csrf']}

    def test_http_cycle_and_403_for_non_admins(self):
        employee = self.login('worker')
        hr = self.login('hruser')
        admin = self.login('admin')

        # Unauthenticated and CSRF-less submits are refused.
        self.assertEqual(self.request(
            '/api/problem-reports/submit',
            {'description': 'x'})[0], 401)
        self.assertEqual(self.request(
            '/api/problem-reports/submit', {'description': 'x'},
            {'Cookie': employee['Cookie']})[0], 403)

        code, body, _ = self.request(
            '/api/problem-reports/submit',
            {'description': 'الصفحة لا تحمل', 'category': 'bug',
             'page': 'leave'}, employee)
        self.assertEqual(code, 200)
        report_id = body['result']['id']
        self.assertEqual(body['result']['message'], 'تم إرسال بلاغك')

        code, body, _ = self.request(
            '/api/problem-reports/submit',
            {'description': '  '}, employee)
        self.assertEqual(code, 400)
        self.assertIn('وصف المشكلة إلزامي', body['error'])

        for actor in (employee, hr):
            self.assertEqual(self.request(
                '/api/problem-reports/list', {}, actor)[0], 403)
            self.assertEqual(self.request(
                '/api/problem-reports/status',
                {'id': report_id, 'status': 'closed'}, actor)[0], 403)

        code, body, _ = self.request(
            '/api/problem-reports/list', {}, admin)
        self.assertEqual(code, 200)
        self.assertEqual([r['id'] for r in body['result']],
                         [report_id])
        self.assertEqual(body['result'][0]['page'], 'leave')
        self.assertEqual(body['result'][0]['role'], 'employee')

        code, _, _ = self.request(
            '/api/problem-reports/status',
            {'id': report_id, 'status': 'in_progress'}, admin)
        self.assertEqual(code, 200)

        # Admin state carries the list; HR admin-section state does not.
        code, state, _ = self.request(
            '/api/state/admin', headers=admin)
        self.assertEqual(code, 200)
        self.assertEqual(
            [r['id'] for r in state['problem_reports']], [report_id])
        self.assertEqual(state['problem_reports'][0]['status'],
                         'in_progress')
        code, state, _ = self.request('/api/state/admin', headers=hr)
        self.assertEqual(code, 200)
        self.assertNotIn('problem_reports', state)


if __name__ == '__main__':
    unittest.main()

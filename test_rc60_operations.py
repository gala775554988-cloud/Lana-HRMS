import datetime as dt
import tempfile
import unittest
from pathlib import Path

import core
import integrations
import notify_channels
import payroll_final
import postgres_rls
import statutory_exports
import structure
import work_sites


class Rc60Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'db'
        core.bootstrap(self.db, 'admin', 'admin-password-1')
        self.c = core.connect(self.db)
        self.c.execute('BEGIN IMMEDIATE')
        self.admin = dict(self.c.execute(
            "SELECT * FROM users WHERE username='admin'").fetchone())
        self.hr = self._user('hr1', 'hr')
        self.fin1 = self._user('fin1', 'finance')
        self.fin2 = self._user('fin2', 'finance')
        self.fin3 = self._user('fin3', 'finance')
        self.emp = core.add_employee(self.c, self.admin, {
            'number': '001', 'name': 'موظف تجريبي', 'department': 'التشغيل',
            'base': 300000, 'allowance': 0, 'balance': 30})
        self.branch = structure.branch(self.c, self.admin, {
            'code': 'RUH', 'name': 'الرياض', 'city': 'الرياض'})

    def _user(self, name, role):
        uid = self.c.execute(
            'INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',
            (self.admin['org'], name, self.admin['password'], role)).lastrowid
        return dict(self.c.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone())

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()

    def site(self):
        return work_sites.create_site(self.c, self.hr, {
            'branch': self.branch, 'code': 'site1', 'name': 'موقع التشغيل',
            'city': 'الرياض', 'address': 'طريق الملك فهد'})

    def test_work_site_crud_assignment_and_permissions(self):
        site = self.site()
        work_sites.assign_employee(self.c, self.hr,
                                   {'employee': self.emp, 'site': site})
        snap = work_sites.snapshot(self.c, self.hr)
        self.assertEqual(snap['work_sites'][0]['employees'], 1)
        self.assertEqual(snap['employee_work_sites'][0]['site_code'], 'SITE1')
        self.assertEqual(len(snap['employee_work_site_history']), 1)
        work_sites.update_site(self.c, self.hr, {'id': site, 'name': 'موقع محدث'})
        self.assertEqual(work_sites.snapshot(self.c, self.hr)
                         ['work_sites'][0]['name'], 'موقع محدث')
        with self.assertRaises(core.Error):  # finance cannot manage sites
            work_sites.create_site(self.c, self.fin1, {
                'branch': self.branch, 'code': 'X', 'name': 'x', 'city': 'x'})
        with self.assertRaises(core.Error):  # duplicate code rejected
            work_sites.create_site(self.c, self.hr, {
                'branch': self.branch, 'code': 'SITE1', 'name': 'x', 'city': 'x'})
        # Cross-tenant isolation at application level
        org2 = self.c.execute("INSERT INTO organizations(name) VALUES ('أخرى')").lastrowid
        other = {'org': org2, 'id': 999, 'role': 'hr', 'employee': None}
        self.assertEqual(work_sites.snapshot(self.c, other)['work_sites'], [])

    def test_device_registry_and_punch_import_sync(self):
        site = self.site()
        device = work_sites.create_device(self.c, self.hr, {
            'site': site, 'code': 'fp1', 'name': 'بصمة المدخل',
            'kind': 'fingerprint', 'serial': 'SN-1'})
        csv_text = ('employee_number,day,arrival,departure\n'
                    '001,2026-12-01,08:00,16:00\n')
        batch = integrations.preview(self.c, self.hr,
                                     {'csv': csv_text, 'source': 'device',
                                      'device': device})
        self.assertEqual(integrations.apply(self.c, self.hr, {'id': batch}), 1)
        row = self.c.execute('SELECT source,site FROM attendance').fetchone()
        self.assertEqual((row['source'], row['site']), ('device:FP1', site))
        dev = work_sites.snapshot(self.c, self.hr)['attendance_devices'][0]
        self.assertEqual(dev['last_sync_rows'], 1)
        self.assertIsNotNone(dev['last_sync_at'])
        work_sites.update_device(self.c, self.hr,
                                 {'id': device, 'status': 'maintenance'})
        with self.assertRaises(core.Error):  # inactive device cannot sync
            integrations.preview(self.c, self.hr,
                                 {'csv': csv_text, 'source': 'device',
                                  'device': device})

    def _draft_reviewed(self, period='2026-12'):
        run = core.draft(self.c, self.fin1, {'period': period})
        core.review(self.c, self.fin2, {'id': run})
        return run

    def test_final_approval_requires_third_independent_user(self):
        run = self._draft_reviewed()
        for user in (self.fin1, self.fin2):  # creator and reviewer blocked
            with self.assertRaises(core.Error):
                payroll_final.approve_final(self.c, user, {'id': run})
        with self.assertRaises(core.Error):  # hr lacks finance permission
            payroll_final.approve_final(self.c, self.hr, {'id': run})
        payroll_final.approve_final(self.c, self.fin3, {'id': run, 'note': 'اعتماد'})
        status = self.c.execute('SELECT status FROM payroll WHERE id=?',
                                (run,)).fetchone()[0]
        self.assertEqual(status, 'approved')
        approval = payroll_final.snapshot(self.c, self.fin1)[
            'payroll_final_approvals'][0]
        self.assertEqual(approval['total_net'], 300000)
        with self.assertRaises(core.Error):  # cannot approve twice
            payroll_final.approve_final(self.c, self.admin, {'id': run})

    def test_absence_deduction_off_by_default_then_configurable(self):
        run = core.draft(self.c, self.fin1, {'period': '2026-11'})
        self.assertEqual(payroll_final.snapshot(self.c, self.fin1)
                         ['payroll_absence_lines'], [])
        # December 2026: enable policy, employee present 1 workday, on
        # approved leave 2 workdays; the rest counts as absence.
        payroll_final.save_policy(self.c, self.fin1, {
            'enabled': True, 'divisor_days': 30, 'deduct_percent': 100,
            'weekend_days': [4, 5]})
        self.c.execute(
            "INSERT INTO attendance(org,employee,day,arrival,departure) "
            "VALUES (?,?, '2026-12-01','08:00','16:00')",
            (self.admin['org'], self.emp))
        self.c.execute(
            "INSERT INTO requests(org,employee,start,end,days,status) "
            "VALUES (?,?, '2026-12-02','2026-12-03',2,'approved')",
            (self.admin['org'], self.emp))
        run = core.draft(self.c, self.fin1, {'period': '2026-12'})
        line = payroll_final.snapshot(self.c, self.fin1)['payroll_absence_lines'][0]
        self.assertEqual(line['present_days'], 1)
        self.assertEqual(line['leave_days'], 2)
        self.assertEqual(line['absence_days'],
                         line['workdays'] - 3)
        expected = round(300000 / 30 * line['absence_days'])
        self.assertEqual(line['amount'], min(expected, 300000))
        net = self.c.execute('SELECT net,deduction FROM payroll_lines WHERE run=?',
                             (run,)).fetchone()
        self.assertEqual(net['deduction'], line['amount'])
        self.assertEqual(net['net'], 300000 - line['amount'])

    def test_notify_channels_local_provider_and_retry(self):
        notify_channels.configure(self.c, self.admin,
                                  {'channel': 'email', 'enabled': True,
                                   'sender': 'مدار'})
        msg = notify_channels.queue(self.c, self.hr, {
            'channel': 'email', 'recipient': 'emp@example.com',
            'template_code': 'payslip_ready',
            'values': {'name': 'موظف', 'period': '2026-12'}})
        with self.assertRaises(core.Error):  # disabled channel
            notify_channels.queue(self.c, self.hr, {
                'channel': 'sms', 'recipient': '+966500000000',
                'template_code': 'payslip_ready',
                'values': {'name': 'موظف', 'period': '2026-12'}})
        with self.assertRaises(core.Error):  # bad recipient
            notify_channels.queue(self.c, self.hr, {
                'channel': 'email', 'recipient': 'not-an-email',
                'template_code': 'payslip_ready',
                'values': {'name': 'موظف', 'period': '2026-12'}})
        result = notify_channels.process(self.c, self.hr)
        self.assertEqual(result, {'sent': 1, 'failed': 0})
        outbox = notify_channels.snapshot(self.c, self.hr)['notify_outbox'][0]
        self.assertEqual(outbox['status'], 'sent_local')
        self.assertIn('2026-12', outbox['body'])
        # Retry path with a failing provider: backoff then final failure.
        msg2 = notify_channels.queue(self.c, self.hr, {
            'channel': 'email', 'recipient': 'emp2@example.com',
            'template_code': 'approval_pending', 'values': {'name': 'مدير'}})
        def boom(message):
            raise RuntimeError('provider down')
        now = dt.datetime(2026, 12, 16, 9, 0, 0)
        for step in range(3):
            notify_channels.process(self.c, self.hr, provider=boom,
                                    now=now + dt.timedelta(hours=step))
        row = self.c.execute('SELECT status,attempts FROM notify_outbox WHERE id=?',
                             (msg2,)).fetchone()
        self.assertEqual((row['status'], row['attempts']), ('failed', 3))

    def test_internal_exports_require_approved_data_and_label(self):
        run = self._draft_reviewed()
        with self.assertRaises(core.Error):  # not finally approved yet
            statutory_exports.prepare_wps(self.c, self.fin1, {'run': run})
        payroll_final.approve_final(self.c, self.fin3, {'id': run})
        # تحقق حماية الأجور يسمي النقص ويمنع التصدير قبل إكماله
        check = statutory_exports.validate_wps(
            self.c, self.fin1, {'run': run})
        self.assertFalse(check['ready'])
        self.assertIn('لا يوجد آيبان معتمد',
                      check['problems'][0]['gaps'])
        with self.assertRaises(core.Error) as ctx:
            statutory_exports.prepare_wps(self.c, self.fin1, {'run': run})
        self.assertIn('(001)', str(ctx.exception))
        self.c.execute(
            "INSERT INTO bank_accounts(org,employee,iban_cipher,last4,"
            "status,creator) VALUES (?,?,?,?,'approved',?)",
            (self.admin['org'], self.emp, 'sealed', '1234',
             self.fin1['id']))
        self.c.execute(
            'INSERT INTO employee_details(org,employee,details,'
            'identity_hmac,updated_by) VALUES (?,?,?,?,?) '
            'ON CONFLICT(org,employee) DO UPDATE SET '
            'identity_hmac=excluded.identity_hmac',
            (self.admin['org'], self.emp, '{}', 'hmac',
             self.fin1['id']))
        result = statutory_exports.prepare_wps(self.c, self.fin1, {'run': run})
        self.assertFalse(result['official'])
        self.assertEqual(result['missing_iban'], [])
        export = statutory_exports.snapshot(self.c, self.fin1)['statutory_exports'][0]
        self.assertEqual(export['status'], 'prepared_internal')
        self.assertIn('employee_number', export['content'])
        self.assertEqual(len(export['sha256']), 64)
        with self.assertRaises(core.Error):  # no approved insurance records
            statutory_exports.prepare_gosi(self.c, self.fin1, {'period': '2026-12'})
        self.c.execute(
            'INSERT INTO insurance_monthly(org,employee,period,employee_amount,'
            'employer_amount,reference,status,created_by) VALUES (?,?,?,?,?,?,?,?)',
            (self.admin['org'], self.emp, '2026-12', 10000, 12000, 'REF-1',
             'approved', self.fin1['id']))
        gosi = statutory_exports.prepare_gosi(self.c, self.fin1,
                                              {'period': '2026-12'})
        self.assertEqual(gosi['total_halalas'], 22000)
        self.assertTrue(statutory_exports.snapshot(self.c, self.fin1)
                        ['statutory_checklist'])

    def test_new_tables_classified_for_rls(self):
        cols = {}
        for (table,) in self.c.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"):
            cols[table] = {r[1] for r in self.c.execute(
                f'PRAGMA table_info({table})')}
        policies = postgres_rls.classify(cols)
        for table in ('work_sites', 'employee_work_sites', 'attendance_devices',
                      'payroll_final_approvals', 'payroll_absence_policies',
                      'payroll_absence_lines', 'notify_channels',
                      'notify_templates', 'notify_outbox', 'statutory_exports'):
            self.assertIn('org', cols[table], table)
            self.assertIn('madar.org_id', policies[table], table)
        self.assertEqual(len(policies), 169)  # +5 جداول المستشفيات


if __name__ == '__main__':
    unittest.main()

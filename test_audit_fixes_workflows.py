"""Regression tests for audit 2026-12-26 workflow findings W1-W7."""
import calendar
import datetime as dt
import tempfile
import unittest
from pathlib import Path

import core
import accounting
import approvals
import banking
import flexible
import inbox
import loans
import payslips
import payroll_extra
import payroll_final
import personnel_changes as pc
import portal
import reports
import scheduling
import structure
import tasks
import attendance_requests as ar


class AuditWorkflowsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        p = Path(self.tmp.name) / 'db'
        core.initialize(p)
        self.c = core.connect(p)
        c = self.c
        c.execute("INSERT INTO organizations VALUES(1,'One'),(2,'Two')")
        for i, org, role in [(1, 1, 'admin'), (2, 1, 'hr'), (3, 1, 'finance'),
                             (4, 1, 'finance'), (5, 1, 'finance'), (6, 2, 'admin')]:
            c.execute('INSERT INTO users(id,org,username,password,role) VALUES(?,?,?,?,?)',
                      (i, org, 'u' + str(i), 'unused', role))
        self.a, self.h, self.f1, self.f2, self.f3, self.other = \
            c.execute('SELECT * FROM users ORDER BY id').fetchall()
        self.e = core.add_employee(c, self.a, {'number': '001', 'name': 'Worker',
                                               'department': 'D', 'base': 600000,
                                               'allowance': 100000, 'balance': 30})
        self.mgr = core.add_employee(c, self.a, {'number': '002', 'name': 'Manager',
                                                 'department': 'D', 'base': 800000,
                                                 'allowance': 100000, 'balance': 30})
        self.alt = core.add_employee(c, self.a, {'number': '003', 'name': 'Alternate',
                                                 'department': 'D', 'base': 700000,
                                                 'allowance': 0, 'balance': 30})
        for uid, eid in [(7, self.e), (8, self.mgr), (9, self.alt)]:
            c.execute("INSERT INTO users(id,org,username,password,role,employee) "
                      "VALUES(?,1,?,'unused','employee',?)", (uid, 'emp' + str(uid), eid))
        self.emp, self.mgr_u, self.alt_u = \
            c.execute('SELECT * FROM users WHERE id IN (7,8,9) ORDER BY id').fetchall()
        b = structure.branch(c, self.a, {'code': 'B', 'name': 'B', 'city': 'R'})
        d = structure.department(c, self.a, {'branch': b, 'name': 'D'})
        self.p1 = structure.position(c, self.a, {'department': d, 'title': 'Staff'})
        self.p2 = structure.position(c, self.a, {'department': d, 'title': 'Lead'})
        structure.assign(c, self.a, {'employee': self.e, 'position': self.p1,
                                     'manager': self.mgr})
        c.commit()

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()

    # W1 -----------------------------------------------------------------
    def test_w1_attendance_report_with_late_punch(self):
        shift = scheduling.create_shift(self.c, self.h,
                                        {'name': 'Day', 'start': '09:00',
                                         'end': '17:00', 'grace': 10})
        scheduling.assign(self.c, self.h, {'employee': self.e, 'shift': shift,
                                           'day': '2026-11-03'})
        self.c.execute("INSERT INTO attendance(org,employee,day,arrival,departure,source) "
                       "VALUES (1,?,'2026-11-03','09:25','16:30','manual')", (self.e,))
        r = reports.build(self.c, self.h, {'kind': 'attendance',
                                           'start': '2026-11-01', 'end': '2026-11-30'})
        self.assertEqual(len(r['rows']), 1)
        row = r['rows'][0]
        self.assertEqual(row[1], '2026-11-03')
        self.assertEqual(row[5], 25)   # late minutes
        self.assertEqual(row[6], 30)   # early minutes
        self.assertEqual(row[7], 'استثناء')

    # W2 -----------------------------------------------------------------
    def test_w2_final_approval_gates_publish_prepare_and_journal(self):
        for eid in (self.e, self.mgr, self.alt):
            self.c.execute("INSERT INTO bank_accounts(org,employee,iban_cipher,last4,"
                           "status,creator,reviewer) VALUES (1,?,'x','0001','approved',?,?)",
                           (eid, self.f1['id'], self.f2['id']))
        accounts = {k: accounting.create(self.c, self.a,
                                         {'code': k, 'name': k, 'kind': kind})
                    for k, kind in [('expense', 'expense'), ('payable', 'liability'),
                                    ('clearing', 'clearing')]}
        run = core.draft(self.c, self.f1, {'period': '2026-11'})
        core.review(self.c, self.f2, {'id': run})
        for fn, payload in [(payslips.publish, {'run': run}),
                            (banking.prepare, {'run': run}),
                            (accounting.propose, {'run': run, 'note': 'قيد', **accounts})]:
            with self.assertRaises(core.Error) as ctx:
                fn(self.c, self.a, payload)
            self.assertIn('الاعتماد النهائي', str(ctx.exception))
        payroll_final.approve_final(self.c, self.f3, {'id': run})
        payslips.publish(self.c, self.a, {'run': run})
        banking.prepare(self.c, self.a, {'run': run})
        journal = accounting.propose(self.c, self.a, {'run': run, 'note': 'قيد', **accounts})
        self.assertTrue(journal)

    # W3 -----------------------------------------------------------------
    def test_w3_absence_deduction_excludes_one_off_additions(self):
        payroll_final.save_policy(self.c, self.f1, {
            'enabled': True, 'divisor_days': 30, 'deduct_percent': 100,
            'weekend_days': [4, 5]})
        workdays = [dt.date(2026, 11, d) for d in range(1, 31)
                    if dt.date(2026, 11, d).weekday() not in (4, 5)]
        for day in workdays[2:]:  # absent exactly two workdays
            self.c.execute("INSERT INTO attendance(org,employee,day,arrival,departure) "
                           "VALUES (1,?,?,'09:00','17:00')", (self.e, day.isoformat()))
        adj = payroll_extra.create(self.c, self.f1, {
            'employee': self.e, 'period': '2026-11', 'kind': 'bonus',
            'amount': 20000, 'reference': 'BONUS-1', 'note': 'مكافأة لمرة واحدة'})
        payroll_extra.decide(self.c, self.f2, {'id': adj, 'status': 'approved'})
        run = core.draft(self.c, self.f1, {'period': '2026-11'})
        line = self.c.execute('SELECT * FROM payroll_lines WHERE run=? AND employee=?',
                              (run, self.e)).fetchone()
        absence = self.c.execute('SELECT * FROM payroll_absence_lines '
                                 'WHERE run=? AND employee=?', (run, self.e)).fetchone()
        self.assertEqual(absence['absence_days'], 2)
        # (600000 + 100000) / 30 * 2 = 46666.67 -> 46667, bonus excluded.
        self.assertEqual(absence['amount'], 46667)
        self.assertEqual(line['allowance'], 120000)
        self.assertEqual(line['deduction'], 46667)
        self.assertEqual(line['net'], 600000 + 120000 - 46667)

    # W4 -----------------------------------------------------------------
    def test_w4_delegate_default_route_after_manager_archived(self):
        approvals.configure(self.c, self.a, {'kind': 'leave', 'enabled': True})
        target = core.leave(self.c, self.emp, {'start': '2027-03-01', 'end': '2027-03-03'})
        case = self.c.execute('SELECT id FROM approval_cases').fetchone()['id']
        self.c.execute('UPDATE employees SET active=0 WHERE id=?', (self.mgr,))
        with self.assertRaises(core.Error):
            approvals.decide(self.c, self.h, {'id': case, 'status': 'approved'})
        snap = [x for x in approvals.snapshot(self.c, self.a)['approval_cases']
                if x['id'] == case][0]
        self.assertIn(self.alt_u['id'], snap.get('delegate_candidates', []))
        # Self-approval must stay impossible through delegation.
        with self.assertRaises(core.Error):
            approvals.delegate(self.c, self.a, {'id': case, 'stage': 1,
                                                'user': self.emp['id'],
                                                'reason': 'أرشفة المدير'})
        approvals.delegate(self.c, self.a, {'id': case, 'stage': 1,
                                            'user': self.alt_u['id'],
                                            'reason': 'أرشفة المدير المباشر'})
        notices = self.c.execute('SELECT COUNT(*) FROM approval_notices WHERE recipient=?',
                                 (self.alt_u['id'],)).fetchone()[0]
        self.assertGreaterEqual(notices, 1)
        audit = self.c.execute("SELECT COUNT(*) FROM audit WHERE event='approval.delegated'"
                               ).fetchone()[0]
        self.assertEqual(audit, 1)
        approvals.decide(self.c, self.alt_u, {'id': case, 'status': 'approved'})
        approvals.decide(self.c, self.h, {'id': case, 'status': 'approved'})
        self.assertEqual(self.c.execute('SELECT status FROM requests WHERE id=?',
                                        (target,)).fetchone()[0], 'approved')
        self.assertEqual(self.c.execute('SELECT days FROM balances WHERE employee=?',
                                        (self.e,)).fetchone()[0], 27)

    # W5 -----------------------------------------------------------------
    def test_w5_direct_leave_and_loan_rejection_requires_reason(self):
        leave = core.leave(self.c, self.emp, {'start': '2027-04-01', 'end': '2027-04-02'})
        with self.assertRaises(core.Error) as ctx:
            core.decide(self.c, self.h, {'id': leave, 'status': 'rejected'})
        self.assertIn('سبب الرفض', str(ctx.exception))
        core.decide(self.c, self.h, {'id': leave, 'status': 'rejected',
                                     'note': 'تعارض تشغيلي'})
        portal_reqs = portal.snapshot(self.c, self.emp)['employee_portal']['requests']
        mine = [r for r in portal_reqs if r['kind'] == 'leave'][0]
        self.assertEqual(mine['status'], 'rejected')
        self.assertEqual(mine.get('decision_note'), 'تعارض تشغيلي')

        loan = loans.request(self.c, self.emp, {'principal': 30000, 'months': 3,
                                                'first_period': '2027-05',
                                                'reason': 'حاجة'})
        with self.assertRaises(core.Error) as ctx:
            loans.decide(self.c, self.f1, {'id': loan, 'status': 'rejected'})
        self.assertIn('سبب الرفض', str(ctx.exception))
        loans.decide(self.c, self.f1, {'id': loan, 'status': 'rejected',
                                       'note': 'تجاوز الحد المسموح'})
        mine = loans.snapshot(self.c, self.emp)['loans'][0]
        self.assertEqual(mine['status'], 'rejected')
        self.assertEqual(mine.get('decision_note'), 'تجاوز الحد المسموح')

    def test_w5_salary_certificate_rejection_requires_reason(self):
        cert = payslips.request(self.c, self.emp, {'purpose': 'بنك'})
        with self.assertRaises(core.Error) as ctx:
            payslips.decide(self.c, self.f1, {'id': cert, 'status': 'rejected'})
        self.assertIn('سبب الرفض', str(ctx.exception))
        payslips.decide(self.c, self.f1, {'id': cert, 'status': 'rejected',
                                          'note': 'الغرض غير موضح'})
        mine = payslips.snapshot(self.c, self.emp)['salary_certificates'][0]
        self.assertEqual(mine['status'], 'rejected')
        self.assertEqual(mine.get('decision_note'), 'الغرض غير موضح')

    def test_w5_personnel_attendance_and_flex_rejection_requires_reason(self):
        effective = (dt.date.today() + dt.timedelta(days=30)).isoformat()
        change = pc.submit(self.c, self.a, {'kind': 'transfer', 'employee': self.e,
                                            'effective': effective, 'reason': 'نقل',
                                            'position': self.p2})
        with self.assertRaises(core.Error) as ctx:
            pc.decide(self.c, self.h, {'id': change, 'stage': 1, 'decision': 'rejected'})
        self.assertIn('سبب الرفض', str(ctx.exception))
        pc.decide(self.c, self.h, {'id': change, 'stage': 1, 'decision': 'rejected',
                                   'note': 'لا يوجد شاغر'})
        history = pc.snapshot(self.c, self.h)['personnel_changes'][0]['history']
        self.assertEqual(history[0]['note'], 'لا يوجد شاغر')

        day = (dt.date.today() - dt.timedelta(days=7)).isoformat()
        corr = ar.submit(self.c, self.emp, {'kind': 'correction', 'day': day,
                                            'start': '09:00', 'end': '17:00',
                                            'reason': 'نسيان بصمة'})
        with self.assertRaises(core.Error) as ctx:
            ar.decide(self.c, self.h, {'id': corr, 'stage': 1, 'decision': 'rejected'})
        self.assertIn('سبب الرفض', str(ctx.exception))
        ar.decide(self.c, self.h, {'id': corr, 'stage': 1, 'decision': 'rejected',
                                   'note': 'لا يوجد إثبات حضور'})
        history = ar.snapshot(self.c, self.emp)['attendance_requests'][0]['history']
        self.assertEqual(history[0]['note'], 'لا يوجد إثبات حضور')

        form = flexible.save(self.c, self.a, {
            'name': 'طلب عهدة', 'fields': [{'key': 'item', 'label': 'العهدة',
                                            'type': 'text', 'required': True}],
            'steps': [{'type': 'role', 'value': 'hr'}]})
        req = flexible.submit(self.c, self.emp, {'form_id': form, 'version': 1,
                                                 'answers': {'item': 'جهاز'}})
        with self.assertRaises(core.Error) as ctx:
            flexible.decide(self.c, self.h, {'id': req, 'stage': 1,
                                             'decision': 'rejected'})
        self.assertIn('سبب الرفض', str(ctx.exception))
        flexible.decide(self.c, self.h, {'id': req, 'stage': 1, 'decision': 'rejected',
                                         'note': 'غير متوفر حاليًا'})
        history = flexible.snapshot(self.c, self.emp)['flex_requests'][0]['history']
        self.assertEqual(history[0]['note'], 'غير متوفر حاليًا')

    # W6 -----------------------------------------------------------------
    def test_w6_certificate_and_adjustment_in_inbox_and_portal(self):
        cert = payslips.request(self.c, self.emp, {'purpose': 'بنك'})
        fin_inbox = inbox.snapshot(self.c, self.f1)['review_inbox']
        self.assertIn(cert, [x['id'] for x in fin_inbox
                             if x['kind'] == 'salary_certificate'])
        for u in (self.h, self.emp, self.other):
            kinds = [x['kind'] for x in inbox.snapshot(self.c, u)['review_inbox']]
            self.assertNotIn('salary_certificate', kinds)
        portal_reqs = portal.snapshot(self.c, self.emp)['employee_portal']['requests']
        mine = [r for r in portal_reqs if r['kind'] == 'salary_certificate']
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]['status'], 'pending')

        adj = payroll_extra.create(self.c, self.f1, {
            'employee': self.e, 'period': '2027-06', 'kind': 'bonus', 'amount': 5000,
            'reference': 'ADJ-1', 'note': 'مكافأة'})
        self.assertIn(adj, [x['id'] for x in inbox.snapshot(self.c, self.f2)['review_inbox']
                            if x['kind'] == 'payroll_adjustment'])
        # Creator and HR must not see it as actionable.
        for u in (self.f1, self.h):
            self.assertNotIn(adj, [x['id'] for x in
                                   inbox.snapshot(self.c, u)['review_inbox']
                                   if x['kind'] == 'payroll_adjustment'])

    # W7 -----------------------------------------------------------------
    def test_w7_task_notifications_and_unknown_fields(self):
        due = (dt.date.today() + dt.timedelta(days=2)).isoformat()
        with self.assertRaises(core.Error):
            tasks.create(self.c, self.a, {'assignee': self.e, 'title': 'مهمة',
                                          'due': due, 'progress': 50})
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM work_tasks').fetchone()[0], 0)
        task = tasks.create(self.c, self.a, {'assignee': self.e, 'title': 'تقرير شهري',
                                             'due': due, 'priority': 'high'})

        def notices():
            return self.c.execute(
                "SELECT message FROM automation_notices WHERE kind='task' "
                "AND recipient=? AND target=? ORDER BY id",
                (self.emp['id'], task)).fetchall()
        self.assertEqual(len(notices()), 1)
        tasks.transition(self.c, self.emp, {'id': task, 'status': 'submitted',
                                            'note': 'تم التنفيذ'})
        tasks.transition(self.c, self.a, {'id': task, 'status': 'progress',
                                          'note': 'أكمل المرفقات'})
        self.assertEqual(len(notices()), 2)
        tasks.transition(self.c, self.emp, {'id': task, 'status': 'submitted',
                                            'note': 'تم الاستكمال'})
        tasks.transition(self.c, self.a, {'id': task, 'status': 'closed',
                                          'note': 'معتمدة'})
        msgs = [r[0] for r in notices()]
        self.assertEqual(len(msgs), 3)
        self.assertTrue(all('تقرير شهري' in m for m in msgs))


if __name__ == '__main__':
    unittest.main()

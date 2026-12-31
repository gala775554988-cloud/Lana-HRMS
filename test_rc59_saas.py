import datetime as dt
import hashlib
import hmac
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import core
import postgres_rls
import saas

TODAY = dt.date(2026, 12, 15)
ENV = {'MADAR_SAAS_ENABLED': '1', 'MADAR_PLATFORM_ORG_IDS': '1',
       'MADAR_SAAS_WEBHOOK_SECRET': 'x' * 40}


class SaasTest(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, ENV)
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'db'
        core.bootstrap(self.db, 'operator', 'operator-password-1')
        self.c = core.connect(self.db)
        self.c.execute('BEGIN IMMEDIATE')
        self.operator = dict(self.c.execute("SELECT * FROM users WHERE username='operator'").fetchone())
        # second tenant
        org2 = self.c.execute("INSERT INTO organizations(name) VALUES ('عميل')").lastrowid
        uid2 = self.c.execute(
            "INSERT INTO users(org,username,password,role) VALUES (?,?,?,'admin')",
            (org2, 'client-admin', core.password_hash('client-password-1'))).lastrowid
        self.client = {'org': org2, 'id': uid2, 'role': 'admin'}
        self.org2 = org2

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()
        self.env.stop()

    def plan(self, code='basic', price=30000, employees=2, features=('core', 'reports'),
             trial=0, active=True):
        return saas.plan_save(self.c, self.operator, {
            'code': code, 'name': code, 'cycle': 'monthly', 'price_halalas': price,
            'employee_limit': employees, 'branch_limit': 1, 'user_limit': 5,
            'features': list(features), 'trial_days': trial, 'grace_days': 7,
            'active': active})

    def test_template_plans_inactive_zero_price(self):
        rows = self.c.execute('SELECT * FROM saas_plans').fetchall()
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(r['active'] == 0 and r['price_halalas'] == 0 for r in rows))

    def test_only_operator_manages_plans(self):
        with self.assertRaises(core.Error):
            saas.plan_save(self.c, self.client, {'code': 'x', 'name': 'x', 'cycle': 'monthly',
                                                 'price_halalas': 1, 'features': ['core']})

    def test_subscribe_invoice_and_employee_limit(self):
        plan = self.plan()
        sub = saas.subscribe(self.c, self.client, {'plan': plan}, today=TODAY)
        invoice = self.c.execute('SELECT * FROM saas_invoices WHERE org=?', (self.org2,)).fetchone()
        self.assertEqual(invoice['total_halalas'], 30000)
        self.assertEqual(invoice['status'], 'open')
        for i in range(2):
            core.add_employee(self.c, self.client, {'number': str(i), 'name': 'موظف',
                                                    'department': 'قسم', 'base': 1000})
        with self.assertRaises(core.Error):
            core.add_employee(self.c, self.client, {'number': '3', 'name': 'زائد',
                                                    'department': 'قسم', 'base': 1000})
        self.assertIsNotNone(sub)

    def test_no_subscription_or_disabled_mode_unrestricted(self):
        # Org without subscription: unrestricted even in SaaS mode.
        core.add_employee(self.c, self.client, {'number': '1', 'name': 'أ',
                                                'department': 'قسم', 'base': 1})
        plan = self.plan(employees=1)
        saas.subscribe(self.c, self.client, {'plan': plan}, today=TODAY)
        with patch.dict(os.environ, {'MADAR_SAAS_ENABLED': '0'}):
            core.add_employee(self.c, self.client, {'number': '2', 'name': 'ب',
                                                    'department': 'قسم', 'base': 1})

    def test_trial_then_lifecycle_past_due_then_suspended(self):
        plan = self.plan(trial=14)
        saas.subscribe(self.c, self.client, {'plan': plan}, today=TODAY)
        sub = saas.current_subscription(self.c, self.org2)
        self.assertEqual(sub['status'], 'trial')
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM saas_invoices').fetchone()[0], 0)
        saas.lifecycle_org(self.c, self.org2, today=TODAY + dt.timedelta(days=15))
        sub = saas.current_subscription(self.c, self.org2)
        self.assertEqual(sub['status'], 'past_due')
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM saas_invoices').fetchone()[0], 1)
        saas.lifecycle_org(self.c, self.org2, today=TODAY + dt.timedelta(days=30))
        self.assertEqual(saas.current_subscription(self.c, self.org2)['status'], 'suspended')
        with self.assertRaises(core.Error):
            saas.guard_route(self.c, self.client, '/api/employees')
        saas.guard_route(self.c, self.client, '/api/saas/renew')  # payment path stays open

    def test_proration_upgrade(self):
        basic = self.plan()
        pro = self.plan(code='pro', price=60000, employees=10)
        saas.subscribe(self.c, self.client, {'plan': basic}, today=TODAY)
        # Half the 30-day period remains: credit 15000, charge 30000, net 15000.
        invoice_id = saas.change_plan(self.c, self.client, {'plan': pro},
                                      today=TODAY + dt.timedelta(days=15))
        invoice = self.c.execute('SELECT * FROM saas_invoices WHERE id=?', (invoice_id,)).fetchone()
        self.assertEqual(invoice['subtotal_halalas'], 15000)
        self.assertEqual(invoice['total_halalas'], 15000)
        lines = self.c.execute('SELECT amount_halalas FROM saas_invoice_lines WHERE invoice=? ORDER BY id',
                               (invoice_id,)).fetchall()
        self.assertEqual([r[0] for r in lines], [30000, -15000])

    def test_downgrade_below_usage_rejected(self):
        pro = self.plan(code='pro', price=60000, employees=10)
        basic = self.plan()
        saas.subscribe(self.c, self.client, {'plan': pro}, today=TODAY)
        for i in range(3):
            core.add_employee(self.c, self.client, {'number': str(i), 'name': 'م',
                                                    'department': 'قسم', 'base': 1})
        with self.assertRaises(core.Error):
            saas.change_plan(self.c, self.client, {'plan': basic}, today=TODAY)

    def test_manual_payment_and_operator_confirm(self):
        plan = self.plan()
        saas.subscribe(self.c, self.client, {'plan': plan}, today=TODAY)
        invoice = self.c.execute('SELECT * FROM saas_invoices WHERE org=?', (self.org2,)).fetchone()
        payment = saas.pay_manual(self.c, self.client,
                                  {'invoice': invoice['id'], 'reference': 'TRX-1'})
        self.assertEqual(saas.pay_manual(self.c, self.client,
                                         {'invoice': invoice['id'], 'reference': 'TRX-1'}), payment)
        with self.assertRaises(core.Error):
            saas.payment_confirm(self.c, self.client, {'payment': payment})
        saas.payment_confirm(self.c, self.operator, {'payment': payment}, today=TODAY)
        self.assertEqual(self.c.execute('SELECT status FROM saas_invoices WHERE id=?',
                                        (invoice['id'],)).fetchone()[0], 'paid')

    def test_webhook_signature_idempotency_and_amount(self):
        plan = self.plan()
        saas.subscribe(self.c, self.client, {'plan': plan}, today=TODAY)
        invoice = self.c.execute('SELECT * FROM saas_invoices WHERE org=?', (self.org2,)).fetchone()
        body = json.dumps({'invoice_id': invoice['id'], 'amount_halalas': 30000,
                           'currency': 'SAR', 'status': 'succeeded',
                           'provider_ref': 'pay_1'}).encode()
        stamp = str(int(time.time()))
        signature = hmac.new(ENV['MADAR_SAAS_WEBHOOK_SECRET'].encode(),
                             b'psp.' + stamp.encode() + b'.evt-1.' + body, hashlib.sha256).hexdigest()
        result = saas.accept_webhook(self.c, 'psp', 'evt-1', stamp, signature, body, today=TODAY)
        self.assertFalse(result['duplicate'])
        again = saas.accept_webhook(self.c, 'psp', 'evt-1', stamp, signature, body, today=TODAY)
        self.assertTrue(again['duplicate'])
        self.assertEqual(self.c.execute('SELECT status FROM saas_invoices WHERE id=?',
                                        (invoice['id'],)).fetchone()[0], 'paid')
        bad = json.dumps({'invoice_id': invoice['id'], 'amount_halalas': 1,
                          'currency': 'SAR', 'status': 'succeeded'}).encode()
        bad_sig = hmac.new(ENV['MADAR_SAAS_WEBHOOK_SECRET'].encode(),
                           b'psp.' + stamp.encode() + b'.evt-2.' + bad, hashlib.sha256).hexdigest()
        with self.assertRaises(core.Error):
            saas.accept_webhook(self.c, 'psp', 'evt-2', stamp, bad_sig, bad, today=TODAY)
        with self.assertRaises(core.Error):
            saas.accept_webhook(self.c, 'psp', 'evt-3', stamp, 'deadbeef', body, today=TODAY)

    def test_feature_gate_and_tenant_isolation(self):
        plan = self.plan(features=('core',))
        saas.subscribe(self.c, self.client, {'plan': plan}, today=TODAY)
        with self.assertRaises(core.Error):
            saas.guard_route(self.c, self.client, '/api/recruitment/vacancy')
        saas.guard_route(self.c, self.client, '/api/employees')
        snap = saas.snapshot(self.c, self.client)
        self.assertEqual(snap['saas_subscription']['org'], self.org2)
        self.assertNotIn('saas_customers', snap)
        operator_snap = saas.snapshot(self.c, self.operator)
        self.assertIn('saas_customers', operator_snap)

    def test_cancel_at_period_end_and_suspend_reactivate(self):
        plan = self.plan()
        saas.subscribe(self.c, self.client, {'plan': plan}, today=TODAY)
        saas.cancel(self.c, self.client, {'immediate': False}, today=TODAY)
        saas.lifecycle_org(self.c, self.org2, today=TODAY + dt.timedelta(days=31))
        self.assertIsNone(saas.current_subscription(self.c, self.org2))

    def test_self_signup_closed_by_default_then_open(self):
        with self.assertRaises(core.Error):
            saas.self_signup(self.c, {'organization': 'شركة', 'username': 'new-admin',
                                      'password': 'new-password-123'})
        plan = self.plan(trial=14)
        with patch.dict(os.environ, {'MADAR_SAAS_SELF_SIGNUP': '1'}):
            org = saas.self_signup(self.c, {'organization': 'شركة', 'username': 'new-admin',
                                            'password': 'new-password-123',
                                            'plan_code': 'basic'}, today=TODAY)
        self.assertEqual(saas.current_subscription(self.c, org)['status'], 'trial')

    def test_rls_classification_new_tables(self):
        cols = {}
        for (table,) in self.c.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'saas_%'"):
            cols[table] = [r[1] for r in self.c.execute(f'PRAGMA table_info({table})')]
        policies = postgres_rls.classify(cols)
        self.assertEqual(len(policies), 6)
        for table in ('saas_subscriptions', 'saas_invoices', 'saas_invoice_lines',
                      'saas_payments', 'saas_events'):
            self.assertIn('org =', policies[table])
        using, check = policies['saas_plans']
        self.assertIn('madar.org_id', using)
        self.assertEqual(check, postgres_rls._SYSTEM)


if __name__ == '__main__':
    unittest.main()

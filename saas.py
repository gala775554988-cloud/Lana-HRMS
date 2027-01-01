"""Commercial SaaS layer (RC59): plans, subscriptions, invoices, payments.

Design constraints honoured here:
- Optional mode. Enforcement only applies when MADAR_SAAS_ENABLED=1 AND the
  organization actually has a subscription, so on-premise / single-tenant
  installs and organizations without a subscription keep working unchanged.
- No invented sale prices: seeded template plans are inactive with price 0
  (placeholder) until the owner prices and activates them.
- Money is integer halalas, calculated on the server only. Tax rate is a
  configuration placeholder (MADAR_SAAS_TAX_BPS, default 0) pending the
  owner's VAT / ZATCA e-invoicing decision.
- No card data and no live payment provider: a provider abstraction with a
  signed, idempotent webhook plus a manual bank-transfer flow. Wiring a real
  Saudi provider is an owner decision documented in RC59_SAAS.md.
- Self-service company signup is closed by default
  (MADAR_SAAS_SELF_SIGNUP=1 opens it).
- Platform operator = admin whose organization id is listed in
  MADAR_PLATFORM_ORG_IDS. Operator cross-tenant reads/writes run under the
  system RLS context and are restored to the caller's context afterwards.
"""
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import time
from contextlib import contextmanager

import core
import validation

FEATURES = ('core', 'recruitment', 'performance', 'training', 'integrations',
            'reports', 'payroll', 'documents')
STATUSES = ('trial', 'active', 'past_due', 'suspended', 'cancelled', 'expired')
CYCLES = {'monthly': 30, 'yearly': 365}
# Route prefix -> plan feature gate (only enforced in SaaS mode with a plan).
ROUTE_FEATURES = (
    ('/api/recruitment/', 'recruitment'),
    ('/api/performance/', 'performance'),
    ('/api/training/', 'training'),
    ('/api/integration-hub/', 'integrations'),
    ('/api/integrations/', 'integrations'),
    ('/api/reports/', 'reports'),
)

SCHEMA = '''
CREATE TABLE IF NOT EXISTS saas_plans(
 id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
 cycle TEXT NOT NULL CHECK(cycle IN ('monthly','yearly')),
 price_halalas INTEGER NOT NULL DEFAULT 0 CHECK(price_halalas>=0),
 currency TEXT NOT NULL DEFAULT 'SAR' CHECK(currency='SAR'),
 employee_limit INTEGER NOT NULL DEFAULT 0 CHECK(employee_limit>=0),
 branch_limit INTEGER NOT NULL DEFAULT 0 CHECK(branch_limit>=0),
 user_limit INTEGER NOT NULL DEFAULT 0 CHECK(user_limit>=0),
 features TEXT NOT NULL DEFAULT '["core"]',
 trial_days INTEGER NOT NULL DEFAULT 0 CHECK(trial_days BETWEEN 0 AND 365),
 grace_days INTEGER NOT NULL DEFAULT 7 CHECK(grace_days BETWEEN 0 AND 90),
 active INTEGER NOT NULL DEFAULT 0 CHECK(active IN (0,1)),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS saas_subscriptions(
 id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES organizations(id),
 plan INTEGER NOT NULL REFERENCES saas_plans(id),
 status TEXT NOT NULL CHECK(status IN ('trial','active','past_due','suspended','cancelled','expired')),
 starts_on TEXT NOT NULL, ends_on TEXT NOT NULL, trial_ends_on TEXT,
 grace_until TEXT, cancel_at_period_end INTEGER NOT NULL DEFAULT 0 CHECK(cancel_at_period_end IN (0,1)),
 auto_renew INTEGER NOT NULL DEFAULT 1 CHECK(auto_renew IN (0,1)),
 created_by INTEGER REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(org,id));
CREATE TABLE IF NOT EXISTS saas_invoices(
 id INTEGER PRIMARY KEY, org INTEGER NOT NULL, subscription INTEGER NOT NULL,
 number TEXT NOT NULL UNIQUE,
 status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('draft','open','paid','void','uncollectible')),
 currency TEXT NOT NULL DEFAULT 'SAR',
 subtotal_halalas INTEGER NOT NULL, tax_halalas INTEGER NOT NULL DEFAULT 0,
 total_halalas INTEGER NOT NULL CHECK(total_halalas>=0),
 period_start TEXT, period_end TEXT, issued_on TEXT NOT NULL, due_on TEXT NOT NULL,
 paid_on TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(org,id), FOREIGN KEY(org,subscription) REFERENCES saas_subscriptions(org,id));
CREATE TABLE IF NOT EXISTS saas_invoice_lines(
 id INTEGER PRIMARY KEY, org INTEGER NOT NULL, invoice INTEGER NOT NULL,
 description TEXT NOT NULL, quantity INTEGER NOT NULL DEFAULT 1 CHECK(quantity>0),
 unit_halalas INTEGER NOT NULL, amount_halalas INTEGER NOT NULL,
 FOREIGN KEY(org,invoice) REFERENCES saas_invoices(org,id));
CREATE TABLE IF NOT EXISTS saas_payments(
 id INTEGER PRIMARY KEY, org INTEGER NOT NULL, invoice INTEGER NOT NULL,
 provider TEXT NOT NULL, provider_ref TEXT NOT NULL DEFAULT '',
 idempotency_key TEXT NOT NULL, amount_halalas INTEGER NOT NULL CHECK(amount_halalas>=0),
 currency TEXT NOT NULL DEFAULT 'SAR',
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','succeeded','failed','refunded')),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(provider,idempotency_key),
 UNIQUE(org,id), FOREIGN KEY(org,invoice) REFERENCES saas_invoices(org,id));
CREATE TABLE IF NOT EXISTS saas_events(
 id INTEGER PRIMARY KEY, org INTEGER NOT NULL REFERENCES organizations(id),
 subscription INTEGER, kind TEXT NOT NULL, details TEXT NOT NULL DEFAULT '{}',
 actor INTEGER, at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS saas_subscriptions_org_status ON saas_subscriptions(org,status,id);
CREATE INDEX IF NOT EXISTS saas_invoices_org_status ON saas_invoices(org,status,id);
CREATE INDEX IF NOT EXISTS saas_payments_org_invoice ON saas_payments(org,invoice,id);
INSERT OR IGNORE INTO saas_plans(code,name,cycle,price_halalas,employee_limit,branch_limit,user_limit,features,trial_days,grace_days,active)
 VALUES('starter-monthly','الأساسية (قالب — السعر يحدده المالك)','monthly',0,25,1,5,'["core","reports","documents"]',14,7,0);
INSERT OR IGNORE INTO saas_plans(code,name,cycle,price_halalas,employee_limit,branch_limit,user_limit,features,trial_days,grace_days,active)
 VALUES('growth-monthly','النمو (قالب — السعر يحدده المالك)','monthly',0,100,5,20,'["core","reports","documents","recruitment","performance","training"]',14,7,0);
INSERT OR IGNORE INTO saas_plans(code,name,cycle,price_halalas,employee_limit,branch_limit,user_limit,features,trial_days,grace_days,active)
 VALUES('enterprise-yearly','المؤسسات (قالب — السعر يحدده المالك)','yearly',0,0,0,0,'["core","reports","documents","recruitment","performance","training","integrations","payroll"]',30,14,0);
'''


# Inactive zero-price templates; the owner prices and activates them.
TEMPLATE_PLANS = (
    ('starter-monthly', 'الأساسية (قالب — السعر يحدده المالك)', 'monthly', 25, 1, 5,
     '["core","reports","documents"]', 14, 7),
    ('growth-monthly', 'النمو (قالب — السعر يحدده المالك)', 'monthly', 100, 5, 20,
     '["core","reports","documents","recruitment","performance","training"]', 14, 7),
    ('enterprise-yearly', 'المؤسسات (قالب — السعر يحدده المالك)', 'yearly', 0, 0, 0,
     '["core","reports","documents","recruitment","performance","training","integrations","payroll"]', 30, 14),
)


def enabled():
    return os.environ.get('MADAR_SAAS_ENABLED') == '1'


def self_signup_enabled():
    return enabled() and os.environ.get('MADAR_SAAS_SELF_SIGNUP') == '1'


def _platform_orgs():
    result = set()
    for part in os.environ.get('MADAR_PLATFORM_ORG_IDS', '').split(','):
        part = part.strip()
        if part.isdigit():
            result.add(int(part))
    return result


def is_operator(u):
    return u is not None and u['role'] == 'admin' and u['org'] in _platform_orgs()


def _require_operator(u):
    if not is_operator(u):
        raise core.Error('هذه العملية لمشغّل المنصة فقط')


@contextmanager
def _system(c, u):
    """Operator cross-tenant work under system RLS context, then restore."""
    core.set_context(c, system=True)
    try:
        yield
    finally:
        if u is not None:
            core.set_context(c, org=u['org'], user=u['id'])


def _today(today=None):
    return today or dt.date.today()


def _tax_bps():
    try:
        value = int(os.environ.get('MADAR_SAAS_TAX_BPS', '0'))
    except ValueError:
        raise core.Error('إعداد ضريبة الاشتراكات: إعداد خادم غير صحيح — راجع مسؤول النظام')
    if not 0 <= value <= 10000:
        raise core.Error('إعداد ضريبة الاشتراكات: إعداد خادم غير صحيح — راجع مسؤول النظام')
    return value


def _event(c, org, subscription, kind, details=None, actor=None):
    c.execute('INSERT INTO saas_events(org,subscription,kind,details,actor) VALUES (?,?,?,?,?)',
              (org, subscription, kind, json.dumps(details or {}, ensure_ascii=False), actor))


def _plan_row(c, plan_id):
    row = c.execute('SELECT * FROM saas_plans WHERE id=?', (plan_id,)).fetchone()
    if not row:
        raise core.Error('الباقة غير موجودة')
    return row


def _plan_dict(row):
    result = dict(row)
    try:
        result['features'] = json.loads(result['features'])
    except (ValueError, TypeError):
        result['features'] = []
    return result


def current_subscription(c, org):
    """Latest non-terminal subscription for an organization, or None."""
    return c.execute(
        "SELECT s.*,p.code AS plan_code,p.name AS plan_name,p.cycle,p.price_halalas,"
        "p.employee_limit,p.branch_limit,p.user_limit,p.features,p.grace_days "
        "FROM saas_subscriptions s JOIN saas_plans p ON p.id=s.plan "
        "WHERE s.org=? AND s.status NOT IN ('cancelled','expired') ORDER BY s.id DESC LIMIT 1",
        (org,)).fetchone()


def usage(c, org):
    employees = c.execute('SELECT COUNT(*) FROM employees WHERE org=? AND active=1', (org,)).fetchone()[0]
    users = c.execute('SELECT COUNT(*) FROM users WHERE org=?', (org,)).fetchone()[0]
    branches = c.execute('SELECT COUNT(*) FROM branches WHERE org=?', (org,)).fetchone()[0]
    return {'employees': employees, 'users': users, 'branches': branches}


def _issue_invoice(c, org, subscription_id, lines, period_start, period_end, today, due_days=7):
    """lines: [(description, quantity, unit_halalas)]; totals computed here."""
    subtotal = sum(qty * unit for _, qty, unit in lines)
    taxable = max(subtotal, 0)
    tax = taxable * _tax_bps() // 10000
    total = taxable + tax
    invoice_id = c.execute(
        'INSERT INTO saas_invoices(org,subscription,number,status,subtotal_halalas,tax_halalas,'
        'total_halalas,period_start,period_end,issued_on,due_on,paid_on) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
        (org, subscription_id, 'PENDING-' + str(subscription_id) + '-' + str(int(time.time() * 1000)),
         'paid' if total == 0 else 'open', subtotal, tax, total,
         period_start.isoformat() if period_start else None,
         period_end.isoformat() if period_end else None,
         today.isoformat(), (today + dt.timedelta(days=due_days)).isoformat(),
         today.isoformat() if total == 0 else None)).lastrowid
    c.execute('UPDATE saas_invoices SET number=? WHERE id=?',
              (f'MDR-{org}-{invoice_id:06d}', invoice_id))
    for description, qty, unit in lines:
        c.execute('INSERT INTO saas_invoice_lines(org,invoice,description,quantity,unit_halalas,amount_halalas)'
                  ' VALUES (?,?,?,?,?,?)', (org, invoice_id, description, qty, unit, qty * unit))
    return invoice_id


# ---------------------------------------------------------------- plans
def plan_save(c, u, d):
    _require_operator(u)
    d = validation.payload(d)
    code = validation.text(d, 'code', limit=60)
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', code):
        raise core.Error('رمز الباقة: إنجليزي صغير وأرقام وشرطات ويبدأ بحرف أو رقم',field='code')
    name = validation.text(d, 'name', limit=150)
    cycle = validation.choice(d, 'cycle', tuple(CYCLES))
    price = (core.riyals_to_halalas(d['price_riyals'], 'price_halalas', 'سعر الباقة', maximum=1000000)
             if 'price_riyals' in d else
             validation.integer(d, 'price_halalas', maximum=100000000))
    limits = {k: validation.integer(d, k, maximum=1000000, required=False, default=0)
              for k in ('employee_limit', 'branch_limit', 'user_limit')}
    trial = validation.integer(d, 'trial_days', maximum=365, required=False, default=0)
    grace = validation.integer(d, 'grace_days', maximum=90, required=False, default=7)
    features = d.get('features', ['core'])
    if (not isinstance(features, list) or not features
            or any(f not in FEATURES for f in features)):
        raise core.Error('ميزات الباقة: اختر ميزة معروفة واحدة على الأقل',field='features')
    active = 1 if validation.boolean(d, 'active', required=False, default=False) else 0
    with _system(c, u):
        existing = c.execute('SELECT id FROM saas_plans WHERE code=?', (code,)).fetchone()
        if existing:
            plan_id = existing['id']
            c.execute('UPDATE saas_plans SET name=?,cycle=?,price_halalas=?,employee_limit=?,'
                      'branch_limit=?,user_limit=?,features=?,trial_days=?,grace_days=?,active=? WHERE id=?',
                      (name, cycle, price, limits['employee_limit'], limits['branch_limit'],
                       limits['user_limit'], json.dumps(features), trial, grace, active, plan_id))
        else:
            plan_id = c.execute(
                'INSERT INTO saas_plans(code,name,cycle,price_halalas,employee_limit,branch_limit,'
                'user_limit,features,trial_days,grace_days,active) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                (code, name, cycle, price, limits['employee_limit'], limits['branch_limit'],
                 limits['user_limit'], json.dumps(features), trial, grace, active)).lastrowid
    core.audit(c, u, 'saas.plan.saved', {'id': plan_id, 'code': code})
    return plan_id


def plan_toggle(c, u, d):
    _require_operator(u)
    plan_id = validation.identifier(validation.payload(d))
    active = 1 if validation.boolean(d, 'active') else 0
    with _system(c, u):
        if c.execute('UPDATE saas_plans SET active=? WHERE id=?', (active, plan_id)).rowcount != 1:
            raise core.Error('الباقة غير موجودة')
    core.audit(c, u, 'saas.plan.toggled', {'id': plan_id, 'active': active})
    return plan_id


# ---------------------------------------------------------- subscriptions
def _target_org(c, u, d):
    """Tenant admin acts on own org; operator may target another org."""
    org = validation.identifier(d, 'org', required=False, default=None)
    if org is None or org == u['org']:
        core.require(u, 'admin')
        return u['org']
    _require_operator(u)
    return org


def subscribe(c, u, d, today=None):
    today = _today(today)
    d = validation.payload(d)
    org = _target_org(c, u, d)
    plan_id = validation.identifier(d, 'plan')
    with _system(c, u):
        plan = _plan_row(c, plan_id)
        if not plan['active'] and not is_operator(u):
            raise core.Error('الباقة غير متاحة للاشتراك')
        if current_subscription(c, org):
            raise core.Error('يوجد اشتراك قائم لهذه المنشأة')
        if not c.execute('SELECT 1 FROM organizations WHERE id=?', (org,)).fetchone():
            raise core.Error('المنشأة غير موجودة')
        trial_days = plan['trial_days']
        status = 'trial' if trial_days else 'active'
        starts = today
        ends = today + dt.timedelta(days=CYCLES[plan['cycle']])
        trial_ends = today + dt.timedelta(days=trial_days) if trial_days else None
        sub_id = c.execute(
            'INSERT INTO saas_subscriptions(org,plan,status,starts_on,ends_on,trial_ends_on,created_by)'
            ' VALUES (?,?,?,?,?,?,?)',
            (org, plan_id, status, starts.isoformat(), ends.isoformat(),
             trial_ends.isoformat() if trial_ends else None, u['id'])).lastrowid
        invoice_id = None
        if status == 'active':
            invoice_id = _issue_invoice(c, org, sub_id,
                                        [(f"اشتراك {plan['name']}", 1, plan['price_halalas'])],
                                        starts, ends, today)
        _event(c, org, sub_id, 'subscription.created',
               {'plan': plan['code'], 'status': status, 'invoice': invoice_id}, u['id'])
    core.audit(c, {'org': org, 'id': u['id']}, 'saas.subscription.created', {'id': sub_id})
    return sub_id


def _own_subscription(c, u, d):
    org = _target_org(c, u, d)
    sub = current_subscription(c, org)
    if not sub:
        raise core.Error('لا يوجد اشتراك قائم')
    return org, sub


def change_plan(c, u, d, today=None):
    """Upgrade/downgrade with server-side proration in halalas."""
    today = _today(today)
    d = validation.payload(d)
    with _system(c, u):
        org, sub = _own_subscription(c, u, d)
        if sub['status'] in ('suspended', 'cancelled', 'expired'):
            raise core.Error('لا يمكن تغيير باقة اشتراك موقوف أو منتهٍ')
        new_plan = _plan_row(c, validation.identifier(d, 'plan'))
        if not new_plan['active'] and not is_operator(u):
            raise core.Error('الباقة غير متاحة للاشتراك')
        if new_plan['id'] == sub['plan']:
            raise core.Error('هذه هي الباقة الحالية')
        counts = usage(c, org)
        for key, limit_key in (('employees', 'employee_limit'), ('users', 'user_limit'),
                               ('branches', 'branch_limit')):
            if new_plan[limit_key] and counts[key] > new_plan[limit_key]:
                raise core.Error('الاستخدام الحالي يتجاوز حد الباقة الجديدة')
        starts = dt.date.fromisoformat(sub['starts_on'])
        ends = dt.date.fromisoformat(sub['ends_on'])
        period_days = max((ends - starts).days, 1)
        remaining = max(min((ends - today).days, period_days), 0)
        credit = sub['price_halalas'] * remaining // period_days
        charge = new_plan['price_halalas'] * remaining // period_days
        c.execute('UPDATE saas_subscriptions SET plan=? WHERE org=? AND id=?',
                  (new_plan['id'], org, sub['id']))
        invoice_id = _issue_invoice(
            c, org, sub['id'],
            [(f"ترقية/تخفيض إلى {new_plan['name']} (تناسب {remaining} يوم)", 1, charge),
             ('رصيد الفترة غير المستخدمة من الباقة السابقة', 1, -credit)],
            today, ends, today)
        _event(c, org, sub['id'], 'subscription.plan_changed',
               {'from': sub['plan_code'], 'to': new_plan['code'], 'credit': credit,
                'charge': charge, 'invoice': invoice_id}, u['id'])
    core.audit(c, {'org': org, 'id': u['id']}, 'saas.subscription.plan_changed', {'id': sub['id']})
    return invoice_id


def renew(c, u, d, today=None):
    today = _today(today)
    d = validation.payload(d)
    with _system(c, u):
        org, sub = _own_subscription(c, u, d)
        if sub['status'] in ('suspended', 'cancelled', 'expired'):
            raise core.Error('لا يمكن تجديد اشتراك موقوف أو منتهٍ')
        ends = dt.date.fromisoformat(sub['ends_on'])
        period_start = max(ends, today)
        period_end = period_start + dt.timedelta(days=CYCLES[sub['cycle']])
        existing = c.execute(
            "SELECT id FROM saas_invoices WHERE org=? AND subscription=? AND period_start=? AND status='open'",
            (org, sub['id'], period_start.isoformat())).fetchone()
        if existing:
            return existing['id']
        invoice_id = _issue_invoice(c, org, sub['id'],
                                    [(f"تجديد اشتراك {sub['plan_name']}", 1, sub['price_halalas'])],
                                    period_start, period_end, today)
        _event(c, org, sub['id'], 'subscription.renewal_invoiced', {'invoice': invoice_id}, u['id'])
    core.audit(c, {'org': org, 'id': u['id']}, 'saas.subscription.renewal_invoiced', {'id': sub['id']})
    return invoice_id


def cancel(c, u, d, today=None):
    today = _today(today)
    d = validation.payload(d)
    immediate = validation.boolean(d, 'immediate', required=False, default=False)
    with _system(c, u):
        org, sub = _own_subscription(c, u, d)
        if immediate:
            c.execute("UPDATE saas_subscriptions SET status='cancelled',cancel_at_period_end=0 WHERE org=? AND id=?",
                      (org, sub['id']))
        else:
            c.execute('UPDATE saas_subscriptions SET cancel_at_period_end=1,auto_renew=0 WHERE org=? AND id=?',
                      (org, sub['id']))
        _event(c, org, sub['id'], 'subscription.cancelled' if immediate else 'subscription.cancel_scheduled',
               {}, u['id'])
    core.audit(c, {'org': org, 'id': u['id']}, 'saas.subscription.cancel', {'id': sub['id'], 'immediate': immediate})
    return sub['id']


def suspend(c, u, d):
    _require_operator(u)
    d = validation.payload(d)
    with _system(c, u):
        org, sub = _own_subscription(c, u, d)
        if sub['status'] == 'suspended':
            raise core.Error('الاشتراك موقوف أصلًا')
        c.execute("UPDATE saas_subscriptions SET status='suspended' WHERE org=? AND id=?", (org, sub['id']))
        _event(c, org, sub['id'], 'subscription.suspended', {'reason': validation.text(d, 'reason', limit=300, required=False)}, u['id'])
    core.audit(c, {'org': org, 'id': u['id']}, 'saas.subscription.suspended', {'id': sub['id']})
    return sub['id']


def reactivate(c, u, d, today=None):
    _require_operator(u)
    today = _today(today)
    d = validation.payload(d)
    with _system(c, u):
        org, sub = _own_subscription(c, u, d)
        if sub['status'] not in ('suspended', 'past_due'):
            raise core.Error('الاشتراك ليس موقوفًا أو متأخرًا')
        ends = dt.date.fromisoformat(sub['ends_on'])
        if ends < today:
            ends = today + dt.timedelta(days=CYCLES[sub['cycle']])
        c.execute("UPDATE saas_subscriptions SET status='active',ends_on=?,grace_until=NULL WHERE org=? AND id=?",
                  (ends.isoformat(), org, sub['id']))
        _event(c, org, sub['id'], 'subscription.reactivated', {}, u['id'])
    core.audit(c, {'org': org, 'id': u['id']}, 'saas.subscription.reactivated', {'id': sub['id']})
    return sub['id']


# --------------------------------------------------------------- payments
def _apply_payment_success(c, invoice, today):
    c.execute("UPDATE saas_invoices SET status='paid',paid_on=? WHERE org=? AND id=?",
              (today.isoformat(), invoice['org'], invoice['id']))
    sub = c.execute('SELECT * FROM saas_subscriptions WHERE org=? AND id=?',
                    (invoice['org'], invoice['subscription'])).fetchone()
    if sub and sub['status'] in ('past_due', 'trial'):
        ends = dt.date.fromisoformat(sub['ends_on'])
        if invoice['period_end']:
            ends = max(ends, dt.date.fromisoformat(invoice['period_end']))
        c.execute("UPDATE saas_subscriptions SET status='active',ends_on=?,grace_until=NULL WHERE org=? AND id=?",
                  (ends.isoformat(), invoice['org'], sub['id']))
    elif sub and invoice['period_end']:
        ends = max(dt.date.fromisoformat(sub['ends_on']), dt.date.fromisoformat(invoice['period_end']))
        c.execute('UPDATE saas_subscriptions SET ends_on=? WHERE org=? AND id=?',
                  (ends.isoformat(), invoice['org'], sub['id']))
    _event(c, invoice['org'], invoice['subscription'], 'invoice.paid', {'invoice': invoice['id']})


def pay_manual(c, u, d):
    """Tenant records a bank-transfer reference; operator confirms receipt."""
    core.require(u, 'admin', 'finance')
    d = validation.payload(d)
    invoice_id = validation.identifier(d, 'invoice')
    reference = validation.text(d, 'reference', limit=120)
    invoice = c.execute('SELECT * FROM saas_invoices WHERE org=? AND id=?',
                        (u['org'], invoice_id)).fetchone()
    if not invoice or invoice['status'] != 'open':
        raise core.Error('الفاتورة غير متاحة للدفع')
    key = 'manual-' + hashlib.sha256(f"{u['org']}:{invoice_id}:{reference}".encode()).hexdigest()[:40]
    prior = c.execute("SELECT id FROM saas_payments WHERE provider='bank_transfer' AND idempotency_key=?",
                      (key,)).fetchone()
    if prior:
        return prior['id']
    payment_id = c.execute(
        'INSERT INTO saas_payments(org,invoice,provider,provider_ref,idempotency_key,amount_halalas,currency)'
        ' VALUES (?,?,?,?,?,?,?)',
        (u['org'], invoice_id, 'bank_transfer', reference, key,
         invoice['total_halalas'], invoice['currency'])).lastrowid
    _event(c, u['org'], invoice['subscription'], 'payment.recorded',
           {'invoice': invoice_id, 'payment': payment_id}, u['id'])
    core.audit(c, u, 'saas.payment.recorded', {'id': payment_id, 'invoice': invoice_id})
    return payment_id


def payment_confirm(c, u, d, today=None):
    _require_operator(u)
    today = _today(today)
    d = validation.payload(d)
    payment_id = validation.identifier(d, 'payment')
    approve = validation.boolean(d, 'approve', required=False, default=True)
    with _system(c, u):
        payment = c.execute('SELECT * FROM saas_payments WHERE id=?', (payment_id,)).fetchone()
        if not payment or payment['status'] != 'pending':
            raise core.Error('الدفعة غير متاحة للتأكيد')
        invoice = c.execute('SELECT * FROM saas_invoices WHERE org=? AND id=?',
                            (payment['org'], payment['invoice'])).fetchone()
        if approve:
            if payment['amount_halalas'] != invoice['total_halalas'] or payment['currency'] != invoice['currency']:
                raise core.Error('مبلغ الدفعة لا يطابق الفاتورة')
            c.execute("UPDATE saas_payments SET status='succeeded' WHERE id=?", (payment_id,))
            _apply_payment_success(c, invoice, today)
        else:
            c.execute("UPDATE saas_payments SET status='failed' WHERE id=?", (payment_id,))
        _event(c, payment['org'], invoice['subscription'],
               'payment.confirmed' if approve else 'payment.rejected',
               {'payment': payment_id}, u['id'])
    core.audit(c, {'org': payment['org'], 'id': u['id']}, 'saas.payment.confirm', {'id': payment_id})
    return payment_id


def invoice_void(c, u, d):
    _require_operator(u)
    d = validation.payload(d)
    invoice_id = validation.identifier(d, 'invoice')
    with _system(c, u):
        invoice = c.execute('SELECT * FROM saas_invoices WHERE id=?', (invoice_id,)).fetchone()
        if not invoice or invoice['status'] not in ('open', 'draft'):
            raise core.Error('الفاتورة غير قابلة للإلغاء')
        c.execute("UPDATE saas_invoices SET status='void' WHERE id=?", (invoice_id,))
        _event(c, invoice['org'], invoice['subscription'], 'invoice.voided', {'invoice': invoice_id}, u['id'])
    core.audit(c, {'org': invoice['org'], 'id': u['id']}, 'saas.invoice.voided', {'id': invoice_id})
    return invoice_id


class ManualProvider:
    """Bank-transfer provider: no live integration, operator-confirmed."""
    name = 'bank_transfer'


class WebhookProvider:
    """Generic signed-webhook provider abstraction for a future Saudi PSP.

    The owner still decides the actual provider (e.g. a licensed Saudi
    payment gateway), its credentials in Secret Manager, refund/chargeback
    policy and ZATCA e-invoicing before any live wiring.
    """
    name = 'webhook'


def accept_webhook(c, provider, event_id, timestamp, signature, body, *, now=None, today=None):
    """Signed, idempotent payment webhook; amount/currency verified server-side."""
    if not enabled():
        raise core.Error('الاشتراكات غير مفعلة')
    now = int(time.time()) if now is None else now
    today = _today(today)
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,39}', provider or ''):
        raise core.Error('مزود الدفع: حدث دفع من مزود غير معروف')
    secret = os.environ.get('MADAR_SAAS_WEBHOOK_SECRET', '')
    if len(secret) < 32 or not isinstance(event_id, str) or not 1 <= len(event_id) <= 100 \
            or len(body) > 65536:
        raise core.Error('حدث دفع غير مقبول')
    try:
        stamp = int(timestamp)
    except (TypeError, ValueError):
        raise core.Error('مصادقة حدث الدفع: بيانات اعتماد الحدث مرفوضة')
    if abs(now - stamp) > 300:
        raise core.Error('انتهت صلاحية توقيع حدث الدفع')
    expected = hmac.new(secret.encode(), provider.encode() + b'.' + timestamp.encode() + b'.' + event_id.encode() + b'.' + body,
                        hashlib.sha256).hexdigest()
    if not isinstance(signature, str) or not hmac.compare_digest(expected, signature):
        raise core.Error('توقيع حدث الدفع: التوقيع لا يطابق محتوى الحدث')
    data = json.loads(body)
    if not isinstance(data, dict):
        raise core.Error('حدث الدفع: صيغة الحدث غير صحيحة')
    invoice_id = data.get('invoice_id')
    amount = data.get('amount_halalas')
    currency = data.get('currency', 'SAR')
    status = data.get('status')
    reference = data.get('provider_ref', '')
    if type(invoice_id) is not int or type(amount) is not int or amount < 0 \
            or currency != 'SAR' or status not in ('succeeded', 'failed') \
            or not isinstance(reference, str) or len(reference) > 120:
        raise core.Error('بيانات حدث الدفع: حقول الحدث ناقصة أو بصيغة غير صحيحة')
    core.set_context(c, system=True)
    prior = c.execute('SELECT * FROM saas_payments WHERE provider=? AND idempotency_key=?',
                      (provider, event_id)).fetchone()
    if prior:
        if prior['invoice'] != invoice_id or prior['amount_halalas'] != amount:
            raise core.Error('معرف الحدث مستخدم بمحتوى مختلف')
        if prior['status'] == status:
            return {'id': prior['id'], 'duplicate': True}
        if not (prior['status'] == 'failed' and status == 'succeeded'):
            raise core.Error('معرف الحدث مستخدم بحالة مختلفة')
        # Same event id progressing failed -> succeeded: fall through and
        # apply the success instead of swallowing it as a duplicate; the
        # insert below reuses the idempotency key, so update in place.
        invoice = c.execute('SELECT * FROM saas_invoices WHERE id=?',
                            (invoice_id,)).fetchone()
        if not invoice or invoice['status'] != 'open':
            raise core.Error('الفاتورة غير متاحة للدفع')
        if amount != invoice['total_halalas'] or currency != invoice['currency']:
            raise core.Error('مبلغ حدث الدفع لا يطابق الفاتورة')
        c.execute('UPDATE saas_payments SET status=?,provider_ref=? '
                  'WHERE id=?', (status, reference, prior['id']))
        _apply_payment_success(c, invoice, today)
        _event(c, invoice['org'], invoice['subscription'],
               'payment.webhook', {'payment': prior['id'], 'status': status})
        return {'id': prior['id'], 'duplicate': False}
    invoice = c.execute('SELECT * FROM saas_invoices WHERE id=?', (invoice_id,)).fetchone()
    if not invoice or invoice['status'] != 'open':
        raise core.Error('الفاتورة غير متاحة للدفع')
    if amount != invoice['total_halalas'] or currency != invoice['currency']:
        raise core.Error('مبلغ حدث الدفع لا يطابق الفاتورة')
    payment_id = c.execute(
        'INSERT INTO saas_payments(org,invoice,provider,provider_ref,idempotency_key,amount_halalas,currency,status)'
        ' VALUES (?,?,?,?,?,?,?,?)',
        (invoice['org'], invoice_id, provider, reference, event_id, amount, currency, status)).lastrowid
    if status == 'succeeded':
        _apply_payment_success(c, invoice, today)
    _event(c, invoice['org'], invoice['subscription'], 'payment.webhook',
           {'payment': payment_id, 'status': status})
    return {'id': payment_id, 'duplicate': False}


# ------------------------------------------------------------- enforcement
def _enforced_subscription(c, org):
    if not enabled():
        return None
    return current_subscription(c, org)


def check_limit(c, u, kind):
    """Block creating beyond plan limits; existing data is never touched."""
    sub = _enforced_subscription(c, u['org'])
    if not sub:
        return
    if sub['status'] in ('suspended', 'expired', 'cancelled'):
        raise core.Error('الاشتراك موقوف أو منتهٍ؛ جدّد الاشتراك للمتابعة')
    limit = {'employees': sub['employee_limit'], 'users': sub['user_limit'],
             'branches': sub['branch_limit']}[kind]
    if limit and usage(c, u['org'])[kind] >= limit:
        raise core.Error('بلغت حد الباقة الحالي؛ رقِّ الباقة لإضافة المزيد')


def feature_allowed(c, org, feature):
    sub = _enforced_subscription(c, org)
    if not sub:
        return True
    try:
        features = json.loads(sub['features'])
    except (ValueError, TypeError):
        features = []
    return feature in features or '*' in features


def guard_route(c, u, path):
    """SaaS gate for mutation routes; saas/account routes always pass."""
    if not enabled() or path.startswith('/api/saas/'):
        return
    sub = _enforced_subscription(c, u['org'])
    if not sub:
        return
    if sub['status'] in ('suspended', 'expired'):
        raise core.Error('الاشتراك موقوف أو منتهٍ؛ جدّد الاشتراك للمتابعة')
    for prefix, feature in ROUTE_FEATURES:
        if path.startswith(prefix) and not feature_allowed(c, u['org'], feature):
            raise core.Error('هذه الميزة غير مشمولة في باقة اشتراكك')


# --------------------------------------------------------------- lifecycle
def lifecycle_org(c, org, today=None):
    """Worker transitions: trial conversion, past-due grace, suspension."""
    today = _today(today)
    sub = current_subscription(c, org)
    if not sub:
        return 0
    changed = 0
    ends = dt.date.fromisoformat(sub['ends_on'])
    if sub['status'] == 'trial' and sub['trial_ends_on'] \
            and dt.date.fromisoformat(sub['trial_ends_on']) < today:
        if sub['cancel_at_period_end']:
            c.execute("UPDATE saas_subscriptions SET status='cancelled' WHERE org=? AND id=?", (org, sub['id']))
            _event(c, org, sub['id'], 'subscription.cancelled', {'after': 'trial'})
        else:
            grace = today + dt.timedelta(days=sub['grace_days'])
            invoice_id = _issue_invoice(c, org, sub['id'],
                                        [(f"اشتراك {sub['plan_name']}", 1, sub['price_halalas'])],
                                        today, ends, today)
            c.execute("UPDATE saas_subscriptions SET status='past_due',grace_until=? WHERE org=? AND id=?",
                      (grace.isoformat(), org, sub['id']))
            _event(c, org, sub['id'], 'subscription.trial_converted', {'invoice': invoice_id})
        changed += 1
    elif sub['status'] == 'active' and ends < today:
        if sub['cancel_at_period_end']:
            c.execute("UPDATE saas_subscriptions SET status='cancelled' WHERE org=? AND id=?", (org, sub['id']))
            _event(c, org, sub['id'], 'subscription.cancelled', {'after': 'period'})
        else:
            period_end = ends + dt.timedelta(days=CYCLES[sub['cycle']])
            existing = c.execute(
                "SELECT id FROM saas_invoices WHERE org=? AND subscription=? AND period_start=? AND status IN ('open','paid')",
                (org, sub['id'], ends.isoformat())).fetchone()
            invoice_id = existing['id'] if existing else _issue_invoice(
                c, org, sub['id'], [(f"تجديد اشتراك {sub['plan_name']}", 1, sub['price_halalas'])],
                ends, period_end, today)
            grace = today + dt.timedelta(days=sub['grace_days'])
            c.execute("UPDATE saas_subscriptions SET status='past_due',grace_until=? WHERE org=? AND id=?",
                      (grace.isoformat(), org, sub['id']))
            _event(c, org, sub['id'], 'subscription.past_due', {'invoice': invoice_id})
        changed += 1
    elif sub['status'] == 'past_due' and sub['grace_until'] \
            and dt.date.fromisoformat(sub['grace_until']) < today:
        c.execute("UPDATE saas_subscriptions SET status='suspended' WHERE org=? AND id=?", (org, sub['id']))
        _event(c, org, sub['id'], 'subscription.suspended', {'reason': 'grace_expired'})
        changed += 1
    return changed


# ----------------------------------------------------------------- signup
def self_signup(c, d, today=None):
    """Closed by default; creates organization + admin (+ trial if chosen)."""
    if not self_signup_enabled():
        raise core.Error('التسجيل الذاتي غير مفعّل')
    today = _today(today)
    d = validation.payload(d)
    name = validation.text(d, 'organization', limit=150)
    username = validation.text(d, 'username', limit=100)
    password = validation.password(d)
    plan_code = validation.text(d, 'plan_code', limit=60, required=False)
    core.set_context(c, system=True)
    if c.execute('SELECT 1 FROM users WHERE username=?', (username,)).fetchone():
        raise core.Error('اسم المستخدم مستخدم مسبقًا')
    org = c.execute('INSERT INTO organizations(name) VALUES (?)', (name,)).lastrowid
    uid = c.execute("INSERT INTO users(org,username,password,role) VALUES (?,?,?,'admin')",
                    (org, username, core.password_hash(password))).lastrowid
    if plan_code:
        plan = c.execute('SELECT * FROM saas_plans WHERE code=? AND active=1', (plan_code,)).fetchone()
        if not plan:
            raise core.Error('الباقة غير متاحة')
        actor = {'org': org, 'id': uid, 'role': 'admin'}
        subscribe(c, actor, {'plan': plan['id']}, today=today)
    core.audit(c, {'org': org, 'id': uid}, 'saas.self_signup', {})
    return org


# --------------------------------------------------------------- snapshot
def snapshot(c, u):
    if u['role'] not in ('admin', 'finance'):
        return {}
    operator = is_operator(u)
    result = {'saas_enabled': enabled(), 'saas_operator': operator,
              'saas_self_signup': self_signup_enabled()}
    with _system(c, u):
        plans = c.execute('SELECT * FROM saas_plans ORDER BY price_halalas,id').fetchall()
        result['saas_plans'] = [_plan_dict(p) for p in plans if operator or p['active']]
        sub = current_subscription(c, u['org'])
        result['saas_subscription'] = None
        if sub:
            item = dict(sub)
            try:
                item['features'] = json.loads(item['features'])
            except (ValueError, TypeError):
                item['features'] = []
            item['usage'] = usage(c, u['org'])
            result['saas_subscription'] = item
        result['saas_invoices'] = [dict(r) for r in c.execute(
            'SELECT * FROM saas_invoices WHERE org=? ORDER BY id DESC LIMIT 100', (u['org'],))]
        result['saas_payments'] = [dict(r) for r in c.execute(
            'SELECT * FROM saas_payments WHERE org=? ORDER BY id DESC LIMIT 100', (u['org'],))]
        if operator:
            result['saas_customers'] = [dict(r) for r in c.execute(
                'SELECT o.id AS org,o.name,s.id AS subscription,s.status,s.ends_on,p.code AS plan_code '
                'FROM organizations o LEFT JOIN saas_subscriptions s ON s.org=o.id '
                "AND s.status NOT IN ('cancelled','expired') LEFT JOIN saas_plans p ON p.id=s.plan "
                'ORDER BY o.id LIMIT 500')]
            result['saas_pending_payments'] = [dict(r) for r in c.execute(
                "SELECT pay.*,o.name AS org_name FROM saas_payments pay "
                "JOIN organizations o ON o.id=pay.org WHERE pay.status='pending' ORDER BY pay.id LIMIT 200")]
    return result

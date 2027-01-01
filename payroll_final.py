"""Final payroll disbursement approval and configurable absence deduction (RC60).

Final approval is a third, independent step after draft creation and review:
the approver must differ from both the creator and the reviewer, and the
approved totals are frozen in an audit record. It authorizes disbursement
preparation inside the system only; no bank transfer is executed.

Absence deduction is OFF by default and only runs when the organization
explicitly enables its policy (operational control). When enabled, a draft
run deducts for scheduled workdays (excluding configured weekend days and
active holidays) with neither an attendance record nor approved leave.
Daily rate = (base + fixed allowance) / divisor_days, scaled by
deduct_percent; one-off payroll adjustments (bonus/overtime) never inflate
the daily rate,
rounded to halalas and capped at the line net. Every line is itemized in
payroll_absence_lines so finance can audit each deduction.
"""
import calendar
import datetime as dt

import core
import validation

SCHEMA = '''
CREATE TABLE IF NOT EXISTS payroll_final_approvals(org INTEGER NOT NULL,run INTEGER NOT NULL,approved_by INTEGER NOT NULL REFERENCES users(id),note TEXT NOT NULL DEFAULT '',employees INTEGER NOT NULL,total_net INTEGER NOT NULL,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,run),FOREIGN KEY(org,run) REFERENCES payroll(org,id));
CREATE TABLE IF NOT EXISTS payroll_absence_policies(org INTEGER PRIMARY KEY REFERENCES organizations(id),enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),divisor_days INTEGER NOT NULL DEFAULT 30 CHECK(divisor_days BETWEEN 1 AND 31),deduct_percent INTEGER NOT NULL DEFAULT 100 CHECK(deduct_percent BETWEEN 1 AND 100),weekend_days TEXT NOT NULL DEFAULT '4,5',updated_by INTEGER REFERENCES users(id),revision INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS payroll_absence_lines(org INTEGER NOT NULL,run INTEGER NOT NULL,employee INTEGER NOT NULL,workdays INTEGER NOT NULL,present_days INTEGER NOT NULL,leave_days INTEGER NOT NULL,absence_days INTEGER NOT NULL,amount INTEGER NOT NULL,PRIMARY KEY(org,run,employee),FOREIGN KEY(org,run) REFERENCES payroll(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
'''

# Python weekday(): Monday=0 .. Sunday=6. Saudi weekend default Fri/Sat = 4,5.
DEFAULT_POLICY = {'enabled': 0, 'divisor_days': 30, 'deduct_percent': 100,
                  'weekend_days': '4,5', 'revision': 0}


def policy(c, u):
    row = c.execute('SELECT enabled,divisor_days,deduct_percent,weekend_days,revision '
                    'FROM payroll_absence_policies WHERE org=?', (u['org'],)).fetchone()
    return dict(row) if row else dict(DEFAULT_POLICY)


def save_policy(c, u, d):
    core.require(u, 'admin', 'finance')
    d = validation.payload(d)
    weekend = d.get('weekend_days', [4, 5])
    if (not isinstance(weekend, list) or len(weekend) > 6
            or any(type(x) is not int or not 0 <= x <= 6 for x in weekend)
            or len(set(weekend)) != len(weekend)):
        raise core.Error('أيام نهاية الأسبوع: اختر أيامًا صحيحة من أيام الأسبوع',field='weekend_days')
    enabled = int(validation.boolean(d, 'enabled'))
    divisor = validation.integer(d, 'divisor_days', minimum=1, maximum=31,
                                 required=False, default=30)
    percent = validation.integer(d, 'deduct_percent', minimum=1, maximum=100,
                                 required=False, default=100)
    c.execute(
        'INSERT INTO payroll_absence_policies(org,enabled,divisor_days,deduct_percent,'
        'weekend_days,updated_by,revision) VALUES (?,?,?,?,?,?,1) '
        'ON CONFLICT(org) DO UPDATE SET enabled=excluded.enabled,'
        'divisor_days=excluded.divisor_days,deduct_percent=excluded.deduct_percent,'
        'weekend_days=excluded.weekend_days,updated_by=excluded.updated_by,'
        'revision=payroll_absence_policies.revision+1',
        (u['org'], enabled, divisor, percent,
         ','.join(str(x) for x in sorted(weekend)), u['id']))
    core.audit(c, u, 'payroll.absence_policy', {'enabled': enabled,
                                                'divisor_days': divisor,
                                                'deduct_percent': percent})
    return enabled


def _workdays(c, org, period, weekend):
    year, month = int(period[:4]), int(period[5:7])
    holidays = {r[0] for r in c.execute(
        'SELECT day FROM leave_holidays WHERE org=? AND active=1 AND day LIKE ?',
        (org, period + '-%'))}
    days = []
    for day in range(1, calendar.monthrange(year, month)[1] + 1):
        date = dt.date(year, month, day)
        if date.weekday() not in weekend and date.isoformat() not in holidays:
            days.append(date)
    return days


def apply_absence(c, u, run, period, fixed=None):
    """Itemize and apply absence deductions to a fresh draft; no-op if disabled.

    ``fixed`` maps employee -> (base, fixed allowance) captured before
    one-off payroll adjustments, so bonuses/overtime do not inflate the
    daily rate. Without it the current line values are used.
    """
    p = policy(c, u)
    if not p['enabled']:
        return 0
    weekend = {int(x) for x in p['weekend_days'].split(',') if x != ''}
    workdays = _workdays(c, u['org'], period, weekend)
    workday_set = {d.isoformat() for d in workdays}
    total = 0
    lines = c.execute('SELECT employee,base,allowance,net FROM payroll_lines '
                      'WHERE org=? AND run=?', (u['org'], run)).fetchall()
    for line in lines:
        eid = line['employee']
        present = {r[0] for r in c.execute(
            'SELECT day FROM attendance WHERE org=? AND employee=? AND day LIKE ?',
            (u['org'], eid, period + '-%'))} & workday_set
        leave = set()
        for r in c.execute(
                "SELECT start,end FROM requests WHERE org=? AND employee=? "
                "AND status='approved' AND start<=? AND end>=?",
                (u['org'], eid, period + '-31', period + '-01')):
            start = max(dt.date.fromisoformat(r['start']), workdays[0]) if workdays else None
            end = min(dt.date.fromisoformat(r['end']), workdays[-1]) if workdays else None
            if start and end and start <= end:
                cursor = start
                while cursor <= end:
                    if cursor.isoformat() in workday_set:
                        leave.add(cursor.isoformat())
                    cursor += dt.timedelta(days=1)
        leave -= present
        absence = max(0, len(workdays) - len(present) - len(leave))
        base, allowance = (fixed or {}).get(
            eid, (line['base'], line['allowance']))
        daily = (base + allowance) * p['deduct_percent'] / 100 \
            / p['divisor_days']
        amount = min(int(round(daily * absence)), line['net'])
        c.execute('INSERT INTO payroll_absence_lines VALUES (?,?,?,?,?,?,?,?)',
                  (u['org'], run, eid, len(workdays), len(present), len(leave),
                   absence, amount))
        if amount:
            c.execute('UPDATE payroll_lines SET deduction=deduction+?,net=net-? '
                      'WHERE org=? AND run=? AND employee=?',
                      (amount, amount, u['org'], run, eid))
            total += amount
    core.audit(c, u, 'payroll.absence_applied', {'run': run, 'amount': total})
    return total


def approve_final(c, u, d):
    """Third independent approval: draft -> reviewed -> approved (disbursement)."""
    core.require(u, 'admin', 'finance')
    d = validation.payload(d)
    rid = validation.identifier(d)
    note = validation.text(d, 'note', limit=500, required=False)
    run = c.execute("SELECT * FROM payroll WHERE org=? AND id=? AND status='reviewed'",
                    (u['org'], rid)).fetchone()
    if not run:
        raise core.Error('المسير غير متاح للاعتماد النهائي؛ يلزم مراجعته أولًا')
    if u['id'] in (run['created_by'], run['reviewed_by']):
        raise core.Error('الاعتماد النهائي يتطلب مستخدمًا مستقلًا عن المنشئ والمراجع')
    totals = c.execute('SELECT COUNT(*) AS employees,COALESCE(SUM(net),0) AS total '
                       'FROM payroll_lines WHERE org=? AND run=?',
                       (u['org'], rid)).fetchone()
    if not totals['employees']:
        raise core.Error('لا توجد سطور رواتب للاعتماد')
    c.execute("UPDATE payroll SET status='approved' WHERE org=? AND id=?",
              (u['org'], rid))
    c.execute('INSERT INTO payroll_final_approvals(org,run,approved_by,note,employees,'
              'total_net) VALUES (?,?,?,?,?,?)',
              (u['org'], rid, u['id'], note, totals['employees'], totals['total']))
    core.audit(c, u, 'payroll.final_approved',
               {'id': rid, 'employees': totals['employees'],
                'total_net': totals['total']})
    return rid


def snapshot(c, u):
    result = {'payroll_absence_policy': None, 'payroll_absence_lines': [],
              'payroll_final_approvals': []}
    if u['role'] not in ('admin', 'finance'):
        return result
    result['payroll_absence_policy'] = policy(c, u)
    result['payroll_absence_lines'] = [dict(r) for r in c.execute(
        'SELECT a.*,p.period,e.name FROM payroll_absence_lines a '
        'JOIN payroll p ON p.org=a.org AND p.id=a.run '
        'JOIN employees e ON e.org=a.org AND e.id=a.employee '
        'WHERE a.org=? ORDER BY a.run DESC,e.id LIMIT 500', (u['org'],))]
    result['payroll_final_approvals'] = [dict(r) for r in c.execute(
        'SELECT f.*,p.period FROM payroll_final_approvals f '
        'JOIN payroll p ON p.org=f.org AND p.id=f.run '
        'WHERE f.org=? ORDER BY f.run DESC', (u['org'],))]
    return result

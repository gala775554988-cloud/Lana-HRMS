"""قسم المستشفيات — فروع ومنشآت تابعة بموظفيها (لانا HR).

المستشفى منشأة لها موظفوها وأقسامها ومديرها، لا خانة في ملف الموظف.
النطاق خادمي: مدير النظام ومدير HR يريان الكل؛ HR والمالية والرواتب
الكل افتراضيًا مع إمكان حصرهم بمنح نطاق (hospital_scope_grants)؛
المدير/المشرف مستشفاه وفريقه فقط؛ الموظف ملفه فقط.
معرّف فرع Odoo خارجي اختياري (نص فقط) — لا اتصال Odoo في هذه المرحلة.
مسير الرواتب واحد للشركة مع تجميع حسب المستشفى (قرار افتراضي موثق).
"""
import datetime as dt
import re

import core

SCHEMA = '''
CREATE TABLE IF NOT EXISTS hospitals(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),code TEXT NOT NULL,name TEXT NOT NULL,city TEXT NOT NULL DEFAULT '',address TEXT NOT NULL DEFAULT '',phone TEXT NOT NULL DEFAULT '',email TEXT NOT NULL DEFAULT '',manager_employee INTEGER,beds INTEGER,capacity INTEGER,status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','archived')),notes TEXT NOT NULL DEFAULT '',odoo_branch_ref TEXT NOT NULL DEFAULT '',branch INTEGER,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,archived_at TEXT,UNIQUE(org,id),UNIQUE(org,code),FOREIGN KEY(org,manager_employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS hospital_departments(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,hospital INTEGER NOT NULL,name TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','archived')),UNIQUE(org,id),UNIQUE(org,hospital,name),FOREIGN KEY(org,hospital) REFERENCES hospitals(org,id));
CREATE TABLE IF NOT EXISTS employee_hospital(org INTEGER NOT NULL,employee INTEGER NOT NULL,hospital INTEGER NOT NULL,hospital_department INTEGER,since TEXT NOT NULL DEFAULT CURRENT_DATE,PRIMARY KEY(org,employee),FOREIGN KEY(org,employee) REFERENCES employees(org,id),FOREIGN KEY(org,hospital) REFERENCES hospitals(org,id),FOREIGN KEY(org,hospital_department) REFERENCES hospital_departments(org,id));
CREATE TABLE IF NOT EXISTS hospital_transfers(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,from_hospital INTEGER,from_department INTEGER,to_hospital INTEGER,to_department INTEGER,effective_date TEXT NOT NULL,reason TEXT NOT NULL DEFAULT '',approved_by INTEGER NOT NULL REFERENCES users(id),created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS hospital_scope_grants(org INTEGER NOT NULL,user_id INTEGER NOT NULL REFERENCES users(id),hospital INTEGER NOT NULL,granted_by INTEGER NOT NULL REFERENCES users(id),created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,user_id,hospital),FOREIGN KEY(org,hospital) REFERENCES hospitals(org,id));
CREATE INDEX IF NOT EXISTS employee_hospital_hospital ON employee_hospital(org,hospital);
CREATE INDEX IF NOT EXISTS hospital_transfers_employee ON hospital_transfers(org,employee,id);
'''

ALL_ROLES = ('admin', 'hr_manager')
SCOPABLE_ROLES = ('hr', 'finance', 'payroll')
MANAGE_ROLES = ('admin', 'hr_manager', 'hr')


def _persona(c, u):
    import role_scope
    return role_scope.persona(c, u)


def _tables(c):
    try:
        c.execute('SAVEPOINT hospitals_probe')
        try:
            c.execute('SELECT 1 FROM hospitals LIMIT 1').fetchone()
        except Exception:
            c.execute('ROLLBACK TO hospitals_probe')
            c.execute('RELEASE hospitals_probe')
            return False
        c.execute('RELEASE hospitals_probe')
        return True
    except Exception:
        return False


def visible_ids(c, u):
    """None = كل المستشفيات؛ وإلا مجموعة المعرّفات المسموحة."""
    if not _tables(c):
        return set()
    p = _persona(c, u)
    if p in ALL_ROLES:
        return None
    if p in SCOPABLE_ROLES:
        rows = [r[0] for r in c.execute(
            'SELECT hospital FROM hospital_scope_grants '
            'WHERE org=? AND user_id=?', (u['org'], u['id']))]
        return set(rows) if rows else None
    own = u['employee']
    if own is None:
        return set()
    ids = {r[0] for r in c.execute(
        'SELECT hospital FROM employee_hospital WHERE org=? AND employee=?',
        (u['org'], own))}
    ids |= {r[0] for r in c.execute(
        'SELECT id FROM hospitals WHERE org=? AND manager_employee=?',
        (u['org'], own))}
    return ids


def _row(c, u, hospital_id):
    if type(hospital_id) is not int or hospital_id <= 0:
        raise core.Error('المستشفى: اختر مستشفى صحيحًا من القائمة',
                         field='hospital')
    row = c.execute('SELECT * FROM hospitals WHERE org=? AND id=?',
                    (u['org'], hospital_id)).fetchone()
    if not row:
        raise core.Error('المستشفى: هذا المستشفى غير موجود', field='hospital')
    return row


def require_visible(c, u, hospital_id):
    row = _row(c, u, hospital_id)
    allowed = visible_ids(c, u)
    if allowed is not None and row['id'] not in allowed:
        raise core.Error(
            f"المستشفى «{row['name']}» خارج نطاقك — لا تملك صلاحية "
            'الوصول إلى مستشفى آخر', field='hospital')
    return row


def _require_manage(c, u):
    p = _persona(c, u)
    if p not in MANAGE_ROLES:
        raise core.Error('إدارة المستشفيات لمدير النظام ومدير الموارد '
                         'البشرية والموارد البشرية فقط')
    return p


def _text(d, key, label, maximum=200, required=False):
    v = d.get(key)
    if v is None:
        v = ''
    if not isinstance(v, str):
        raise core.Error(f'{label}: أدخل نصًا صحيحًا', field=key)
    v = v.strip()
    if required and not v:
        raise core.Error(f'{label}: حقل مطلوب', field=key)
    if len(v) > maximum:
        raise core.Error(f'{label}: الحد الأقصى {maximum} حرفًا '
                         f'(أدخلت {len(v)})', field=key)
    return v


def _optional_int(d, key, label, maximum=1000000):
    v = d.get(key)
    if v in (None, ''):
        return None
    v = core.integer_value(v, field=key, label=label)
    if not 0 <= v <= maximum:
        raise core.Error(f'{label}: بين 0 و{maximum}', field=key)
    return v


def _clean(c, u, d, current=None):
    code = _text(d, 'code', 'كود المستشفى', 40, required=True).upper()
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9_-]{0,39}', code):
        raise core.Error('كود المستشفى: حروف إنجليزية وأرقام وشرطات فقط',
                         field='code')
    dup = c.execute('SELECT id FROM hospitals WHERE org=? AND code=?',
                    (u['org'], code)).fetchone()
    if dup and (current is None or dup[0] != current):
        raise core.Error(f'كود المستشفى: الكود {code} مستخدم لمستشفى آخر',
                         field='code')
    manager = d.get('manager_employee')
    if manager in ('', None):
        manager = None
    else:
        manager = core.integer_value(manager, field='manager_employee',
                                     label='مدير المستشفى')
        if not c.execute('SELECT 1 FROM employees WHERE org=? AND id=? '
                         'AND active=1', (u['org'], manager)).fetchone():
            raise core.Error('مدير المستشفى: اختر موظفًا نشطًا موجودًا',
                             field='manager_employee')
    email = _text(d, 'email', 'البريد', 200)
    if email and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
        raise core.Error('البريد: أدخل بريدًا صحيحًا', field='email')
    return {
        'code': code,
        'name': _text(d, 'name', 'اسم المستشفى', 200, required=True),
        'city': _text(d, 'city', 'المدينة', 100),
        'address': _text(d, 'address', 'العنوان', 300),
        'phone': _text(d, 'phone', 'الهاتف', 40),
        'email': email,
        'manager_employee': manager,
        'beds': _optional_int(d, 'beds', 'عدد الأسرّة'),
        'capacity': _optional_int(d, 'capacity', 'السعة'),
        'notes': _text(d, 'notes', 'الملاحظات', 1000),
        'odoo_branch_ref': _text(d, 'odoo_branch_ref',
                                 'معرّف فرع Odoo', 100),
    }


def create(c, u, d):
    _require_manage(c, u)
    values = _clean(c, u, d or {})
    cols = ','.join(values)
    i = c.execute(f'INSERT INTO hospitals(org,{cols}) VALUES '
                  f'({",".join("?" for _ in range(len(values) + 1))})',
                  (u['org'], *values.values())).lastrowid
    core.audit(c, u, 'hospital.created', {'id': i, 'code': values['code']})
    return {'id': i, 'name': values['name'], 'code': values['code']}


def update(c, u, d):
    _require_manage(c, u)
    row = require_visible(c, u, (d or {}).get('id'))
    values = _clean(c, u, d, current=row['id'])
    sets = ','.join(k + '=?' for k in values)
    c.execute(f'UPDATE hospitals SET {sets} WHERE org=? AND id=?',
              (*values.values(), u['org'], row['id']))
    core.audit(c, u, 'hospital.updated', {'id': row['id']})
    return {'id': row['id'], 'name': values['name']}


def archive_bulk(c, u, d):
    """أرشفة/استعادة جماعية؛ النتيجة تسمي كل مستشفى ونتيجته."""
    _require_manage(c, u)
    ids = (d or {}).get('ids')
    if not isinstance(ids, list) or not ids or len(ids) > 200 or \
            any(type(i) is not int for i in ids):
        raise core.Error('التحديد: حدّد من مستشفى واحد إلى 200 مستشفى',
                         field='ids')
    active = (d or {}).get('active')
    if type(active) is not bool:
        raise core.Error('الحالة: اختر أرشفة أو استعادة', field='active')
    done, failed = [], []
    for hid in dict.fromkeys(ids):
        try:
            row = require_visible(c, u, hid)
        except core.Error as exc:
            failed.append({'id': hid, 'name': f'#{hid}',
                           'reason': str(exc)})
            continue
        target = 'active' if active else 'archived'
        if row['status'] == target:
            failed.append({'id': hid, 'name': row['name'], 'reason':
                           'المستشفى بالفعل في الحالة المطلوبة'})
            continue
        if not active:
            staff = c.execute(
                'SELECT count(*) FROM employee_hospital eh JOIN employees e '
                'ON e.org=eh.org AND e.id=eh.employee WHERE eh.org=? AND '
                'eh.hospital=? AND e.active=1',
                (u['org'], hid)).fetchone()[0]
            if staff:
                failed.append({'id': hid, 'name': row['name'], 'reason':
                               f'فيه {staff} موظف نشط — انقلهم أولًا '
                               'قبل الأرشفة'})
                continue
        c.execute('UPDATE hospitals SET status=?,archived_at=? WHERE org=? '
                  'AND id=?', (target, None if active else
                               dt.datetime.now(dt.timezone.utc)
                               .strftime('%Y-%m-%d %H:%M:%S'),
                               u['org'], hid))
        done.append({'id': hid, 'name': row['name']})
    core.audit(c, u, 'hospital.' + ('restored' if active else 'archived'),
               {'done': len(done), 'failed': len(failed)})
    return {'done': done, 'failed': failed}


def department_create(c, u, d):
    _require_manage(c, u)
    hospital = require_visible(c, u, (d or {}).get('hospital'))
    if hospital['status'] != 'active':
        raise core.Error('المستشفى مؤرشف — استعده قبل إضافة قسم',
                         field='hospital')
    name = _text(d, 'name', 'اسم القسم', 150, required=True)
    if c.execute('SELECT 1 FROM hospital_departments WHERE org=? AND '
                 'hospital=? AND name=?',
                 (u['org'], hospital['id'], name)).fetchone():
        raise core.Error(f'القسم «{name}» موجود في هذا المستشفى',
                         field='name')
    i = c.execute('INSERT INTO hospital_departments(org,hospital,name) '
                  'VALUES (?,?,?)', (u['org'], hospital['id'], name)).lastrowid
    core.audit(c, u, 'hospital.department.created',
               {'id': i, 'hospital': hospital['id']})
    return {'id': i, 'name': name, 'hospital': hospital['id']}


def _department(c, u, hospital_id, department_id):
    if department_id in (None, ''):
        return None
    department_id = core.integer_value(department_id,
                                       field='hospital_department',
                                       label='قسم المستشفى')
    row = c.execute('SELECT * FROM hospital_departments WHERE org=? AND '
                    'id=? AND hospital=? AND status=?',
                    (u['org'], department_id, hospital_id,
                     'active')).fetchone()
    if not row:
        raise core.Error('قسم المستشفى: هذا القسم ليس من أقسام المستشفى '
                         'المختار', field='hospital_department')
    return row


def assign(c, u, d):
    """ربط/نقل موظف إلى مستشفى وقسمه، بسجل تاريخي لا يمحو السابق."""
    _require_manage(c, u)
    d = d or {}
    employee_id = core.integer_value(d.get('employee'), field='employee',
                                     label='الموظف')
    emp = c.execute('SELECT * FROM employees WHERE org=? AND id=? AND '
                    'active=1', (u['org'], employee_id)).fetchone()
    if not emp:
        raise core.Error('الموظف: اختر موظفًا نشطًا موجودًا',
                         field='employee')
    hospital = require_visible(c, u, d.get('hospital'))
    if hospital['status'] != 'active':
        raise core.Error('المستشفى مؤرشف — لا يُنقل إليه موظف',
                         field='hospital')
    # الموظف الحالي في مستشفى خارج نطاق الناقل لا يُنقل بصمت.
    current = c.execute('SELECT * FROM employee_hospital WHERE org=? AND '
                        'employee=?', (u['org'], employee_id)).fetchone()
    if current:
        allowed = visible_ids(c, u)
        if allowed is not None and current['hospital'] not in allowed:
            raise core.Error('هذا الموظف في مستشفى خارج نطاقك — لا يمكنك '
                             'نقله', field='employee')
    dept = _department(c, u, hospital['id'], d.get('hospital_department'))
    reason = _text(d, 'reason', 'سبب النقل', 500)
    if current and not reason:
        raise core.Error('سبب النقل: حقل مطلوب عند نقل موظف بين '
                         'المستشفيات', field='reason')
    effective = d.get('effective_date') or dt.date.today().isoformat()
    effective = core.date_value(effective, 'effective_date',
                                'تاريخ النقل').isoformat()
    from_h = current['hospital'] if current else None
    from_d = current['hospital_department'] if current else None
    if current and from_h == hospital['id'] and \
            from_d == (dept['id'] if dept else None):
        raise core.Error('الموظف بالفعل في هذا المستشفى والقسم',
                         field='hospital')
    c.execute('INSERT INTO employee_hospital(org,employee,hospital,'
              'hospital_department,since) VALUES (?,?,?,?,?) '
              'ON CONFLICT(org,employee) DO UPDATE SET '
              'hospital=excluded.hospital,'
              'hospital_department=excluded.hospital_department,'
              'since=excluded.since',
              (u['org'], employee_id, hospital['id'],
               dept['id'] if dept else None, effective))
    c.execute('INSERT INTO hospital_transfers(org,employee,from_hospital,'
              'from_department,to_hospital,to_department,effective_date,'
              'reason,approved_by) VALUES (?,?,?,?,?,?,?,?,?)',
              (u['org'], employee_id, from_h, from_d, hospital['id'],
               dept['id'] if dept else None, effective,
               reason or 'ربط أولي', u['id']))
    if dept:
        c.execute('UPDATE employees SET department=? WHERE org=? AND id=?',
                  (dept['name'], u['org'], employee_id))
    core.audit(c, u, 'hospital.employee.transferred',
               {'employee': employee_id, 'from': from_h,
                'to': hospital['id']})
    return {'employee': employee_id, 'hospital': hospital['id'],
            'hospital_name': hospital['name'],
            'department': dept['name'] if dept else ''}


def set_scope(c, u, d):
    """حصر HR/مالية/رواتب بمستشفيات محددة (قائمة فارغة = الكل)."""
    if _persona(c, u) not in ALL_ROLES:
        raise core.Error('منح نطاق المستشفيات لمدير النظام ومدير الموارد '
                         'البشرية فقط')
    d = d or {}
    user_id = core.integer_value(d.get('user_id'), field='user_id',
                                 label='المستخدم')
    target = c.execute('SELECT id,role,system_role FROM users WHERE org=? '
                       'AND id=?', (u['org'], user_id)).fetchone()
    if not target:
        raise core.Error('المستخدم: هذا الحساب غير موجود', field='user_id')
    ids = d.get('hospital_ids') or []
    if not isinstance(ids, list) or len(ids) > 200 or \
            any(type(i) is not int for i in ids):
        raise core.Error('المستشفيات: أرسل قائمة معرّفات صحيحة',
                         field='hospital_ids')
    for hid in ids:
        _row(c, u, hid)
    c.execute('DELETE FROM hospital_scope_grants WHERE org=? AND user_id=?',
              (u['org'], user_id))
    for hid in dict.fromkeys(ids):
        c.execute('INSERT INTO hospital_scope_grants(org,user_id,hospital,'
                  'granted_by) VALUES (?,?,?,?)',
                  (u['org'], user_id, hid, u['id']))
    core.audit(c, u, 'hospital.scope.set',
               {'user': user_id, 'hospitals': len(set(ids))})
    return {'user_id': user_id, 'hospital_ids': sorted(set(ids))}


def _summary(c, u, row):
    hid = row['id']
    staff = c.execute('SELECT count(*) FROM employee_hospital eh JOIN '
                      'employees e ON e.org=eh.org AND e.id=eh.employee '
                      'WHERE eh.org=? AND eh.hospital=? AND e.active=1',
                      (u['org'], hid)).fetchone()[0]
    departments = [dict(r) for r in c.execute(
        'SELECT d.id,d.name,d.status,(SELECT count(*) FROM '
        'employee_hospital eh JOIN employees e ON e.org=eh.org AND '
        'e.id=eh.employee WHERE eh.org=d.org AND '
        'eh.hospital_department=d.id AND e.active=1) AS employees FROM '
        'hospital_departments d WHERE d.org=? AND d.hospital=? ORDER BY d.id',
        (u['org'], hid))]
    manager_name = ''
    if row['manager_employee']:
        m = c.execute('SELECT name FROM employees WHERE org=? AND id=?',
                      (u['org'], row['manager_employee'])).fetchone()
        manager_name = m[0] if m else ''
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=3))) \
        .date().isoformat()
    attendance_today = c.execute(
        'SELECT count(*) FROM attendance a JOIN employee_hospital eh ON '
        'eh.org=a.org AND eh.employee=a.employee WHERE a.org=? AND '
        'eh.hospital=? AND a.day=?', (u['org'], hid, today)).fetchone()[0]
    pending = c.execute(
        'SELECT count(*) FROM requests r JOIN employee_hospital eh ON '
        'eh.org=r.org AND eh.employee=r.employee WHERE r.org=? AND '
        'eh.hospital=? AND r.status=?',
        (u['org'], hid, 'pending')).fetchone()[0]
    payroll_total = None
    run = c.execute('SELECT id,period FROM payroll WHERE org=? ORDER BY '
                    'period DESC,id DESC LIMIT 1', (u['org'],)).fetchone()
    if run:
        payroll_total = c.execute(
            'SELECT COALESCE(SUM(l.net),0) FROM payroll_lines l JOIN '
            'employee_hospital eh ON eh.org=l.org AND eh.employee=l.employee '
            'WHERE l.org=? AND l.run=? AND eh.hospital=?',
            (u['org'], run['id'], hid)).fetchone()[0]
    return {**dict(row), 'employees': staff, 'departments': departments,
            'departments_count': len(departments),
            'manager_name': manager_name,
            'attendance_today': attendance_today,
            'pending_requests': pending,
            'last_payroll_period': run['period'] if run else None,
            'last_payroll_total': payroll_total}


def snapshot(c, u):
    """قائمة المستشفيات ضمن النطاق + ربط الموظفين الظاهرين."""
    if not _tables(c):
        return {'hospitals': [], 'employee_hospital': [],
                'hospital_transfers': [], 'hospital_can_manage': False}
    allowed = visible_ids(c, u)
    rows = c.execute('SELECT * FROM hospitals WHERE org=? ORDER BY status,'
                     'name', (u['org'],)).fetchall()
    p = _persona(c, u)
    if p == 'employee':
        hospitals = [{'id': r['id'], 'name': r['name'], 'code': r['code'],
                      'city': r['city'], 'status': r['status'],
                      'employees': 0, 'departments': [],
                      'departments_count': 0, 'manager_name': '',
                      'attendance_today': 0, 'pending_requests': 0,
                      'last_payroll_period': None,
                      'last_payroll_total': None}
                     for r in rows
                     if allowed is None or r['id'] in allowed]
    else:
        hospitals = [_summary(c, u, r) for r in rows
                     if allowed is None or r['id'] in allowed]
    links = []
    if p != 'employee':
        links = [dict(r) for r in c.execute(
            'SELECT eh.employee,eh.hospital,eh.hospital_department,eh.since,'
            'h.name AS hospital_name,h.code AS hospital_code,'
            'd.name AS hospital_department_name FROM employee_hospital eh '
            'JOIN hospitals h ON h.org=eh.org AND h.id=eh.hospital '
            'LEFT JOIN hospital_departments d ON d.org=eh.org AND '
            'd.id=eh.hospital_department WHERE eh.org=?', (u['org'],))
            if allowed is None or r['hospital'] in allowed]
        if p in ('manager', 'supervisor'):
            import role_scope
            scope = role_scope.scope_employee_ids(c, u)
            if scope is not None:
                links = [x for x in links if x['employee'] in scope]
    elif u['employee'] is not None:
        links = [dict(r) for r in c.execute(
            'SELECT eh.employee,eh.hospital,eh.hospital_department,eh.since,'
            'h.name AS hospital_name,h.code AS hospital_code,'
            'd.name AS hospital_department_name FROM employee_hospital eh '
            'JOIN hospitals h ON h.org=eh.org AND h.id=eh.hospital '
            'LEFT JOIN hospital_departments d ON d.org=eh.org AND '
            'd.id=eh.hospital_department WHERE eh.org=? AND eh.employee=?',
            (u['org'], u['employee']))]
    transfers = []
    if p in MANAGE_ROLES or p in ('finance', 'payroll', 'manager',
                                  'supervisor'):
        transfers = [dict(r) for r in c.execute(
            'SELECT t.id,t.employee,e.name,t.from_hospital,t.to_hospital,'
            'hf.name AS from_name,ht.name AS to_name,t.effective_date,'
            't.reason,t.created_at FROM hospital_transfers t JOIN '
            'employees e ON e.org=t.org AND e.id=t.employee LEFT JOIN '
            'hospitals hf ON hf.org=t.org AND hf.id=t.from_hospital '
            'LEFT JOIN hospitals ht ON ht.org=t.org AND ht.id=t.to_hospital '
            'WHERE t.org=? ORDER BY t.id DESC LIMIT 500', (u['org'],))
            if allowed is None or r['to_hospital'] in allowed]
    return {'hospitals': hospitals, 'employee_hospital': links,
            'hospital_transfers': transfers,
            'hospital_can_manage': p in MANAGE_ROLES,
            'hospital_scope_all': allowed is None}


def detail(c, u, d):
    row = require_visible(c, u, (d or {}).get('id'))
    result = _summary(c, u, row)
    p = _persona(c, u)
    employees = [dict(r) for r in c.execute(
        'SELECT e.id,e.number,e.name,e.department,e.active,'
        'd.name AS hospital_department_name FROM employee_hospital eh '
        'JOIN employees e ON e.org=eh.org AND e.id=eh.employee LEFT JOIN '
        'hospital_departments d ON d.org=eh.org AND '
        'd.id=eh.hospital_department WHERE eh.org=? AND eh.hospital=? '
        'ORDER BY e.name', (u['org'], row['id']))]
    if p == 'employee':
        employees = [e for e in employees if e['id'] == u['employee']]
    elif p in ('manager', 'supervisor'):
        import role_scope
        scope = role_scope.scope_employee_ids(c, u)
        if scope is not None:
            employees = [e for e in employees if e['id'] in scope]
    result['staff'] = employees
    return result


def filter_employees(c, u, d):
    """فلتر مستشفى خادمي لدليل الموظفين/الحضور/الطلبات ضمن النطاق."""
    d = d or {}
    hospital_id = d.get('hospital')
    kind = d.get('kind') or 'employees'
    if kind not in ('employees', 'attendance', 'requests', 'payroll'):
        raise core.Error('نوع الفلتر: اختر موظفين أو حضورًا أو طلبات أو '
                         'رواتب', field='kind')
    if hospital_id in (None, '', 0):
        allowed = visible_ids(c, u)
        if allowed is None:
            marks, args = '', (u['org'],)
            cond = ''
        elif not allowed:
            return {'kind': kind, 'rows': []}
        else:
            marks = ','.join('?' for _ in allowed)
            args = (u['org'], *sorted(allowed))
            cond = f' AND eh.hospital IN ({marks})'
    else:
        row = require_visible(c, u, core.integer_value(
            hospital_id, field='hospital', label='المستشفى'))
        args, cond = (u['org'], row['id']), ' AND eh.hospital=?'
    if kind == 'employees':
        rows = [dict(r) for r in c.execute(
            'SELECT e.id,e.number,e.name,e.department,e.active,'
            'eh.hospital,h.name AS hospital_name FROM employees e JOIN '
            'employee_hospital eh ON eh.org=e.org AND eh.employee=e.id '
            'JOIN hospitals h ON h.org=eh.org AND h.id=eh.hospital '
            f'WHERE e.org=?{cond} ORDER BY e.name', args)]
        p = _persona(c, u)
        if p == 'employee':
            rows = [r for r in rows if r['id'] == u['employee']]
        elif p in ('manager', 'supervisor'):
            import role_scope
            scope = role_scope.scope_employee_ids(c, u)
            if scope is not None:
                rows = [r for r in rows if r['id'] in scope]
    elif kind == 'attendance':
        rows = [dict(r) for r in c.execute(
            'SELECT a.id,a.employee,e.name,a.day,a.arrival,a.departure,'
            'eh.hospital FROM attendance a JOIN employees e ON e.org=a.org '
            'AND e.id=a.employee JOIN employee_hospital eh ON '
            f'eh.org=a.org AND eh.employee=a.employee WHERE a.org=?{cond} '
            'ORDER BY a.day DESC,a.id DESC LIMIT 500', args)]
    elif kind == 'requests':
        rows = [dict(r) for r in c.execute(
            'SELECT r.id,r.employee,e.name,r.start,r.end,r.days,r.status,'
            'eh.hospital FROM requests r JOIN employees e ON e.org=r.org '
            'AND e.id=r.employee JOIN employee_hospital eh ON '
            f'eh.org=r.org AND eh.employee=r.employee WHERE r.org=?{cond} '
            'ORDER BY r.id DESC LIMIT 500', args)]
    else:
        rows = payroll_by_hospital(c, u, d)
        return {'kind': kind, 'rows': rows}
    return {'kind': kind, 'rows': rows}


def payroll_by_hospital(c, u, d=None):
    """مسير واحد مع تجميع حسب المستشفى (آخر مسير أو فترة محددة)."""
    if _persona(c, u) not in ('admin', 'hr_manager', 'finance', 'payroll'):
        raise core.Error('تجميع الرواتب حسب المستشفى للمالية والرواتب '
                         'ومدير الموارد البشرية ومدير النظام فقط')
    period = (d or {}).get('period')
    if period:
        run = c.execute('SELECT id,period,status FROM payroll WHERE org=? '
                        'AND period=?', (u['org'], period)).fetchone()
    else:
        run = c.execute('SELECT id,period,status FROM payroll WHERE org=? '
                        'ORDER BY period DESC,id DESC LIMIT 1',
                        (u['org'],)).fetchone()
    if not run:
        return []
    allowed = visible_ids(c, u)
    rows = [dict(r) for r in c.execute(
        'SELECT h.id AS hospital,h.name AS hospital_name,h.code,'
        'COUNT(l.employee) AS employees,COALESCE(SUM(l.net),0) AS net '
        'FROM hospitals h LEFT JOIN employee_hospital eh ON eh.org=h.org '
        'AND eh.hospital=h.id LEFT JOIN payroll_lines l ON l.org=h.org '
        'AND l.run=? AND l.employee=eh.employee WHERE h.org=? '
        'GROUP BY h.id ORDER BY h.name', (run['id'], u['org']))]
    unassigned = c.execute(
        'SELECT COUNT(l.employee),COALESCE(SUM(l.net),0) FROM '
        'payroll_lines l WHERE l.org=? AND l.run=? AND NOT EXISTS '
        '(SELECT 1 FROM employee_hospital eh WHERE eh.org=l.org AND '
        'eh.employee=l.employee)', (u['org'], run['id'])).fetchone()
    for r in rows:
        r['period'] = run['period']
    if allowed is not None:
        rows = [r for r in rows if r['hospital'] in allowed]
    elif unassigned[0]:
        rows.append({'hospital': None, 'hospital_name': 'بدون مستشفى',
                     'code': '', 'employees': unassigned[0],
                     'net': unassigned[1], 'period': run['period']})
    return rows


def by_name_or_code(c, org, value):
    value = str(value or '').strip()
    if not value:
        return None
    return c.execute('SELECT * FROM hospitals WHERE org=? AND '
                     '(name=? OR code=?)', (org, value, value.upper())) \
        .fetchone()

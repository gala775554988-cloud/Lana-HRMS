"""Full employee file (schema v60): sectioned details like a modern HR file.

Non-sensitive fields live as JSON in ``employee_details.details``; identity,
passport and IBAN numbers are AES-256-GCM sealed via ``data_crypto`` (same
envelope as ``private_employee_fields``, which is kept in sync for identity /
passport / nationality so older features keep working). The table carries
``org`` so ``postgres_rls.classify`` gives it the tenant policy automatically.

Money crosses the API in Saudi riyals and is stored as integer halalas on
``employees.base`` / ``employees.allowance`` (server-side conversion).
"""
import datetime as dt
import hashlib
import hmac
import json
import re
import base64
import binascii
from decimal import Decimal, InvalidOperation

import core
import data_crypto
import scale_services
import validation

SCHEMA = '''
CREATE TABLE IF NOT EXISTS employee_details(org INTEGER NOT NULL,employee INTEGER NOT NULL,details TEXT NOT NULL DEFAULT '{}',identity_cipher BLOB,identity_hmac TEXT,passport_cipher BLOB,iban_cipher BLOB,updated_by INTEGER NOT NULL REFERENCES users(id),updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,employee),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE INDEX IF NOT EXISTS employee_details_identity ON employee_details(org,identity_hmac);
'''

# Non-sensitive JSON keys, grouped by file section.
SECTIONS = {
    'personal': ('name_en', 'gender', 'marital_status', 'religion',
                 'birth_date', 'work_email', 'personal_email', 'mobile',
                 'nationality'),
    # بطلب المالك: لا مكان إصدار ولا تاريخ إصدار للهوية/الإقامة في
    # النموذج أو العرض (القيم القديمة لا تُقرأ)، ويبقى تاريخ الانتهاء
    # لتنبيهات انتهاء الإقامة.
    'identity': ('id_type', 'id_expiry_date'),
    'passport': ('passport_issue_place', 'passport_issue_date',
                 'passport_expiry_date'),
    'address': ('national_address', 'city'),
    'emergency': ('emergency_name', 'emergency_relation',
                  'emergency_address', 'emergency_mobile'),
    'job': ('join_date', 'job_title', 'job_type', 'branch', 'unit',
            'grade', 'manager_id'),
    'contract': ('contract_type', 'contract_duration_months',
                 'probation_months', 'contract_qiwa_documented'),
    'health': ('scfhs_license_expiry', 'bls_expiry', 'acls_expiry',
               'gosi_new_system'),
    'salary': ('housing_sar', 'transport_sar', 'other_allowance_sar',
               'social_insurance_cost_sar', 'fees_sar'),
    'bank': ('bank_name',),
    'insurance': ('insurance_company', 'insurance_class',
                  'insurance_member_no', 'insurance_expiry'),
    'policies': ('leave_policy', 'attendance_policy'),
}
PLAIN_KEYS = tuple(k for keys in SECTIONS.values() for k in keys)
SENSITIVE_KEYS = ('identity_number', 'passport_number', 'iban')
CHOICES = {
    'gender': ('male', 'female'),
    'marital_status': ('single', 'married', 'divorced', 'widowed'),
    'id_type': ('national', 'residency'),
    'job_type': ('full_time', 'part_time', 'contract', 'temporary'),
    'contract_type': ('fixed', 'unlimited'),
    'contract_qiwa_documented': ('yes', 'no'),
    'gosi_new_system': ('yes', 'no'),
    'role': ('employee', 'supervisor', 'manager', 'hr', 'hr_manager',
             'finance',
             'payroll', 'admin'),
}
DATE_KEYS = ('birth_date', 'id_expiry_date', 'passport_issue_date',
             'passport_expiry_date', 'join_date',
             'insurance_expiry', 'scfhs_license_expiry',
             'bls_expiry', 'acls_expiry')
EMAIL_KEYS = ('work_email', 'personal_email')
MOBILE_KEYS = ('mobile', 'emergency_mobile')
INT_RANGES = {'contract_duration_months': (1, 600),
              'probation_months': (0, 12)}
EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
MOBILE_RE = re.compile(r'^\+?[0-9]{9,15}$')


FIELD_LABELS = {
    'name_ar': 'الاسم بالعربية', 'name_en': 'الاسم بالإنجليزية',
    'identity_number': 'رقم الهوية/الإقامة', 'passport_number': 'رقم الجواز',
    'iban': 'الآيبان', 'work_email': 'بريد العمل',
    'personal_email': 'البريد الشخصي', 'mobile': 'رقم الجوال',
    'emergency_mobile': 'جوال الطوارئ', 'birth_date': 'تاريخ الميلاد',
    'id_expiry_date': 'انتهاء الهوية/الإقامة',
    'passport_issue_date': 'إصدار الجواز',
    'passport_expiry_date': 'انتهاء الجواز', 'join_date': 'تاريخ المباشرة',
    'insurance_expiry': 'انتهاء التأمين', 'role': 'الدور',
    'contract_qiwa_documented': 'توثيق العقد في قوى',
    'scfhs_license_expiry': 'انتهاء الرخصة المهنية (هيئة التخصصات الصحية)',
    'bls_expiry': 'انتهاء اعتماد BLS', 'acls_expiry': 'انتهاء اعتماد ACLS',
    'gosi_new_system': 'مشترك تأمينات جديد أول مرة من 3 يوليو 2024 (نظام 1445)',
    'manager_id': 'المدير المباشر',
    'opening_balance_days': 'رصيد الإجازة الافتتاحي',
    'contract_duration_months': 'مدة العقد بالأشهر',
    'probation_months': 'أشهر التجربة', 'base_sar': 'الراتب الأساسي',
    'allowance_sar': 'البدلات', 'housing_sar': 'بدل السكن',
    'transport_sar': 'بدل النقل', 'other_allowance_sar': 'بدلات أخرى',
    'social_insurance_cost_sar': 'تكلفة التأمينات', 'fees_sar': 'الرسوم',
}
def _label(key):
    return FIELD_LABELS.get(key, key)

def _text(d, key, limit=200):
    value = d.get(key, '')
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise core.Error(f'{_label(key)}: أدخل نصًا صحيحًا', field=key)
    if len(value.strip()) > limit:
        raise core.Error(
            f'{_label(key)}: الحد الأقصى {limit} حرفًا '
            f'(أدخلت {len(value.strip())})', field=key)
    return value.strip()


def _date(value, key):
    if not value:
        return None
    parsed = core.date_value(value, key, _label(key))
    if not 1900 <= parsed.year <= 2100:
        raise core.Error(f'{_label(key)}: أدخل تاريخًا صحيحًا بين 1900 و2100', field=key)
    return parsed


def riyals_to_halalas(value, key):
    """SAR amount (number or numeric string) -> integer halalas."""
    if value is None or value == '':
        return 0
    if isinstance(value, bool):
        raise core.Error(f'{_label(key)}: أدخل مبلغًا صحيحًا بالريال بين 0 و100,000,000',field=key)
    try:
        amount = Decimal(core.normalize_digits(str(value)).strip())
    except InvalidOperation:
        raise core.Error(f'{_label(key)}: أدخل مبلغًا صحيحًا بالريال بين 0 و100,000,000',field=key)
    if not amount.is_finite() or amount < 0 or amount > 100_000_000:
        raise core.Error(f'{_label(key)}: أدخل مبلغًا صحيحًا بالريال بين 0 و100,000,000',field=key)
    halalas = (amount * 100).quantize(Decimal('1'))
    if amount * 100 != halalas:
        raise core.Error(f'{_label(key)}: بدقة هللة واحدة كحد أقصى (خانتان عشريتان)',field=key)
    return int(halalas)


def _clean(c, u, d, *, employee_id=None):
    """Validate a full-file payload; return (plain, sensitive, money, meta)."""
    d = validation.payload(d)
    plain = {}
    for key in PLAIN_KEYS:
        if key in ('manager_id', 'housing_sar', 'transport_sar',
                   'other_allowance_sar', 'social_insurance_cost_sar',
                   'fees_sar') or key in INT_RANGES:
            continue
        value = _text(d, key, 500 if key in
                      ('national_address', 'emergency_address',
                       'leave_policy', 'attendance_policy') else 200)
        if key in CHOICES and value and value not in CHOICES[key]:
            raise core.Error(f'{_label(key)}: اختر قيمة صحيحة من القائمة', field=key)
        if key in EMAIL_KEYS and value and not EMAIL_RE.match(value):
            raise core.Error(f'{_label(key)}: أدخل بريدًا إلكترونيًا صحيحًا (name@example.com)', field=key)
        if key in MOBILE_KEYS and value:
            value = value.replace(' ', '').replace('-', '')
            if not MOBILE_RE.match(value):
                raise core.Error(f'{_label(key)}: أدخل رقم جوال صحيحًا من 9 إلى 15 رقمًا', field=key)
        plain[key] = value
    dates = {k: _date(plain[k], k) for k in DATE_KEYS}
    if dates['birth_date'] and dates['birth_date'] >= dt.date.today():
        raise core.Error('تاريخ الميلاد: يجب أن يكون في الماضي', field='birth_date')
    for issue, expiry in (('passport_issue_date', 'passport_expiry_date'),):
        if dates[issue] and dates[expiry] and dates[expiry] <= dates[issue]:
            raise core.Error('انتهاء الجواز: يجب أن يكون بعد تاريخ إصدار الجواز', field='passport_expiry_date')
    for key, (low, high) in INT_RANGES.items():
        raw = d.get(key)
        if raw in (None, ''):
            plain[key] = None
            continue
        if isinstance(raw, str) and raw.strip().isdigit():
            raw = int(raw.strip())
        if type(raw) is not int or not low <= raw <= high:
            raise core.Error(f'{_label(key)}: قيمة بين {low} و{high}', field=key)
        plain[key] = raw
    manager = d.get('manager_id')
    if manager in (None, '', 0):
        plain['manager_id'] = None
    else:
        if isinstance(manager, str) and manager.strip().isdigit():
            manager = int(manager.strip())
        if type(manager) is not int or manager == employee_id:
            raise core.Error('المدير المباشر: اختر مديرًا آخر غير الموظف نفسه', field='manager_id')
        if not c.execute('SELECT 1 FROM employees WHERE org=? AND id=? '
                         'AND active=1', (u['org'], manager)).fetchone():
            raise core.Error('المدير المباشر: اختر موظفًا نشطًا موجودًا', field='manager_id')
        plain['manager_id'] = manager
    sensitive = {}
    identity = _text(d, 'identity_number', 20).replace(' ', '')
    if identity:
        if not re.fullmatch(r'[0-9]{10}', identity):
            raise core.Error('رقم الهوية/الإقامة: يجب أن يكون 10 أرقام', field='identity_number')
        sensitive['identity_number'] = identity
    passport = _text(d, 'passport_number', 30).replace(' ', '').upper()
    if passport:
        if not re.fullmatch(r'[A-Z0-9]{5,20}', passport):
            raise core.Error('رقم الجواز: من 5 إلى 20 حرفًا/رقمًا إنجليزيًا', field='passport_number')
        sensitive['passport_number'] = passport
    iban = _text(d, 'iban', 40)
    if iban:
        import banking
        sensitive['iban'] = banking.normalize(iban)
    base = riyals_to_halalas(d.get('base_sar'), 'base_sar')
    breakdown = {k: riyals_to_halalas(d.get(k), k)
                 for k in ('housing_sar', 'transport_sar',
                           'other_allowance_sar')}
    if any(breakdown.values()):
        allowance = sum(breakdown.values())
    else:
        allowance = riyals_to_halalas(d.get('allowance_sar'),
                                      'allowance_sar')
    for key, halalas in breakdown.items():
        plain[key] = halalas / 100
    plain['social_insurance_cost_sar'] = riyals_to_halalas(
        d.get('social_insurance_cost_sar'),
        'social_insurance_cost_sar') / 100
    # «رسوم شهرية أخرى» مخفية من الواجهة بطلب المالك، لكن قيمتها القديمة
    # تبقى في قاعدة البيانات: غيابها من حمولة التعديل لا يصفّرها.
    if 'fees_sar' in d:
        plain['fees_sar'] = riyals_to_halalas(d.get('fees_sar'),
                                              'fees_sar') / 100
    elif employee_id is not None:
        stored = c.execute(
            'SELECT details FROM employee_details WHERE org=? AND '
            'employee=?', (u['org'], employee_id)).fetchone()
        kept = 0
        if stored:
            try:
                kept = json.loads(stored[0] or '{}').get('fees_sar') or 0
            except ValueError:
                kept = 0
        plain['fees_sar'] = float(kept) if isinstance(
            kept, (int, float)) and not isinstance(kept, bool) else 0
    else:
        plain['fees_sar'] = 0
    role = _text(d, 'role', 20) or 'employee'
    if role not in CHOICES['role']:
        raise core.Error('الدور: اختر دورًا صحيحًا من القائمة', field='role')
    balance = d.get('opening_balance_days', d.get('balance'))
    if balance in (None, ''):
        balance = None
    else:
        if isinstance(balance, str) and balance.strip().isdigit():
            balance = int(balance.strip())
        if type(balance) is not int or not 0 <= balance <= 365:
            raise core.Error('رصيد الإجازة الافتتاحي: بين 0 و365 يومًا', field='opening_balance_days')
    photo = d.get('photo')
    if photo:
        # The browser resizes any size to <=512px JPEG (dropping EXIF), but
        # the server re-validates: byte/dimension/pixel caps plus metadata
        # stripping (EXIF/XMP/text) via scale_services, no Pillow needed.
        if not isinstance(photo, str) or len(photo) > 450000:
            raise core.Error('صيغة الصورة غير مدعومة؛ استخدم PNG أو JPG أو WebP')
        m = re.fullmatch(r'data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/=]+)', photo)
        if not m:
            raise core.Error('صيغة الصورة غير مدعومة؛ استخدم PNG أو JPG أو WebP')
        try:
            raw = base64.b64decode(m.group(2), validate=True)
            raw = scale_services.sanitize_photo(m.group(1), raw)
        except (ValueError, binascii.Error):
            raise core.Error('صيغة الصورة غير مدعومة؛ استخدم PNG أو JPG أو WebP')
        photo = ('data:image/' + m.group(1) + ';base64,'
                 + base64.b64encode(raw).decode())
    elif d.get('remove_photo') is True:
        photo = ''
    else:
        photo = None  # keep stored
    meta = {'role': role, 'balance': balance, 'photo': photo}
    return plain, sensitive, (base, allowance), meta


def _identity_hmac(identity):
    active, keys = data_crypto.keyring()
    return hmac.new(keys[active],
                    b'madar-identity:' + identity.encode(),
                    hashlib.sha256).hexdigest()


def _check_identity_unique(c, u, identity, employee_id=None):
    digest = _identity_hmac(identity)
    row = c.execute('SELECT employee FROM employee_details WHERE org=? '
                    'AND identity_hmac=?', (u['org'], digest)).fetchone()
    if row and row[0] != employee_id:
        raise core.Error('رقم الهوية/الإقامة مسجل لموظف آخر في المنشأة')
    # Legacy rows imported before v60 live only in private_employee_fields.
    for kind in ('national_id', 'residency_id'):
        for r in c.execute('SELECT employee,cipher FROM '
                           'private_employee_fields WHERE org=? AND kind=?',
                           (u['org'], kind)):
            if r[0] == employee_id:
                continue
            value = data_crypto.open_envelope(
                r[1], f'private/{u["org"]}/{r[0]}/{kind}',
                required=True).decode()
            if hmac.compare_digest(value.strip(), identity):
                raise core.Error(
                    'رقم الهوية/الإقامة مسجل لموظف آخر في المنشأة')
    return digest


def _seal(value, org, employee, kind):
    return data_crypto.seal(value.encode(),
                            f'employee-details/{org}/{employee}/{kind}',
                            required=True)


def _open(blob, org, employee, kind):
    if not blob:
        return ''
    return data_crypto.open_envelope(
        bytes(blob), f'employee-details/{org}/{employee}/{kind}',
        required=True).decode()


def _private_get(c, org, employee, kind):
    row = c.execute('SELECT cipher FROM private_employee_fields WHERE org=? '
                    'AND employee=? AND kind=?',
                    (org, employee, kind)).fetchone()
    if not row:
        return ''
    return data_crypto.open_envelope(
        bytes(row[0]), f'private/{org}/{employee}/{kind}',
        required=True).decode()


def _private_set(c, u, employee, kind, value):
    blob = data_crypto.seal(value.encode(),
                            f'private/{u["org"]}/{employee}/{kind}',
                            required=True)
    c.execute('INSERT INTO private_employee_fields VALUES (?,?,?,?,?) '
              'ON CONFLICT(org,employee,kind) DO UPDATE SET '
              'cipher=excluded.cipher,updated_by=excluded.updated_by',
              (u['org'], employee, kind, blob, u['id']))


def _save_details(c, u, employee, plain, sensitive, digest, photo=None):
    """Upsert details; empty sensitive input keeps the stored value."""
    existing = c.execute('SELECT * FROM employee_details WHERE org=? AND '
                         'employee=?', (u['org'], employee)).fetchone()
    ciphers = {}
    for key, column in (('identity_number', 'identity_cipher'),
                        ('passport_number', 'passport_cipher'),
                        ('iban', 'iban_cipher')):
        if key in sensitive:
            ciphers[column] = _seal(sensitive[key], u['org'], employee, key)
        elif existing is not None:
            ciphers[column] = existing[column]
        else:
            ciphers[column] = None
    if 'identity_number' not in sensitive and existing is not None:
        digest = existing['identity_hmac']
    if photo is None and existing is not None:
        try:
            kept = json.loads(existing['details'] or '{}').get('photo')
        except ValueError:
            kept = None
        if kept:
            plain['photo'] = kept
    elif photo:
        plain['photo'] = photo
    c.execute(
        'INSERT INTO employee_details(org,employee,details,identity_cipher,'
        'identity_hmac,passport_cipher,iban_cipher,updated_by,updated_at) '
        'VALUES (?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP) '
        'ON CONFLICT(org,employee) DO UPDATE SET details=excluded.details,'
        'identity_cipher=excluded.identity_cipher,'
        'identity_hmac=excluded.identity_hmac,'
        'passport_cipher=excluded.passport_cipher,'
        'iban_cipher=excluded.iban_cipher,updated_by=excluded.updated_by,'
        'updated_at=CURRENT_TIMESTAMP',
        (u['org'], employee, json.dumps(plain, ensure_ascii=False),
         ciphers['identity_cipher'], digest, ciphers['passport_cipher'],
         ciphers['iban_cipher'], u['id']))
    if 'identity_number' in sensitive:
        _private_set(c, u, employee, 'national_id',
                     sensitive['identity_number'])
    if 'passport_number' in sensitive:
        _private_set(c, u, employee, 'passport',
                     sensitive['passport_number'])
    if plain.get('nationality'):
        _private_set(c, u, employee, 'nationality', plain['nationality'])


def _sync_contract(c, u, employee, number, plain):
    kind = plain.get('contract_type')
    start = plain.get('join_date')
    if not kind or not start:
        return
    end = None
    if kind == 'fixed' and plain.get('contract_duration_months'):
        begin = dt.date.fromisoformat(start)
        months = plain['contract_duration_months']
        year = begin.year + (begin.month - 1 + months) // 12
        month = (begin.month - 1 + months) % 12 + 1
        day = min(begin.day, [31, 29 if year % 4 == 0 and
                              (year % 100 != 0 or year % 400 == 0) else 28,
                              31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
        end = (dt.date(year, month, day) - dt.timedelta(days=1)).isoformat()
    reference = f'EMP-{number}'
    row = c.execute('SELECT id FROM contracts WHERE org=? AND reference=?',
                    (u['org'], reference)).fetchone()
    if row:
        c.execute('UPDATE contracts SET kind=?,start=?,end=? WHERE org=? '
                  'AND id=?', (kind, start, end, u['org'], row[0]))
    elif not c.execute('SELECT 1 FROM contracts WHERE org=? AND employee=? '
                       'AND start<=? AND (end IS NULL OR end>=?)',
                       (u['org'], employee, end or '9999-12-31',
                        start)).fetchone():
        c.execute('INSERT INTO contracts(org,employee,kind,start,end,'
                  'reference) VALUES (?,?,?,?,?,?)',
                  (u['org'], employee, kind, start, end, reference))


def _ensure_account(c, u, employee, number, identity, role):
    """Login account: username = identity number; first password is a
    random per-account activation code (admin reveals it inside the
    system), never the identity itself, with forced change on login."""
    if not identity:
        identity = __import__('activation').identity_of(c, u['org'], employee)
    if not identity:
        return None
    existing = c.execute('SELECT * FROM users WHERE org=? AND employee=?',
                         (u['org'], employee)).fetchone()
    if existing:
        if existing['username'] != identity:
            clash = c.execute(
                'SELECT 1 FROM users WHERE username=? AND id<>?',
                (identity, existing['id'])).fetchone()
            if clash:
                raise core.Error('رقم الهوية مستخدم لحساب آخر')
            c.execute('UPDATE users SET username=? WHERE id=?',
                      (identity, existing['id']))
            c.execute('DELETE FROM sessions WHERE user_id=?',
                      (existing['id'],))
        return None
    if c.execute('SELECT 1 FROM users WHERE username=?',
                 (identity,)).fetchone():
        raise core.Error('رقم الهوية مستخدم لحساب آخر')
    import saas
    saas.check_limit(c, u, 'users')
    import activation
    import role_scope
    import secrets as _secrets
    uid = c.execute(
        'INSERT INTO users(org,username,password,role,employee,'
        'must_change_password,system_role) VALUES (?,?,?,?,?,1,?)',
        (u['org'], identity,
         core.password_hash(_secrets.token_urlsafe(24)),
         role_scope.BASE_ROLE[role], employee, role)).lastrowid
    core.audit(c, u, 'user.created', {'id': uid, 'role': role,
                                      'source': 'employee_file'})
    activation.issue(c, u, c.execute(
        'SELECT * FROM users WHERE id=?', (uid,)).fetchone())
    return uid


def create(c, u, d, _bulk=False):
    # Bulk import already checked admin/HR + salary/role separation.
    if not _bulk:
        core.require(u, 'admin')
    plain, sensitive, (base, allowance), meta = _clean(c, u, d)
    name = _text(d, 'name_ar', 150) or _text(d, 'name', 150)
    department = _text(d, 'department', 150)
    if not name or not department:
        raise core.Error('الاسم والقسم مطلوبان')
    digest = None
    if 'identity_number' in sensitive:
        digest = _check_identity_unique(c, u, sensitive['identity_number'])
    import saas
    saas.check_limit(c, u, 'employees')
    rows = c.execute('SELECT number FROM employees WHERE org=?',
                     (u['org'],)).fetchall()
    seq = max([int(m.group(1)) for r in rows
               if (m := re.search(r'(\d+)$', str(r[0])))] + [0]) + 1
    number = _text(d, 'number', 50) or f'{seq:04d}'
    if c.execute('SELECT 1 FROM employees WHERE org=? AND number=?',
                 (u['org'], number)).fetchone():
        raise core.Error('الرقم الوظيفي مسجل لموظف آخر', field='number')
    employee = c.execute(
        'INSERT INTO employees(org,number,name,department,base,allowance) '
        'VALUES (?,?,?,?,?,?)',
        (u['org'], number, name, department, base, allowance)).lastrowid
    balance = meta['balance']
    if balance is None:
        import organizations
        balance = organizations.settings(c, u)['opening_balance']
    c.execute('INSERT INTO balances VALUES (?,?,?)',
              (u['org'], employee, balance))
    _save_details(c, u, employee, plain, sensitive, digest, meta.get('photo'))
    _sync_contract(c, u, employee, number, plain)
    account = _ensure_account(c, u, employee, number,
                              sensitive.get('identity_number', ''),
                              meta['role'])
    core.audit(c, u, 'employee.created',
               {'id': employee, 'number': number, 'full_file': True,
                'account': bool(account)})
    return {'id': employee, 'number': number, 'account_created': bool(account)}


def update(c, u, d):
    core.require(u, 'admin', 'hr')
    employee_id = validation.identifier(validation.payload(d))
    row = c.execute('SELECT * FROM employees WHERE org=? AND id=?',
                    (u['org'], employee_id)).fetchone()
    if not row:
        raise core.Error('الموظف غير موجود')
    plain, sensitive, (base, allowance), meta = _clean(
        c, u, d, employee_id=employee_id)
    name = _text(d, 'name_ar', 150) or _text(d, 'name', 150) or row['name']
    department = _text(d, 'department', 150) or row['department']
    digest = None
    if 'identity_number' in sensitive:
        digest = _check_identity_unique(c, u, sensitive['identity_number'],
                                        employee_id)
    # Salary fields absent from the payload keep the stored amounts.
    # Ordinary HR edits the file but never the salary: only admin and
    # hr_manager may change base/allowance (separation of duties).
    import role_scope
    if role_scope.persona(c, u) not in ('admin', 'hr_manager'):
        base = row['base']
        allowance = row['allowance']
    elif 'base_sar' not in d:
        base = row['base']
    if role_scope.persona(c, u) in ('admin', 'hr_manager') and \
            not any(k in d for k in ('allowance_sar', 'housing_sar',
                                     'transport_sar',
                                     'other_allowance_sar')):
        allowance = row['allowance']
    c.execute('UPDATE employees SET name=?,department=?,base=?,allowance=? '
              'WHERE org=? AND id=?',
              (name, department, base, allowance, u['org'], employee_id))
    if meta['balance'] is not None:
        c.execute('INSERT INTO balances VALUES (?,?,?) '
                  'ON CONFLICT(org,employee) DO UPDATE SET '
                  'days=excluded.days',
                  (u['org'], employee_id, meta['balance']))
    _save_details(c, u, employee_id, plain, sensitive, digest, meta.get('photo'))
    _sync_contract(c, u, employee_id, row['number'], plain)
    account = _ensure_account(c, u, employee_id, row['number'],
                              sensitive.get('identity_number', ''),
                              meta['role'] if u['role'] == 'admin'
                              else 'employee')
    if 'role' in d:
        # Only the system admin changes roles; HR edits keep the role.
        if u['role'] != 'admin':
            pass  # HR edits keep the role; only admin changes it.
        else:
            target = c.execute(
                'SELECT * FROM users WHERE org=? AND employee=?',
                (u['org'], employee_id)).fetchone()
            if target:
                import role_scope
                role_scope.apply_role(c, u, target, meta['role'])
    core.audit(c, u, 'employee.updated', {'id': employee_id})
    return {'id': employee_id, 'number': row['number'],
            'account_created': bool(account)}


def _mask(value):
    return ('••••' + value[-4:]) if value else ''


def _effective_role(c, u, account, employee_id):
    if not account:
        return 'employee'
    import role_scope
    fake = {'role': account['role'],
            'system_role': account['system_role'],
            'employee': employee_id, 'org': u['org']}
    return role_scope.persona(c, fake)


# Personal fields hidden from readers who only need the financial view
# (finance / payroll of someone else's file): contact, address, emergency
# contact, birth date, religion and nationality. Salary components, bank
# name and the masked IBAN stay visible to finance/payroll.
PERSONAL_KEYS = ('mobile', 'work_email', 'personal_email',
                 'national_address', 'city', 'emergency_name',
                 'emergency_relation', 'emergency_address',
                 'emergency_mobile', 'birth_date', 'religion',
                 'nationality')


def read(c, u, d):
    """Full file. Sensitive numbers in full only for admin/HR (hr_manager
    shares the hr base role); the employee and their supervision chain
    see them masked to the last 4. Finance/payroll reading someone
    else's file get the financial view only: PERSONAL_KEYS are blanked,
    salary/bank data and the masked IBAN remain."""
    employee_id = validation.identifier(validation.payload(d))
    row = c.execute('SELECT * FROM employees WHERE org=? AND id=?',
                    (u['org'], employee_id)).fetchone()
    if not row:
        raise core.Error('الموظف غير موجود')
    full = u['role'] in ('admin', 'hr')
    own = u['employee'] == employee_id
    import role_scope
    scope = role_scope.scope_employee_ids(c, u, permission=('employees.view','accounts.manage'))
    manager = scope is not None and employee_id in scope and not own
    if not (full or own or manager or u['role'] == 'finance'):
        raise core.Error('الملف غير متاح ضمن صلاحيات الحساب')
    stored = c.execute('SELECT * FROM employee_details WHERE org=? AND '
                       'employee=?', (u['org'], employee_id)).fetchone()
    plain = {}
    if stored:
        try:
            plain = json.loads(stored['details'] or '{}')
        except ValueError:
            plain = {}
    sensitive = {'identity_number': '', 'passport_number': '', 'iban': ''}
    if stored:
        for key, column in (('identity_number', 'identity_cipher'),
                            ('passport_number', 'passport_cipher'),
                            ('iban', 'iban_cipher')):
            sensitive[key] = _open(stored[column], u['org'], employee_id, key)
    if not sensitive['identity_number']:
        sensitive['identity_number'] = (
            _private_get(c, u['org'], employee_id, 'national_id')
            or _private_get(c, u['org'], employee_id, 'residency_id'))
    if not sensitive['passport_number']:
        sensitive['passport_number'] = _private_get(
            c, u['org'], employee_id, 'passport')
    if not plain.get('nationality'):
        plain['nationality'] = _private_get(c, u['org'], employee_id,
                                            'nationality')
    if not full:
        sensitive = {k: _mask(v) for k, v in sensitive.items()}
    balance = c.execute('SELECT days FROM balances WHERE org=? AND '
                        'employee=?', (u['org'], employee_id)).fetchone()
    account = c.execute('SELECT id,username,role,system_role FROM users '
                        'WHERE org=? AND employee=?',
                        (u['org'], employee_id)).fetchone()
    account_id = account['id'] if account else None
    manager_name = ''
    if plain.get('manager_id'):
        found = c.execute('SELECT name FROM employees WHERE org=? AND id=?',
                          (u['org'], plain['manager_id'])).fetchone()
        manager_name = found[0] if found else ''
    details = {k: plain.get(k, '' if k not in INT_RANGES
                         and k != 'manager_id' else None)
               for k in PLAIN_KEYS}
    if not (full or own or manager):
        # Only finance/payroll (base role finance) can reach here for
        # someone else's file; everyone else was refused above.
        for key in PERSONAL_KEYS:
            details[key] = ''
    details.update(sensitive)
    details.update({
        'name_ar': row['name'], 'department': row['department'],
        'base_sar': row['base'] / 100, 'allowance_sar': row['allowance'] / 100,
        'opening_balance_days': balance[0] if balance else None,
        'role': _effective_role(c, u, account, employee_id),
        'username': account['username'] if account else '',
        'manager_name': manager_name,
        'photo': plain.get('photo', ''),
    })
    if not (full or own or manager):
        # username is the identity number itself, so blank it in the
        # financial view too (masked identity_number would be moot).
        # The employee photo is personal data finance/payroll do not need.
        details['username'] = ''
        details['photo'] = ''
    if manager and not full:
        # Supervision chain sees the file for management, never salary:
        # base/allowance/cost and the identity-number username stay hidden.
        details['username'] = ''
        details['base_sar'] = None
        details['allowance_sar'] = None
        for key in ('housing_sar', 'transport_sar', 'other_allowance_sar',
                    'social_insurance_cost_sar', 'fees_sar'):
            if key in details:
                details[key] = None
    # Total monthly employer cost, computed server-side from components.
    components = {
        'base_sar': row['base'] / 100,
        'allowance_sar': row['allowance'] / 100,
        'social_insurance_cost_sar':
            float(details.get('social_insurance_cost_sar') or 0),
        'fees_sar': float(details.get('fees_sar') or 0),
    }
    details['cost_components'] = components
    details['total_cost_sar'] = round(sum(components.values()), 2)
    if manager and not full:
        details['cost_components'] = {k: None for k in components}
        details['total_cost_sar'] = None
    import permissions
    details = permissions.strip_hidden_fields(c, u, details)
    details['grants'] = [
        {'permission': k, 'label': permissions.CATALOG[k][0],
         'scope': v, 'scope_label': permissions.SCOPE_LABELS[v]}
        for k, v in permissions.grants_for(
            c, {'org': u['org'], 'id': account_id}).items()] \
        if account_id else []
    import activation
    account_admin = activation.account_info(c, u, employee_id)
    if full:
        core.audit(c, u, 'employee.file_read', {'employee': employee_id})
    return {'id': row['id'], 'number': row['number'], 'name': row['name'],
            'department': row['department'], 'active': row['active'],
            'can_edit': full, 'sensitive_full': full, 'details': details,
            # Payslip shortcut only for payroll-authorized readers (or the
            # employee themself); the slips themselves stay server-scoped.
            'can_view_payslip': bool(own or u['role'] in ('admin', 'finance')
                or role_scope.persona(c, u) in ('payroll', 'hr_manager')),
            'account': account_admin}


RESIDENCY_BUCKETS = (7, 30, 60, 90)


def residency_bucket(days):
    if days < 0:
        return 'expired'
    for limit in RESIDENCY_BUCKETS:
        if days <= limit:
            return str(limit)
    return 'valid'


def residency_label(days):
    if days < 0:
        return f'منتهية منذ {-days} يوم'
    if days == 0:
        return 'تنتهي اليوم'
    return f'متبقي {days} يوم'


def expiry_map(c, org):
    """employee id -> id_expiry_date (ISO) from stored details JSON."""
    out = {}
    for r in c.execute('SELECT employee,details FROM employee_details '
                       'WHERE org=?', (org,)):
        try:
            plain = json.loads(r[1] or '{}')
        except ValueError:
            continue
        value = plain.get('id_expiry_date')
        if isinstance(value, str) and value:
            out[r[0]] = value
    return out


def residency_alerts(c, u, today=None):
    """Residencies expired or expiring within 90 days, scoped by role:
    admin/hr all, supervisor/manager their subtree, employee own only,
    finance/payroll none (no employee-directory page)."""
    import role_scope
    persona = role_scope.persona(c, u)
    if persona in ('finance', 'payroll'):
        return []
    scope = role_scope.scope_employee_ids(c, u, permission=('employees.view','accounts.manage'))
    today = today or dt.datetime.now(
        dt.timezone(dt.timedelta(hours=3))).date()
    expiries = expiry_map(c, u['org'])
    if not expiries:
        return []
    alerts = []
    for r in c.execute('SELECT id,number,name,department FROM employees '
                       'WHERE org=? AND active=1', (u['org'],)):
        if scope is not None and r[0] not in scope:
            continue
        raw = expiries.get(r[0])
        if not raw:
            continue
        try:
            expiry = dt.date.fromisoformat(raw)
        except ValueError:
            continue
        days = (expiry - today).days
        if days > 90:
            continue
        alerts.append({'employee': r[0], 'number': r[1], 'name': r[2],
                       'department': r[3], 'expiry': raw, 'days': days,
                       'bucket': residency_bucket(days),
                       'label': residency_label(days),
                       'message': f"إقامة {r[2]} ({r[1]}) {residency_label(days)} — الانتهاء {raw}"})
    alerts.sort(key=lambda x: (x['days'], x['name']))
    return alerts


def photo_map(c, org):
    """employee id -> photo data URL (only employees who have one)."""
    out = {}
    for r in c.execute('SELECT employee,details FROM employee_details '
                       'WHERE org=?', (org,)):
        try:
            value = json.loads(r[1] or '{}').get('photo')
        except ValueError:
            continue
        if isinstance(value, str) and value.startswith('data:image/'):
            out[r[0]] = value
    return out

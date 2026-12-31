"""Bulk employee import/export (Excel/CSV), Jisr-style.

Admin/HR upload a template file, preview new/updated/error rows with the
row number, field and reason, then confirm. Existing employees match by
identity number first, then employee number, and are updated in place
(never duplicated); new employees get a login account + activation code
exactly like the single-add form. No passwords are ever read from a file.
Ordinary HR may import/edit files but never salaries or roles (same
separation of duties as employee_details.update).
"""
import base64
import binascii
import csv
import datetime as dt
import io
import json
import re
import zipfile
from xml.etree import ElementTree as ET

import core
import employee_details
import reports

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 2000
NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'

# key, Arabic header, required for a NEW employee, extra accepted headers
COLUMNS = [
    ('name_ar', 'اسم الموظف', True, ('الاسم بالعربية', 'الاسم', 'name')),
    ('number', 'الرقم الوظيفي', False, ('رقم الموظف', 'employee_number')),
    ('identity_number', 'رقم الهوية', False,
     ('رقم الهوية/الإقامة', 'رقم الإقامة', 'الهوية')),
    ('job_title', 'مهنة الموظف', False, ('المسمى الوظيفي',)),
    ('department', 'قسم الموظف', True, ('القسم',)),
    ('transfer_type', 'نوع التحويل', False, ()),
    ('base_sar', 'الراتب الأساسي', False, ('الراتب الأساسي (ريال)',)),
    ('housing_sar', 'بدل السكن', False, ('بدل السكن (ريال)',)),
    ('other_allowance_sar', 'بدلات أخرى', False, ('بدلات أخرى (ريال)',)),
    ('total_sar', 'إجمالي الراتب', False, ()),
    ('iban', 'ايبان الموظف', False, ('الآيبان', 'آيبان الموظف')),
    ('name_en', 'الاسم بالإنجليزية', False, ()),
    ('id_type', 'نوع الهوية', False, ()),
    ('id_expiry_date', 'انتهاء الهوية/الإقامة', False, ('انتهاء الإقامة',)),
    ('gender', 'الجنس', False, ()),
    ('marital_status', 'الحالة الاجتماعية', False, ()),
    ('birth_date', 'تاريخ الميلاد', False, ()),
    ('nationality', 'الجنسية', False, ()),
    ('mobile', 'رقم الجوال', False, ('الجوال',)),
    ('work_email', 'بريد العمل', False, ()),
    ('personal_email', 'البريد الشخصي', False, ()),
    ('city', 'المدينة', False, ()),
    ('national_address', 'العنوان الوطني', False, ('العنوان',)),
    ('emergency_name', 'اسم جهة الطوارئ', False, ()),
    ('emergency_relation', 'صلة القرابة', False, ()),
    ('emergency_mobile', 'جوال الطوارئ', False, ()),
    ('join_date', 'تاريخ المباشرة', False, ('تاريخ التعيين',)),
    ('job_type', 'نوع الدوام', False, ()),
    ('branch', 'الفرع', False, ()),
    ('hospital', 'المستشفى', False, ('hospital_name', 'المنشأة')),
    ('hospital_department', 'قسم المستشفى', False, ()),
    ('unit', 'الوحدة/الإدارة', False, ('الوحدة', 'الإدارة')),
    ('grade', 'الدرجة', False, ()),
    ('manager_number', 'الرقم الوظيفي للمدير المباشر', False,
     ('المدير المباشر',)),
    ('contract_type', 'نوع العقد', False, ()),
    ('contract_duration_months', 'مدة العقد بالأشهر', False, ()),
    ('probation_months', 'أشهر التجربة', False, ()),
    ('transport_sar', 'بدل النقل', False, ('بدل النقل (ريال)',)),
    ('allowance_sar', 'إجمالي البدلات', False, ('البدلات',)),
    ('bank_name', 'البنك', False, ()),
    ('passport_number', 'رقم الجواز', False, ()),
    ('passport_expiry_date', 'انتهاء الجواز', False, ()),
    ('insurance_company', 'شركة التأمين', False, ()),
    ('insurance_class', 'فئة التأمين', False, ()),
    ('insurance_member_no', 'رقم عضوية التأمين', False, ()),
    ('insurance_expiry', 'انتهاء التأمين', False, ()),
    ('leave_policy', 'سياسة الإجازات', False, ()),
    ('attendance_policy', 'سياسة الحضور', False, ()),
    ('opening_balance_days', 'رصيد الإجازة الافتتاحي', False, ()),
    ('role', 'الدور', False, ()),
]
HEADERS = [h for _, h, _, _ in COLUMNS]
KEYS = [k for k, _, _, _ in COLUMNS]
LABELS = {k: h for k, h, _, _ in COLUMNS}
SALARY_KEYS = ('base_sar', 'housing_sar', 'transport_sar',
               'other_allowance_sar', 'allowance_sar')
CHOICE_MAPS = {
    'gender': {'ذكر': 'male', 'أنثى': 'female', 'انثى': 'female'},
    'marital_status': {'أعزب': 'single', 'عزباء': 'single',
                       'متزوج': 'married', 'متزوجة': 'married',
                       'مطلق': 'divorced', 'مطلقة': 'divorced',
                       'أرمل': 'widowed', 'أرملة': 'widowed'},
    'id_type': {'هوية وطنية': 'national', 'وطنية': 'national',
                'إقامة': 'residency', 'اقامة': 'residency'},
    'job_type': {'دوام كامل': 'full_time', 'دوام جزئي': 'part_time',
                 'عقد': 'contract', 'مؤقت': 'temporary'},
    'contract_type': {'محدد المدة': 'fixed', 'غير محدد المدة': 'unlimited',
                      'غير محدد': 'unlimited'},
    'role': {'موظف': 'employee', 'مشرف': 'supervisor', 'مدير': 'manager',
             'موارد بشرية': 'hr', 'مدير موارد بشرية': 'hr_manager',
             'مالية': 'finance', 'مسؤول رواتب': 'payroll',
             'مدير نظام': 'admin'},
}
CHOICE_AR = {k: {v: a for a, v in m.items() if a not in ('انثى', 'اقامة')}
             for k, m in CHOICE_MAPS.items()}
DATE_KEYS = set(employee_details.DATE_KEYS)


def _require(c, u):
    core.require(u, 'admin', 'hr')
    import role_scope
    return role_scope.persona(c, u)


def _norm_header(value):
    text = str(value or '').strip().replace('*', '').replace('ـ', '')
    return re.sub(r'\s+', ' ', text)


_HEADER_KEY = {}
for _key, _header, _req, _aliases in COLUMNS:
    for _name in (_header, _key, *_aliases):
        _HEADER_KEY[_norm_header(_name)] = _key


def _cell_text(value):
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _xlsx_rows(raw):
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        raise core.Error('الملف: ليس ملف Excel صحيحًا (.xlsx) — نزّل القالب '
                         'وعبّئه ثم ارفعه', field='file')
    if sum(i.file_size for i in z.infolist()) > 30 * 1024 * 1024:
        raise core.Error('الملف: حجمه بعد فك الضغط كبير جدًا', field='file')
    names = set(z.namelist())
    shared = []
    if 'xl/sharedStrings.xml' in names:
        root = ET.fromstring(z.read('xl/sharedStrings.xml'))
        for si in root.findall(NS + 'si'):
            shared.append(''.join(t.text or '' for t in si.iter(NS + 't')))
    sheet_name = 'xl/worksheets/sheet1.xml'
    if sheet_name not in names:
        sheets = sorted(n for n in names
                        if n.startswith('xl/worksheets/') and n.endswith('.xml'))
        if not sheets:
            raise core.Error('الملف: لا توجد ورقة بيانات في ملف Excel',
                             field='file')
        sheet_name = sheets[0]
    root = ET.fromstring(z.read(sheet_name))
    rows = []
    for row in root.iter(NS + 'row'):
        cells = {}
        for cell in row.findall(NS + 'c'):
            ref = cell.get('r', '')
            letters = re.match(r'[A-Z]+', ref)
            if not letters:
                continue
            col = 0
            for ch in letters.group(0):
                col = col * 26 + (ord(ch) - 64)
            kind = cell.get('t')
            value_node = cell.find(NS + 'v')
            if kind == 'inlineStr':
                value = ''.join(t.text or ''
                                for t in cell.iter(NS + 't'))
            elif value_node is None or value_node.text is None:
                value = ''
            elif kind == 's':
                try:
                    value = shared[int(value_node.text)]
                except (ValueError, IndexError):
                    value = ''
            elif kind in ('str', 'e'):
                value = value_node.text
            else:
                try:
                    value = float(value_node.text)
                except ValueError:
                    value = value_node.text
            cells[col - 1] = value
        if cells:
            rows.append([cells.get(i, '') for i in range(max(cells) + 1)])
    return rows


def _csv_rows(raw):
    for encoding in ('utf-8-sig', 'cp1256'):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise core.Error('الملف: ترميز CSV غير مقروء — احفظه UTF-8 أو '
                         'استخدم قالب Excel', field='file')
    first = text.splitlines()[0] if text.splitlines() else ''
    delimiter = max((',', ';', '\t'), key=first.count)
    return [row for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def _parse_file(d):
    if not isinstance(d, dict):
        raise core.Error('الملف: اختر ملف Excel أو CSV', field='file')
    filename = str(d.get('filename') or '').strip()
    content = d.get('content')
    if not filename or not isinstance(content, str) or not content:
        raise core.Error('الملف: اختر ملف Excel (.xlsx) أو CSV لرفعه',
                         field='file')
    try:
        raw = base64.b64decode(content, validate=True)
    except (binascii.Error, ValueError):
        raise core.Error('الملف: تعذر قراءة الملف — أعد اختياره',
                         field='file')
    if len(raw) > MAX_BYTES:
        raise core.Error('الملف: الحد الأقصى 2 ميغابايت — قسّم الملف '
                         'إلى دفعات أصغر', field='file')
    lower = filename.lower()
    if lower.endswith('.xlsx'):
        rows = _xlsx_rows(raw)
    elif lower.endswith('.csv'):
        rows = _csv_rows(raw)
    else:
        raise core.Error('الملف: الصيغة غير مدعومة — ارفع Excel (.xlsx) '
                         'أو CSV فقط', field='file')
    rows = [r for r in rows if any(_cell_text(v) for v in r)]
    if not rows:
        raise core.Error('الملف: فارغ — عبّئ القالب بصفوف الموظفين',
                         field='file')
    headers = [_norm_header(v) for v in rows[0]]
    for header in headers:
        if 'كلمة المرور' in header or 'password' in header.lower():
            raise core.Error('الملف: لا تضع كلمات مرور في الملف — الحساب '
                             'يُنشأ برمز تفعيل من النظام', field='file')
    mapping = {}
    unknown = []
    for index, header in enumerate(headers):
        key = _HEADER_KEY.get(header)
        if key and key not in mapping.values():
            mapping[index] = key
        elif header:
            unknown.append(header)
    missing = [LABELS[k] for k, _, req, _ in COLUMNS
               if req and k not in mapping.values()]
    if missing:
        raise core.Error('الملف: أعمدة مطلوبة ناقصة: ' + '، '.join(missing)
                         + ' — استخدم القالب المنزّل من النظام',
                         field='file')
    data_rows = rows[1:]
    if len(data_rows) > MAX_ROWS:
        raise core.Error(f'الملف: الحد الأقصى {MAX_ROWS} صف في الرفعة '
                         'الواحدة — قسّمه إلى دفعات', field='file')
    if not data_rows:
        raise core.Error('الملف: لا توجد صفوف موظفين تحت العناوين',
                         field='file')
    parsed = []
    for offset, row in enumerate(data_rows):
        values = {}
        for index, key in mapping.items():
            value = row[index] if index < len(row) else ''
            if key in DATE_KEYS and isinstance(value, (int, float)) \
                    and 20000 <= value <= 80000:
                value = (dt.date(1899, 12, 30)
                         + dt.timedelta(days=int(value))).isoformat()
            text = _cell_text(value)
            if text in ('-', '—', '–'):
                text = ''
            if text:
                values[key] = core.normalize_digits(text) \
                    if key in ('identity_number', 'number', 'mobile',
                               'emergency_mobile', 'manager_number',
                               'contract_duration_months',
                               'probation_months',
                               'opening_balance_days') + SALARY_KEYS \
                    or key in DATE_KEYS else text
        if values:
            parsed.append((offset + 2, values))
    return filename, parsed, unknown


def _identity_owner(c, org, identity):
    digest = employee_details._identity_hmac(identity)
    row = c.execute('SELECT employee FROM employee_details WHERE org=? '
                    'AND identity_hmac=?', (org, digest)).fetchone()
    if row:
        return row[0]
    for kind in ('national_id', 'residency_id'):
        for r in c.execute('SELECT employee,cipher FROM '
                           'private_employee_fields WHERE org=? AND kind=?',
                           (org, kind)):
            try:
                value = employee_details.data_crypto.open_envelope(
                    r[1], f'private/{org}/{r[0]}/{kind}',
                    required=True).decode()
            except Exception:
                continue
            if value.strip() == identity:
                return r[0]
    account = c.execute('SELECT employee FROM users WHERE org=? AND '
                        'username=? AND employee IS NOT NULL',
                        (org, identity)).fetchone()
    return account[0] if account else None


def _stored_payload(c, u, employee_id):
    """Full current file as a payload, so a bulk update merges instead of
    wiping fields the sheet does not mention."""
    row = c.execute('SELECT * FROM employees WHERE org=? AND id=?',
                    (u['org'], employee_id)).fetchone()
    payload = {'name_ar': row['name'], 'department': row['department'],
               'number': row['number']}
    details = c.execute('SELECT * FROM employee_details WHERE org=? AND '
                        'employee=?', (u['org'], employee_id)).fetchone()
    if details:
        try:
            plain = json.loads(details['details'] or '{}')
        except ValueError:
            plain = {}
        for key in employee_details.PLAIN_KEYS:
            if plain.get(key) not in (None, ''):
                payload[key] = plain[key]
        for key, column in (('identity_number', 'identity_cipher'),
                            ('passport_number', 'passport_cipher'),
                            ('iban', 'iban_cipher')):
            if details[column]:
                payload[key] = employee_details._open(
                    details[column], u['org'], employee_id, key)
    if 'identity_number' not in payload:
        import activation
        identity = activation.identity_of(c, u['org'], employee_id)
        if identity:
            payload['identity_number'] = identity
    balance = c.execute('SELECT days FROM balances WHERE org=? AND '
                        'employee=?', (u['org'], employee_id)).fetchone()
    if balance:
        payload['opening_balance_days'] = balance[0]
    account = c.execute('SELECT system_role,role FROM users WHERE org=? '
                        'AND employee=?', (u['org'], employee_id)).fetchone()
    if account:
        payload['role'] = account['system_role'] or account['role']
    return row, payload


def _classify(c, u, persona, parsed, create_missing=False):
    """Validate every row without writing; return preview entries."""
    file_numbers = {v['number'] for _, v in parsed if v.get('number')}
    seen_identity, seen_number = {}, {}
    entries = []
    for line, values in parsed:
        entry = {'line': line, 'name': values.get('name_ar', ''),
                 'number': values.get('number', ''), 'action': 'error',
                 'errors': []}
        entries.append(entry)
        identity = values.get('identity_number', '').replace(' ', '')
        number = values.get('number', '')
        if identity and identity in seen_identity:
            entry['errors'].append(
                {'field': LABELS['identity_number'],
                 'reason': f'مكرر في الملف مع الصف {seen_identity[identity]}'})
        if number and number in seen_number:
            entry['errors'].append(
                {'field': LABELS['number'],
                 'reason': f'مكرر في الملف مع الصف {seen_number[number]}'})
        if identity:
            seen_identity.setdefault(identity, line)
        if number:
            seen_number.setdefault(number, line)
        by_identity = _identity_owner(c, u['org'], identity) \
            if identity and re.fullmatch(r'[0-9]{10}', identity) else None
        by_number_row = c.execute(
            'SELECT id,active FROM employees WHERE org=? AND number=?',
            (u['org'], number)).fetchone() if number else None
        by_number = by_number_row[0] if by_number_row else None
        if by_identity and by_number and by_identity != by_number:
            entry['errors'].append(
                {'field': LABELS['identity_number'],
                 'reason': 'الهوية لموظف والرقم الوظيفي لموظف آخر — '
                           'صحّح أحدهما'})
            continue
        employee_id = by_identity or by_number
        entry['action'] = 'update' if employee_id else 'create'
        entry['employee_id'] = employee_id
        if employee_id:
            active = c.execute('SELECT active FROM employees WHERE org=? '
                               'AND id=?', (u['org'], employee_id)).fetchone()
            if active and not active[0]:
                entry['errors'].append(
                    {'field': LABELS['number'],
                     'reason': 'الموظف مؤرشف — أعد تفعيله من ملفه أولًا'})
        if persona not in ('admin', 'hr_manager'):
            for key in SALARY_KEYS:
                if values.get(key):
                    entry['errors'].append(
                        {'field': LABELS[key],
                         'reason': 'تعديل الرواتب لمدير النظام/مدير '
                                   'الموارد البشرية فقط'})
                    break
        role = values.get('role', '')
        role_code = CHOICE_MAPS['role'].get(role, role)
        if role and u['role'] != 'admin' and role_code != 'employee':
            entry['errors'].append(
                {'field': LABELS['role'],
                 'reason': 'تعيين الأدوار لمدير النظام فقط'})
        hospital_name = values.get('hospital', '').strip()
        hospital_dept = values.get('hospital_department', '').strip()
        entry['hospital'] = hospital_name
        entry['hospital_department'] = hospital_dept
        if hospital_dept and not hospital_name:
            entry['errors'].append(
                {'field': LABELS['hospital_department'],
                 'reason': 'قسم المستشفى يحتاج اسم المستشفى في العمود المجاور'})
        elif hospital_name:
            import hospitals as _hosp
            found = _hosp.by_name_or_code(c, u['org'], hospital_name)
            if found and found['status'] != 'active':
                entry['errors'].append(
                    {'field': LABELS['hospital'],
                     'reason': f'المستشفى «{found["name"]}» مؤرشف — استعده أو اختر مستشفى نشطًا'})
            elif not found and not create_missing:
                entry['errors'].append(
                    {'field': LABELS['hospital'],
                     'reason': f'المستشفى «{hospital_name}» غير موجود — أنشئه أولًا أو فعّل خيار «إنشاء المستشفى الناقص» صراحة'})
            elif found and hospital_dept and not c.execute(
                    'SELECT 1 FROM hospital_departments WHERE org=? AND hospital=? AND name=? AND status=?',
                    (u['org'], found['id'], hospital_dept, 'active')).fetchone() and not create_missing:
                entry['errors'].append(
                    {'field': LABELS['hospital_department'],
                     'reason': f'القسم «{hospital_dept}» غير موجود في مستشفى «{found["name"]}» — أنشئه أولًا أو فعّل خيار الإنشاء الصريح'})
            elif found:
                allowed = _hosp.visible_ids(c, u)
                if allowed is not None and found['id'] not in allowed:
                    entry['errors'].append(
                        {'field': LABELS['hospital'],
                         'reason': f'المستشفى «{found["name"]}» خارج نطاقك'})
        # Build the exact payload apply() will send, and dry-validate it.
        try:
            payload = _payload(c, u, values, employee_id, file_numbers)
            employee_details._clean(c, u, payload,
                                    employee_id=employee_id)
            if entry['action'] == 'create':
                if not payload.get('name_ar') or not payload.get('department'):
                    raise core.Error('الاسم والقسم مطلوبان لموظف جديد')
                if identity:
                    employee_details._check_identity_unique(c, u, identity)
            entry['payload'] = payload
        except core.Error as exc:
            entry['errors'].append(
                {'field': LABELS.get(getattr(exc, 'field', '') or '',
                                     'الصف'),
                 'reason': str(exc)})
        if entry['errors']:
            entry['action'] = 'error'
    return entries


def _payload(c, u, values, employee_id, file_numbers):
    if employee_id:
        _, payload = _stored_payload(c, u, employee_id)
    else:
        payload = {}
    if not employee_id and values.get('number'):
        payload['number'] = values['number']
    for key, value in values.items():
        if key in ('number', 'manager_number', 'transfer_type',
                   'total_sar', 'hospital', 'hospital_department'):
            continue
        if key in CHOICE_MAPS:
            value = CHOICE_MAPS[key].get(value, value)
        payload[key] = value
    manager_number = values.get('manager_number', '')
    if manager_number:
        manager = c.execute('SELECT id FROM employees WHERE org=? AND '
                            'number=? AND active=1',
                            (u['org'], manager_number)).fetchone()
        if manager:
            payload['manager_id'] = manager[0]
        elif manager_number in file_numbers:
            payload.pop('manager_id', None)
            payload['_manager_number'] = manager_number
        else:
            raise core.Error(
                f'المدير المباشر: لا يوجد موظف نشط برقم {manager_number}',
                field='manager_number')
    return payload


def preview(c, u, d):
    persona = _require(c, u)
    filename, parsed, unknown = _parse_file(d)
    entries = _classify(c, u, persona, parsed,
                        create_missing=bool(d.get('create_missing_hospitals')))
    counts = {k: sum(1 for e in entries if e['action'] == k)
              for k in ('create', 'update', 'error')}
    core.audit(c, u, 'employees.import.preview',
               {'file': filename, 'rows': len(entries), **counts})
    return {'filename': filename, 'counts': counts, 'unknown_columns': unknown,
            'rows': [{'line': e['line'], 'name': e['name'],
                      'number': e['number'], 'action': e['action'],
                      'hospital': e.get('hospital', ''),
                      'hospital_department': e.get('hospital_department', ''),
                      'errors': e['errors']} for e in entries]}


def apply(c, u, d):
    persona = _require(c, u)
    filename, parsed, _unknown = _parse_file(d)
    create_missing = bool(d.get('create_missing_hospitals'))
    entries = _classify(c, u, persona, parsed, create_missing=create_missing)
    created, updated, failed = [], [], []
    pending_managers = []
    for entry in entries:
        if entry['action'] == 'error':
            failed.append({'line': entry['line'], 'name': entry['name'],
                           'errors': entry['errors']})
            continue
        payload = dict(entry['payload'])
        manager_number = payload.pop('_manager_number', None)
        c.execute('SAVEPOINT employee_import_row')
        try:
            if entry['action'] == 'create':
                result = employee_details.create(
                    c, u, payload, _bulk=True)
                created.append({'line': entry['line'], 'id': result['id'],
                                'number': result['number'],
                                'name': entry['name'],
                                'account_created':
                                    result['account_created']})
                employee_id = result['id']
            else:
                result = employee_details.update(
                    c, u, {**payload, 'id': entry['employee_id']})
                updated.append({'line': entry['line'], 'id': result['id'],
                                'number': result['number'],
                                'name': entry['name'],
                                'account_created':
                                    result['account_created']})
                employee_id = result['id']
            if entry.get('hospital'):
                import hospitals as _hosp
                found = _hosp.by_name_or_code(c, u['org'], entry['hospital'])
                if not found:
                    if not create_missing:
                        raise core.Error('المستشفى غير موجود ولم يُفعَّل خيار الإنشاء الصريح')
                    code = re.sub(r'[^A-Z0-9]+', '-', entry['hospital'].upper()).strip('-')
                    code = (code or 'HOSP')[:30]
                    base, n = code, 2
                    while c.execute('SELECT 1 FROM hospitals WHERE org=? AND code=?', (u['org'], code)).fetchone():
                        code = f'{base}-{n}'; n += 1
                    hid = _hosp.create(c, u, {'code': code, 'name': entry['hospital']})
                    found = _hosp._row(c, u, hid['id'])
                dept_id = None
                if entry.get('hospital_department'):
                    dept = c.execute('SELECT id FROM hospital_departments WHERE org=? AND hospital=? AND name=?',
                                     (u['org'], found['id'], entry['hospital_department'])).fetchone()
                    if not dept:
                        if not create_missing:
                            raise core.Error('قسم المستشفى غير موجود')
                        dept_id = _hosp.department_create(c, u, {'hospital': found['id'], 'name': entry['hospital_department']})['id']
                    else:
                        dept_id = dept[0]
                current = c.execute('SELECT hospital,hospital_department FROM employee_hospital WHERE org=? AND employee=?',
                                    (u['org'], employee_id)).fetchone()
                if not current or current[0] != found['id'] or current[1] != dept_id:
                    _hosp.assign(c, u, {'employee': employee_id, 'hospital': found['id'],
                                        'hospital_department': dept_id, 'reason': 'رفع جماعي بإكسل'})
            c.execute('RELEASE employee_import_row')
            if manager_number:
                pending_managers.append((employee_id, manager_number))
        except Exception as exc:  # one bad row never sinks the batch
            c.execute('ROLLBACK TO employee_import_row')
            c.execute('RELEASE employee_import_row')
            failed.append({'line': entry['line'], 'name': entry['name'],
                           'errors': [{'field': 'الصف',
                                       'reason': str(exc)}]})
    for employee_id, manager_number in pending_managers:
        manager = c.execute('SELECT id FROM employees WHERE org=? AND '
                            'number=? AND active=1',
                            (u['org'], manager_number)).fetchone()
        if not manager or manager[0] == employee_id:
            continue
        details = c.execute('SELECT details FROM employee_details WHERE '
                            'org=? AND employee=?',
                            (u['org'], employee_id)).fetchone()
        if details:
            try:
                plain = json.loads(details[0] or '{}')
            except ValueError:
                plain = {}
            plain['manager_id'] = manager[0]
            c.execute('UPDATE employee_details SET details=? WHERE org=? '
                      'AND employee=?',
                      (json.dumps(plain, ensure_ascii=False), u['org'],
                       employee_id))
    core.audit(c, u, 'employees.import.apply',
               {'file': filename, 'created': len(created),
                'updated': len(updated), 'failed': len(failed)})
    return {'created': created, 'updated': updated, 'failed': failed,
            'counts': {'create': len(created), 'update': len(updated),
                       'error': len(failed)}}


def _hospitals_exist(c):
    try:
        c.execute('SAVEPOINT import_hosp_probe')
        try:
            c.execute('SELECT 1 FROM hospitals LIMIT 1').fetchone()
        except Exception:
            c.execute('ROLLBACK TO import_hosp_probe')
            c.execute('RELEASE import_hosp_probe')
            return False
        c.execute('RELEASE import_hosp_probe')
        return True
    except Exception:
        return False


def template(c, u, d=None):
    _require(c, u)
    example = {k: '' for k in KEYS}
    example.update({
        'name_ar': 'مثال: محمد عبدالله', 'department': 'العمليات',
        'identity_number': '1234567890', 'id_type': 'هوية وطنية',
        'gender': 'ذكر', 'marital_status': 'متزوج',
        'birth_date': '1990-05-01', 'nationality': 'سعودي',
        'mobile': '0555000111', 'join_date': '2026-01-01',
        'job_title': 'مشغّل', 'job_type': 'دوام كامل',
        'contract_type': 'محدد المدة', 'contract_duration_months': 24,
        'probation_months': 3, 'transfer_type': 'تحويل بنكي', 'base_sar': 5000,
        'housing_sar': 1250, 'other_allowance_sar': 500,
        'total_sar': 7250, 'iban': 'SA0380000000608010167519',
        'transport_sar': 500, 'role': 'موظف',
        'hospital': 'مستشفى مثال', 'hospital_department': 'التمريض'})
    notes = {k: '' for k in KEYS}
    notes['name_ar'] = 'صف المثال للحذف قبل الرفع. المطلوب لموظف جديد: '
    notes['department'] = 'الاسم بالعربية + القسم. التحديث بالهوية أو '
    notes['identity_number'] = 'الرقم الوظيفي. بلا كلمات مرور في الملف.'
    rows = [[example[k] for k in KEYS], [notes[k] for k in KEYS]]
    core.audit(c, u, 'employees.import.template', {})
    return reports.xlsx({'title': 'قالب رفع الموظفين — لانا HR',
                         'headers': HEADERS, 'rows': rows})


def export(c, u, d=None):
    persona = _require(c, u)
    full = persona in ('admin', 'hr_manager')
    rows = []
    employees = c.execute('SELECT * FROM employees WHERE org=? AND '
                          'active=1 ORDER BY id', (u['org'],)).fetchall()
    if len(employees) > 5000:
        raise core.Error('التصدير يتجاوز 5000 موظف')
    for row in employees:
        _, payload = _stored_payload(c, u, row['id'])
        values = {k: '' for k in KEYS}
        values['number'] = row['number']
        for key in KEYS:
            if key in ('number', 'manager_number', 'transfer_type',
                   'total_sar', 'hospital', 'hospital_department'):
                continue
            if key in SALARY_KEYS and not full:
                continue
            if key in ('identity_number', 'passport_number', 'iban') \
                    and not full:
                continue
            value = payload.get(key, '')
            if key in CHOICE_AR:
                value = CHOICE_AR[key].get(value, value)
            values[key] = value if value is not None else ''
        values['transfer_type'] = 'تحويل بنكي'
        link = c.execute(
            'SELECT h.name,d.name FROM employee_hospital eh JOIN hospitals h ON h.org=eh.org AND h.id=eh.hospital '
            'LEFT JOIN hospital_departments d ON d.org=eh.org AND d.id=eh.hospital_department '
            'WHERE eh.org=? AND eh.employee=?', (u['org'], row['id'])).fetchone() if _hospitals_exist(c) else None
        if link:
            values['hospital'] = link[0]
            values['hospital_department'] = link[1] or ''
        if full:
            values['base_sar'] = row['base'] / 100
            values['total_sar'] = (row['base'] + row['allowance']) / 100
            if not any(values[k] for k in
                       ('housing_sar', 'transport_sar',
                        'other_allowance_sar')):
                values['allowance_sar'] = row['allowance'] / 100
        if payload.get('manager_id'):
            manager = c.execute('SELECT number FROM employees WHERE org=? '
                                'AND id=?',
                                (u['org'], payload['manager_id'])).fetchone()
            values['manager_number'] = manager[0] if manager else ''
        rows.append([values[k] for k in KEYS])
    core.audit(c, u, 'employees.import.export', {'rows': len(rows)})
    return reports.xlsx({'title': 'موظفو لانا HR — للتعديل وإعادة الرفع',
                         'headers': HEADERS, 'rows': rows})

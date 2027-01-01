"""لوحة الامتثال والحاسبات النظامية السعودية — لانا HR (منشآت صحية).

- اللوحة: انتهاء إقامة/جواز/تأمين صحي/عقد/رخصة مهنية (هيئة التخصصات
  الصحية)/BLS/ACLS بتنبيه منتهي و30/60/90 يومًا، عقود غير موثقة في قوى،
  وسعودة تقريبية معلنة. لا تُعاد أرقام هوية أو آيبان إطلاقًا.
- النطاق خادمي حسب المستشفى/الفرع (hospitals.visible_ids): مدير النظام
  ومدير HR الكل؛ HR/مالية/رواتب الكل افتراضيًا مع حصر بمنح نطاق؛
  المدير/المشرف مستشفاه فقط؛ الموظف مرفوض. المؤرشف = محذوف (active=1).
- الحاسبات تقديرية بنصوص نظام العمل: مكافأة نهاية الخدمة (م84: أجر
  نصف شهر عن كل سنة من أول خمس سنوات وأجر شهر عن كل سنة بعدها؛
  الاستقالة م85: لا شيء قبل سنتين، الثلث 2–5، الثلثان 5–10، كامل بعد
  10)، الإجازة السنوية (م109: 21 يومًا و30 بعد خمس سنوات متصلة)،
  العمل الإضافي (م107: +50% من أجر الساعة)، التأمينات بسقف أجر خاضع
  45,000 ريال. النتائج تقديرية ولا تغني عن مراجعة الجهة المختصة.
"""
import datetime as dt
import json
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import core
import hospitals
import resilience
import validation

DISCLAIMER = ('نتائج تقديرية وفق نظام العمل السعودي والتأمينات الاجتماعية، '
              'ولا تغني عن مراجعة الجهات المختصة (قوى/مدد/التأمينات) '
              'قبل الاعتماد أو الصرف.')
GOSI_WAGE_CAP_HALALAS = 4_500_000  # 45,000 SAR

# (details key, Arabic label)
EXPIRY_FIELDS = (
    ('id_expiry_date', 'الهوية/الإقامة'),
    ('passport_expiry_date', 'الجواز'),
    ('insurance_expiry', 'التأمين الصحي'),
    ('scfhs_license_expiry', 'التسجيل المهني (هيئة التخصصات الصحية، صلاحيته سنتان)'),
    ('bls_expiry', 'اعتماد BLS'),
    ('acls_expiry', 'اعتماد ACLS'),
)
BUCKETS = ('expired', 'd30', 'd60', 'd90', 'ok', 'missing')


def _bucket(days):
    if days is None:
        return 'missing'
    if days < 0:
        return 'expired'
    if days <= 30:
        return 'd30'
    if days <= 60:
        return 'd60'
    if days <= 90:
        return 'd90'
    return 'ok'


def _persona(c, u):
    import role_scope
    return role_scope.persona(c, u)


def _require_view(c, u):
    p = _persona(c, u)
    if p == 'employee':
        raise core.Error('لوحة الامتثال: لمدير النظام ومدير الموارد '
                         'البشرية والموارد البشرية والمالية والرواتب '
                         'ومدير/مشرف المستشفى ضمن نطاقه فقط')
    return p


def _details_map(c, org):
    out = {}
    try:
        rows = c.execute(
            'SELECT employee,details FROM employee_details WHERE org=?',
            (org,))
    except Exception:
        return out
    for employee, raw in rows:
        try:
            value = json.loads(raw or '{}')
        except (TypeError, ValueError):
            value = {}
        out[employee] = value if isinstance(value, dict) else {}
    return out


def _contract_ends(c, org):
    """employee -> latest fixed-contract end date (ISO) or None."""
    out = {}
    try:
        rows = c.execute(
            "SELECT employee,MAX(end) FROM contracts WHERE org=? "
            "AND kind='fixed' AND end IS NOT NULL GROUP BY employee",
            (org,))
    except Exception:
        return out
    for employee, end in rows:
        out[employee] = end
    return out


def _is_saudi(details):
    if details.get('id_type') == 'national':
        return True
    nationality = str(details.get('nationality') or '').strip().lower()
    return nationality in ('سعودي', 'سعودية', 'السعودية', 'saudi',
                           'saudi arabia', 'ksa')


_DASHBOARD_CACHE = resilience.TTLCache(ttl_seconds=15)


def dashboard(c, u, d=None):
    """Compliance dashboard scoped to the caller's hospitals.

    Short 15s per-user cache: the board is read-heavy and expiry data
    changes rarely; a just-fixed record appears within seconds."""
    _require_view(c, u)
    d = validation.payload(d or {})
    hospital_filter = d.get('hospital')
    if hospital_filter in ('', 0):
        hospital_filter = None
    if hospital_filter is not None:
        hospital_filter = core.integer_value(
            hospital_filter, field='hospital', label='المستشفى')
        hospitals.require_visible(c, u, hospital_filter)
    cache_key = (u['org'], u['id'], hospital_filter,
                 str(d.get('today') or ''))
    cached = _DASHBOARD_CACHE.get(cache_key)
    if cached is not None:
        return cached
    allowed = hospitals.visible_ids(c, u)  # None = all
    today_raw = d.get('today')
    if today_raw:
        today = core.date_value(today_raw, 'today', 'تاريخ اليوم')
    else:
        today = dt.date.today()

    assignments = {}
    hospital_names = {}
    try:
        for emp, hid, hname in c.execute(
                'SELECT eh.employee,eh.hospital,h.name '
                'FROM employee_hospital eh JOIN hospitals h '
                'ON h.org=eh.org AND h.id=eh.hospital WHERE eh.org=? '
                "AND h.status='active'", (u['org'],)):
            assignments[emp] = hid
            hospital_names[hid] = hname
    except Exception:
        pass

    details = _details_map(c, u['org'])
    contract_ends = _contract_ends(c, u['org'])
    employees = c.execute(
        'SELECT id,number,name,department,base FROM employees '
        'WHERE org=? AND active=1 ORDER BY number', (u['org'],)).fetchall()

    items = []
    undocumented = []
    counts = {key: {b: 0 for b in BUCKETS}
              for key, _ in EXPIRY_FIELDS + (('contract_end', 'العقد'),)}
    per_hospital = {}
    saudi = total = 0
    saudi_weight = 0.0
    non_saudi = 0
    for row in employees:
        hid = assignments.get(row['id'])
        if allowed is not None and hid not in allowed:
            continue
        if hospital_filter is not None and hid != hospital_filter:
            continue
        total += 1
        plain = details.get(row['id'], {})
        is_saudi = _is_saudi(plain)
        saudi += 1 if is_saudi else 0
        # نطاقات تقديريًا: وزن السعودي بأجره الخاضع (أساسي+سكن):
        # كامل عند 4,000+، نصف 3,000–<4,000، صفر دونها؛ وتوثيق
        # العقد في قوى شرط احتساب السعودي.
        if is_saudi:
            housing = plain.get('housing_sar') or 0
            try:
                subject_sar = row['base'] / 100 + float(housing)
            except (TypeError, ValueError):
                subject_sar = row['base'] / 100
            weight = (1.0 if subject_sar >= 4000
                      else 0.5 if subject_sar >= 3000 else 0.0)
            if plain.get('contract_qiwa_documented') != 'yes':
                weight = 0.0
            saudi_weight += weight
        else:
            non_saudi += 1
        hkey = hid or 0
        summary = per_hospital.setdefault(hkey, {
            'hospital': hid, 'hospital_name': hospital_names.get(
                hid, 'غير مرتبط بمستشفى'),
            'employees': 0, 'saudi': 0, 'expired': 0, 'due_90': 0,
            'undocumented_contracts': 0})
        summary['employees'] += 1
        summary['saudi'] += 1 if is_saudi else 0
        fields = [(k, label, plain.get(k)) for k, label in EXPIRY_FIELDS]
        fields.append(('contract_end', 'العقد',
                       contract_ends.get(row['id'])))
        for key, label, raw in fields:
            days = None
            expiry = None
            if raw:
                try:
                    expiry = dt.date.fromisoformat(str(raw)[:10])
                    days = (expiry - today).days
                except ValueError:
                    expiry = None
            bucket = _bucket(days)
            counts[key][bucket] += 1
            if bucket == 'expired':
                summary['expired'] += 1
            elif bucket in ('d30', 'd60', 'd90'):
                summary['due_90'] += 1
            if bucket != 'ok':
                items.append({
                    'employee': row['id'], 'number': row['number'],
                    'name': row['name'], 'department': row['department'],
                    'hospital': hid,
                    'hospital_name': hospital_names.get(hid),
                    'kind': key, 'label': label,
                    'expiry': expiry.isoformat() if expiry else None,
                    'days': days, 'bucket': bucket})
        if plain.get('contract_qiwa_documented') != 'yes':
            summary['undocumented_contracts'] += 1
            undocumented.append({
                'employee': row['id'], 'number': row['number'],
                'name': row['name'], 'department': row['department'],
                'hospital': hid,
                'hospital_name': hospital_names.get(hid),
                'documented': plain.get('contract_qiwa_documented') or ''})
    items.sort(key=lambda x: (x['days'] is None,
                              x['days'] if x['days'] is not None else 0,
                              x['number']))
    for summary in per_hospital.values():
        n = summary['employees']
        summary['saudization_percent'] = (
            round(100.0 * summary['saudi'] / n, 1) if n else None)
    core.audit(c, u, 'compliance.dashboard_viewed',
               {'hospital': hospital_filter, 'employees': total})
    return _DASHBOARD_CACHE.put(cache_key, {
        'today': today.isoformat(),
        'hospital': hospital_filter,
        'employees': total,
        'counts': counts,
        'items': items,
        'undocumented_contracts': undocumented,
        'saudization': {
            'saudi': saudi, 'total': total, 'non_saudi': non_saudi,
            'saudi_weight': saudi_weight,
            'percent': (round(100.0 * saudi_weight
                              / (saudi_weight + non_saudi), 1)
                        if (saudi_weight + non_saudi) else None),
            'note': ('سعودة تقديرية بأوزان نطاقات: السعودي الموثق عقده '
                     'في قوى وزن كامل عند أجر خاضع (أساسي+سكن) 4,000 '
                     'ريال فأكثر، ونصف عند 3,000–<4,000، وصفر دونها '
                     'أو دون توثيق؛ والنسبة الرسمية من قوى فقط.')},
        'by_hospital': sorted(per_hospital.values(),
                              key=lambda x: x['hospital_name']),
        'disclaimer': DISCLAIMER,
    })


# --- Calculators (pure, halalas) -------------------------------------------

def _decimal(value, field, label, maximum):
    if isinstance(value, bool) or value in (None, ''):
        raise core.Error(f'{label}: أدخل قيمة صحيحة', field=field)
    try:
        number = Decimal(core.normalize_digits(str(value)).strip())
    except (InvalidOperation, AttributeError):
        raise core.Error(f'{label}: أدخل قيمة صحيحة', field=field)
    if not number.is_finite() or number < 0 or number > maximum:
        raise core.Error(f'{label}: قيمة بين 0 و{maximum}', field=field)
    return number


def _halalas(value, field, label):
    """SAR amount -> halalas (accepts halalas int via *_halalas keys)."""
    amount = _decimal(value, field, label, Decimal('100000000'))
    halalas = (amount * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
    if amount * 100 != halalas:
        raise core.Error(f'{label}: بدقة هللة واحدة كحد أقصى', field=field)
    return int(halalas)


def _round_halalas(value):
    return int(Decimal(value).quantize(Decimal('1'),
                                        rounding=ROUND_HALF_UP))


def end_of_service(monthly_wage_halalas, service_years, reason='employer'):
    """Art. 84/85. wage = last wage incl. allowances (halalas)."""
    if type(monthly_wage_halalas) is not int or monthly_wage_halalas < 0:
        raise core.Error('الأجر الشهري الأخير: أدخل مبلغًا صحيحًا',
                         field='monthly_wage_sar')
    years = _decimal(service_years, 'service_years', 'سنوات الخدمة',
                     Decimal('60'))
    if reason not in ('employer', 'resignation', 'contract_end',
                      'retirement', 'death', 'disability'):
        raise core.Error('سبب إنهاء الخدمة: اختر سببًا صحيحًا من القائمة',
                         field='reason')
    first = min(years, Decimal('5'))
    rest = max(years - Decimal('5'), Decimal('0'))
    full = Decimal(monthly_wage_halalas) * (
        first * Decimal('0.5') + rest)
    if reason == 'resignation':
        if years < 2:
            fraction, label = Decimal('0'), 'لا مكافأة: استقالة قبل سنتين'
        elif years <= 5:
            fraction, label = Decimal(1) / Decimal(3), 'ثلث المكافأة'
        elif years < 10:
            fraction, label = Decimal(2) / Decimal(3), 'ثلثا المكافأة'
        else:
            fraction, label = Decimal('1'), 'المكافأة كاملة'
    else:
        fraction, label = Decimal('1'), 'المكافأة كاملة'
    return {
        'monthly_wage_halalas': monthly_wage_halalas,
        'service_years': str(years),
        'reason': reason,
        'full_award_halalas': _round_halalas(full),
        'fraction': str(fraction.quantize(Decimal('0.0001'))),
        'fraction_label': label,
        'amount_halalas': _round_halalas(full * fraction),
        'basis': ('أجر نصف شهر عن كل سنة من أول خمس سنوات وأجر شهر عن '
                  'كل سنة بعدها (مادة 84)، والاستقالة بثلث/ثلثين/كامل '
                  'حسب المدة (مادة 85).'),
        'disclaimer': DISCLAIMER,
    }


def annual_leave(service_years):
    years = _decimal(service_years, 'service_years', 'سنوات الخدمة',
                     Decimal('60'))
    days = 30 if years >= 5 else 21
    return {'service_years': str(years), 'days': days,
            'basis': ('إجازة سنوية لا تقل عن 21 يومًا، وتزيد إلى 30 يومًا '
                      'إذا أمضى العامل خمس سنوات متصلة لدى صاحب العمل '
                      '(مادة 109).'),
            'disclaimer': DISCLAIMER}


def overtime(actual_monthly_halalas, basic_monthly_halalas, hours,
             hours_per_day=8, days_per_month=30):
    """Art. 107: overtime hour = actual hourly wage + 50% of the basic
    hourly wage (two parts, not 150% of basic alone)."""
    for value, field, label in (
            (actual_monthly_halalas, 'monthly_wage_sar', 'الأجر الفعلي الشهري'),
            (basic_monthly_halalas, 'basic_wage_sar', 'الأجر الأساسي الشهري')):
        if type(value) is not int or value < 0:
            raise core.Error(f'{label}: أدخل مبلغًا صحيحًا', field=field)
    hrs = _decimal(hours, 'hours', 'ساعات العمل الإضافي',
                   Decimal('744'))
    per_day = _decimal(hours_per_day, 'hours_per_day', 'ساعات اليوم',
                       Decimal('24'))
    per_month = _decimal(days_per_month, 'days_per_month',
                         'أيام الشهر', Decimal('31'))
    if per_day == 0 or per_month == 0:
        raise core.Error('ساعات اليوم وأيام الشهر: يجب أن تكون أكبر من صفر',
                         field='hours_per_day')
    divisor = per_month * per_day
    actual_hourly = Decimal(actual_monthly_halalas) / divisor
    basic_hourly = Decimal(basic_monthly_halalas) / divisor
    overtime_hourly = actual_hourly + basic_hourly * Decimal('0.5')
    return {'actual_monthly_halalas': actual_monthly_halalas,
            'basic_monthly_halalas': basic_monthly_halalas,
            'hours': str(hrs),
            'actual_hourly_halalas': _round_halalas(actual_hourly),
            'basic_hourly_halalas': _round_halalas(basic_hourly),
            'overtime_hourly_halalas': _round_halalas(overtime_hourly),
            'amount_halalas': _round_halalas(overtime_hourly * hrs),
            'basis': ('أجر الساعة الإضافية = أجر الساعة من الأجر الفعلي '
                      '+ 50% من أجر الساعة الأساسي (مادة 107)؛ يشمل '
                      'مناوبات المنشآت الصحية. مقام الساعة تقريبي '
                      'يثبَّت في اللائحة/العقد.'),
            'disclaimer': DISCLAIMER}


def gosi_estimate(basic_halalas, housing_halalas=0, saudi=True,
                  new_system=False):
    """Subject wage = basic + housing, capped at 45,000 SAR.

    Saudi old system (subscribed before 2024-07-03): employee 9.75%,
    employer 11.75%. Saudi new-system first-time subscriber: currently
    10.75% / 12.75% (pensions rise 0.5% per side each 1 July to 2028).
    Non-Saudi: 0% / 2% occupational hazards. Estimate only."""
    for value, field, label in (
            (basic_halalas, 'basic_wage_sar', 'الراتب الأساسي'),
            (housing_halalas, 'housing_sar', 'بدل السكن')):
        if type(value) is not int or value < 0:
            raise core.Error(f'{label}: أدخل مبلغًا صحيحًا', field=field)
    wage = basic_halalas + housing_halalas
    subject = min(wage, GOSI_WAGE_CAP_HALALAS)
    if saudi and new_system:
        employee_rate, employer_rate = Decimal('0.1075'), Decimal('0.1275')
        system = 'new'
        basis = ('سعودي مشترك جديد أول مرة من 3 يوليو 2024 (نظام 1445): '
                 'موظف 10.75% وصاحب عمل 12.75% حاليًا تقديريًا، '
                 'وترتفع المعاشات تدريجيًا حتى 2028.')
    elif saudi:
        employee_rate, employer_rate = Decimal('0.0975'), Decimal('0.1175')
        system = 'old'
        basis = ('سعودي نظام سابق: موظف 9.75% وصاحب عمل 11.75% '
                 'تقديريًا.')
    else:
        employee_rate, employer_rate = Decimal('0'), Decimal('0.02')
        system = 'non_saudi'
        basis = 'غير سعودي: أخطار مهنية 2% على صاحب العمل فقط تقديريًا.'
    return {'basic_halalas': basic_halalas,
            'housing_halalas': housing_halalas,
            'subject_wage_halalas': subject,
            'cap_halalas': GOSI_WAGE_CAP_HALALAS,
            'capped': wage > GOSI_WAGE_CAP_HALALAS,
            'saudi': bool(saudi), 'system': system,
            'employee_rate': str(employee_rate),
            'employer_rate': str(employer_rate),
            'employee_halalas': _round_halalas(
                Decimal(subject) * employee_rate),
            'employer_halalas': _round_halalas(
                Decimal(subject) * employer_rate),
            'basis': basis + (' الأجر الخاضع = الأساسي + بدل السكن '
                              'بسقف 45,000 ريال شهريًا.'),
            'disclaimer': DISCLAIMER}


def maternity_leave():
    """Art. 151 as amended: 12 weeks fully paid."""
    return {'weeks': 12, 'days': 84,
            'basis': ('إجازة وضع 12 أسبوعًا بأجر كامل (مادة 151 بعد '
                      'تعديل 2025)، منها 6 أسابيع إلزامية بعد الوضع؛ '
                      'ومنذ 1 يوليو 2025 تصرف التأمينات تعويض أمومة '
                      '100% من متوسط الأجر الخاضع لآخر 12 شهرًا لمدة '
                      '3 أشهر بشروطها، دون جمع بين التعويض والأجر.'),
            'disclaimer': DISCLAIMER}


def calculate(c, u, d):
    """Calculator endpoint; every persona may compute (no stored data)."""
    d = validation.payload(d)
    kind = d.get('kind')
    if kind == 'end_of_service':
        result = end_of_service(
            _halalas(d.get('monthly_wage_sar'), 'monthly_wage_sar',
                     'الأجر الشهري الأخير (ريال)'),
            d.get('service_years'), d.get('reason') or 'employer')
    elif kind == 'annual_leave':
        result = annual_leave(d.get('service_years'))
    elif kind == 'overtime':
        result = overtime(
            _halalas(d.get('monthly_wage_sar'), 'monthly_wage_sar',
                     'الأجر الفعلي الشهري (ريال)'),
            _halalas(d.get('basic_wage_sar'), 'basic_wage_sar',
                     'الأجر الأساسي الشهري (ريال)'),
            d.get('hours'), d.get('hours_per_day') or 8,
            d.get('days_per_month') or 30)
    elif kind == 'gosi':
        result = gosi_estimate(
            _halalas(d.get('basic_wage_sar'), 'basic_wage_sar',
                     'الراتب الأساسي (ريال)'),
            _halalas(d.get('housing_sar') or 0, 'housing_sar',
                     'بدل السكن (ريال)'),
            saudi=d.get('saudi') not in (False, 'no', '0', 0),
            new_system=d.get('gosi_new_system') in (True, 'yes', '1', 1))
    elif kind == 'maternity':
        result = maternity_leave()
    else:
        raise core.Error('نوع الحاسبة: اختر نهاية خدمة أو إجازة سنوية '
                         'أو عملًا إضافيًا أو تأمينات أو إجازة وضع', field='kind')
    core.audit(c, u, 'compliance.calculated', {'kind': kind})
    return {'kind': kind, 'result': result}

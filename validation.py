"""Shared server-side input validation helpers (RC56).

Domain modules keep their own business rules; these helpers only enforce
shape/type/range so sensitive routes reject malformed payloads consistently
without changing existing API contracts for valid requests.
"""
import datetime as dt
import re

import core


LABELS={
 'name':'الاسم','department':'القسم','username':'اسم المستخدم','note':'الملاحظات',
 'reason':'السبب','employee':'الموظف','status':'الحالة','role':'الدور',
 'start':'تاريخ البداية','end':'تاريخ النهاية','period':'الفترة','balance':'الرصيد',
 'principal':'مبلغ السلفة','months':'عدد الأقساط','base':'الراتب الأساسي',
 'allowance':'البدلات','amount':'المبلغ','days':'الأيام','number':'الرقم الوظيفي',
 'identity_number':'رقم الهوية','mobile':'رقم الجوال','email':'البريد الإلكتروني',
 'title':'العنوان','description':'الوصف','reference':'المرجع','target':'الهدف',
 'weight':'الوزن','priority':'الأولوية','type_code':'نوع الإجازة','kind':'نوع البند','minutes':'الدقائق الإضافية',
 'monthly_hours':'ساعات العمل الشهرية المرجعية','decision':'القرار',
 'first_period':'شهر أول قسط','employee_id':'الموظف','manager':'المدير المباشر',
 'kind':'النوع','code':'الرمز','city':'المدينة','branch':'الفرع',
 'position':'الوظيفة','days':'عدد الأيام','hour':'الساعة','enabled':'التفعيل',
 'repeat':'التكرار','iban':'الآيبان','relationship':'صلة القرابة',
 'incident':'تاريخ الواقعة','proposal':'التوصية','facts':'الوقائع',
 'response':'الرد','color':'اللون','eligibility':'أهلية التقديم',
}
def label(key):return LABELS.get(key,'الحقل')

def payload(value):
    if not isinstance(value, dict):
        raise core.Error('الطلب: صيغة الطلب غير صحيحة — حدّث الصفحة وحاول مجددًا')
    return value


def text(data, key, *, limit=150, required=True, default=''):
    value = data.get(key, default)
    if not isinstance(value, str):
        raise core.Error(f'{label(key)}: أدخل نصًا صحيحًا',field=key)
    value = core.normalize_digits(value).strip()
    if required and not value:
        raise core.Error(f'{label(key)}: حقل مطلوب',field=key)
    if len(value) > limit:
        raise core.Error(f'{label(key)}: الحد الأقصى {limit} حرفًا (أدخلت {len(value)})',field=key)
    return value


def integer(data, key, *, minimum=0, maximum=10000000000, required=True, default=None):
    if key not in data or data.get(key) is None or data.get(key) == '':
        if required:
            raise core.Error(f'{label(key)}: حقل مطلوب',field=key)
        return default
    value = core.integer_value(data[key],field=key,label=label(key))
    if value < minimum:
        raise core.Error(f'{label(key)}: لا يقبل أقل من {minimum}',field=key)
    if value > maximum:
        raise core.Error(f'{label(key)}: الحد الأقصى {maximum}',field=key)
    return value


def identifier(data, key='id', *, required=True, default=None):
    return integer(data, key, minimum=1, maximum=9223372036854775807,
                   required=required, default=default)


def boolean(data, key, *, required=True, default=None):
    if key not in data or data.get(key) is None:
        if required:
            raise core.Error(f'{label(key)}: حقل مطلوب',field=key)
        return default
    if type(data[key]) is not bool:
        raise core.Error(f'{label(key)}: اختر نعم أو لا',field=key)
    return data[key]


def choice(data, key, allowed, *, required=True, default=None):
    value = data.get(key, default)
    if value is None and not required:
        return default
    if value not in allowed:
        raise core.Error(f'{label(key)}: اختر قيمة صحيحة من القائمة',field=key)
    return value


def date_value(value, field=None, name=None):
    """Canonical date from any UI/draft representation, named rejection.

    Browsers submit <input type=date> as YYYY-MM-DD; restored drafts and
    some locales hand back DD/MM/YYYY, DD-MM-YYYY, '30 December 2026',
    Arabic month names or a datetime. All name the same day.
    """
    name = name or label(field or 'start')
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if not isinstance(value, str) or not value.strip():
        raise core.Error(f'{name}: حقل مطلوب — اختر تاريخًا', field=field)
    text_value = core.normalize_digits(value).strip()
    text_value = re.split(r'[T ]', text_value)[0] if re.match(r'\d{4}-\d{2}-\d{2}[T ]', text_value) else text_value
    match = re.fullmatch(r'([1-9]\d{3})[-/](0?[1-9]|1[0-2])[-/](0?[1-9]|[12]\d|3[01])', text_value)
    if match:
        y, m, d = map(int, match.groups())
    else:
        match = re.fullmatch(r'(0?[1-9]|[12]\d|3[01])[-/](0?[1-9]|1[0-2])[-/]([1-9]\d{3})', text_value)
        if match:
            d, m, y = map(int, match.groups())
        else:
            match = re.fullmatch(r'(0?[1-9]|[12]\d|3[01])\s+([^\d\s,]+)\s*,?\s*([1-9]\d{3})', text_value)
            if match and match[2].lower() in _MONTH_NAMES:
                d, m, y = int(match[1]), _MONTH_NAMES[match[2].lower()], int(match[3])
            else:
                match = re.fullmatch(r'([^\d\s,]+)\s+(0?[1-9]|[12]\d|3[01])\s*,?\s*([1-9]\d{3})', text_value)
                if match and match[1].lower() in _MONTH_NAMES:
                    m, d, y = _MONTH_NAMES[match[1].lower()], int(match[2]), int(match[3])
                else:
                    raise core.Error(f'{name}: أدخل تاريخًا صحيحًا (مثال 2026-12-30)', field=field)
    try:
        return dt.date(y, m, d)
    except ValueError:
        raise core.Error(f'{name}: أدخل تاريخًا صحيحًا (مثال 2026-12-30)', field=field)


def time_value(value, field=None, name=None):
    name = name or label(field or 'start')
    if isinstance(value, dt.time):
        return value.replace(second=0, microsecond=0)
    if not isinstance(value, str) or not value.strip():
        raise core.Error(f'{name}: حقل مطلوب — اختر وقتًا', field=field)
    text_value = core.normalize_digits(value).strip()
    match = re.fullmatch(r'(\d{1,2}):([0-5]\d)(?::[0-5]\d)?\s*([AaPp][Mm]|ص|م)?', text_value)
    if not match:
        raise core.Error(f'{name}: أدخل وقتًا صحيحًا بصيغة ساعة:دقيقة', field=field)
    hour, minute = int(match[1]), int(match[2])
    suffix = (match[3] or '').lower()
    if suffix in ('pm', 'م') and hour < 12:
        hour += 12
    if suffix in ('am', 'ص') and hour == 12:
        hour = 0
    if hour > 23:
        raise core.Error(f'{name}: أدخل وقتًا صحيحًا بصيغة ساعة:دقيقة', field=field)
    return dt.time(hour, minute)


def date(data, key):
    return date_value(data.get(key) if isinstance(data, dict) else None,
                      field=key)


_MONTH_NAMES = {
    'january': 1, 'jan': 1, 'february': 2, 'feb': 2, 'march': 3,
    'mar': 3, 'april': 4, 'apr': 4, 'may': 5, 'june': 6, 'jun': 6,
    'july': 7, 'jul': 7, 'august': 8, 'aug': 8, 'september': 9,
    'sep': 9, 'sept': 9, 'october': 10, 'oct': 10, 'november': 11,
    'nov': 11, 'december': 12, 'dec': 12,
    'يناير': 1, 'فبراير': 2, 'مارس': 3, 'أبريل': 4, 'ابريل': 4,
    'مايو': 5, 'يونيو': 6, 'يوليو': 7, 'أغسطس': 8, 'اغسطس': 8,
    'سبتمبر': 9, 'أكتوبر': 10, 'اكتوبر': 10, 'نوفمبر': 11,
    'ديسمبر': 12,
}


def month_value(value, field='period', name=None):
    """Canonical 'YYYY-MM' from a month field, or a named rejection.

    Browsers submit <input type=month> as '2026-12' while displaying
    e.g. 'December 2026'; some browsers/locales (and restored drafts)
    hand back the displayed text, a full date, or '12/2026'. All of
    those name the same month and are accepted; anything else is
    refused naming the field so the UI shows it under the field.
    """
    name = name or label(field)
    if not isinstance(value, str) or not value.strip():
        raise core.Error(f'{name}: حقل مطلوب — اختر الشهر', field=field)
    text_value = core.normalize_digits(value).strip().strip(',')
    match = re.fullmatch(
        r'([1-9]\d{3})[-/](0?[1-9]|1[0-2])(?:[-/](0?[1-9]|[12]\d|3[01]))?',
        text_value)
    if match:
        year, month = int(match[1]), int(match[2])
        if match[3]:
            try:
                dt.date(year, month, int(match[3]))
            except ValueError:
                raise core.Error(
                    f'{name}: أدخل شهرًا صحيحًا بصيغة سنة-شهر (مثال 2026-12)',
                    field=field)
        return f'{year:04d}-{month:02d}'
    match = re.fullmatch(r'(0?[1-9]|1[0-2])[-/]([1-9]\d{3})', text_value)
    if match:
        return f'{int(match[2]):04d}-{int(match[1]):02d}'
    match = re.fullmatch(r'([^\d\s,]+)\s*,?\s*([1-9]\d{3})', text_value)
    if match and match[1].lower() in _MONTH_NAMES:
        return f'{int(match[2]):04d}-{_MONTH_NAMES[match[1].lower()]:02d}'
    match = re.fullmatch(r'([1-9]\d{3})\s*,?\s*([^\d\s,]+)', text_value)
    if match and match[2].lower() in _MONTH_NAMES:
        return f'{int(match[1]):04d}-{_MONTH_NAMES[match[2].lower()]:02d}'
    raise core.Error(
        f'{name}: أدخل شهرًا صحيحًا بصيغة سنة-شهر (مثال 2026-12)',
        field=field)


def period(data, key='period'):
    return month_value(data.get(key) if isinstance(data, dict) else None,
                       field=key)


def password(data, key='password'):
    value = data.get(key)
    if not isinstance(value, str) or not 12 <= len(value) <= 1024:
        raise core.Error('كلمة المرور: من 12 إلى 1024 حرفًا',field=key)
    return value

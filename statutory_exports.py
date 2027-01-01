"""Internal WPS/GOSI data preparation exports (RC60) — NOT official files.

No official WPS (Mudad) or GOSI file specification exists in this
repository, and none is invented here. These exports prepare and freeze the
underlying payroll/insurance data as clearly-labelled internal CSV files
with row counts, totals and a SHA-256 fingerprint, so an authorized
operator can reconcile before producing the official submission through
the approved channel. Full IBANs are never exported (last 4 digits only).
The checklist below states exactly what official approval still requires.
"""
import csv
import hashlib
import io

import core
import validation

SCHEMA = '''
CREATE TABLE IF NOT EXISTS statutory_exports(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('wps_internal','gosi_internal')),period TEXT NOT NULL,run INTEGER,created_by INTEGER NOT NULL REFERENCES users(id),rows INTEGER NOT NULL,total_halalas INTEGER NOT NULL,sha256 TEXT NOT NULL,content TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'prepared_internal' CHECK(status IN ('prepared_internal')),at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(org,id),FOREIGN KEY(org,run) REFERENCES payroll(org,id));
'''

KINDS = ('wps_internal', 'gosi_internal')
CHECKLIST = [
    'الحصول على مواصفة ملف حماية الأجور الرسمية الحالية من مدد/البنك المعتمد والتحقق من صيغتها وترميزها.',
    'رفع ملف الأجور المختوم في منصة مدد خلال 30 يومًا من الاستحقاق (منذ 1 مارس 2025)؛ نسبة الالتزام في مدد هي المرجع.',
    'صيغة SIF العامة ملف نصي txt حقوله مفصولة بـ Tab، وقالب بنك المنشأة هو المرجع؛ الملف المختوم لا يُفتح ولا يُعدَّل بعد استلامه.',
    'اعتماد حساب المنشأة وربطه بمنصة مدد وصلاحيات الرفع الرسمية.',
    'الحصول على مواصفة ملف التأمينات الاجتماعية الرسمية وربط حساب المنشأة في GOSI.',
    'اختبار قبول رسمي على بيئة الجهة قبل أي إرسال ببيانات حقيقية.',
    'مراجعة نظامية للنسب والحدود قبل الاعتماد؛ هذا التصدير داخلي للمطابقة فقط وليس ملفًا رسميًا.',
]


def _csv_cell(value):
    """Neutralize spreadsheet formula injection in text cells.

    A name/reference starting with =, +, - or @ (optionally after blanks,
    tabs or carriage returns, which Excel skips) would be evaluated as a
    formula when the internal CSV is opened. Prefixing a single quote
    forces text interpretation; numeric cells stay numeric."""
    if isinstance(value, str):
        stripped = value.lstrip(' \t\r\n\x0b\x0c\ufeff\u00a0')
        if value[:1] in ('\t', '\r', '\x0b', '\x0c', '\ufeff') or stripped[:1] in ('=', '+', '-', '@', '|', '%'):
            return "'" + value
    return value


def _csv(header, rows):
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer, lineterminator='\n')
    writer.writerow([_csv_cell(v) for v in header])
    writer.writerows([_csv_cell(v) for v in row] for row in rows)
    return buffer.getvalue()


def _store(c, u, kind, period, run, rows, total, content):
    digest = hashlib.sha256(content.encode()).hexdigest()
    i = c.execute(
        'INSERT INTO statutory_exports(org,kind,period,run,created_by,rows,'
        'total_halalas,sha256,content) VALUES (?,?,?,?,?,?,?,?,?)',
        (u['org'], kind, period, run, u['id'], rows, total, digest, content)).lastrowid
    core.audit(c, u, 'statutory_export.prepared',
               {'id': i, 'kind': kind, 'period': period, 'rows': rows})
    return i


def _wps_rows(c, u, rid):
    return c.execute(
        'SELECT e.id AS employee,e.number,e.name,e.active,l.base,'
        'l.allowance,l.deduction,l.net,'
        "COALESCE(b.last4,'') AS iban_last4 FROM payroll_lines l "
        'JOIN employees e ON e.org=l.org AND e.id=l.employee '
        'LEFT JOIN bank_accounts b ON b.org=l.org AND b.employee=l.employee '
        "AND b.status='approved' WHERE l.org=? AND l.run=? ORDER BY e.number",
        (u['org'], rid)).fetchall()


def validate_wps(c, u, d):
    """Pre-export WPS check naming every gap; exports nothing.

    Problems: no approved IBAN, net not positive, archived employee in
    the run, identity number not on file (presence only — the number
    itself is never returned)."""
    core.require(u, 'admin', 'finance')
    d = validation.payload(d)
    rid = validation.identifier(d, 'run')
    run = c.execute('SELECT * FROM payroll WHERE org=? AND id=?',
                    (u['org'], rid)).fetchone()
    if not run:
        raise core.Error('المسير: هذا المسير غير موجود', field='run')
    if run['status'] != 'approved':
        raise core.Error('يلزم مسير معتمد نهائيًا قبل تجهيز بيانات '
                         'حماية الأجور', field='run')
    rows = _wps_rows(c, u, rid)
    if not rows:
        raise core.Error('لا توجد سطور رواتب في هذا المسير', field='run')
    identity = None
    try:
        identity = {r[0] for r in c.execute(
            'SELECT employee FROM employee_details WHERE org=? AND '
            '(identity_hmac IS NOT NULL OR identity_cipher IS NOT NULL)',
            (u['org'],))}
    except Exception:
        identity = None
    problems = []
    for r in rows:
        gaps = []
        if not r['active']:
            gaps.append('موظف مؤرشف في المسير')
        if not r['iban_last4']:
            gaps.append('لا يوجد آيبان معتمد')
        if r['net'] <= 0:
            gaps.append('الصافي صفر أو سالب')
        if identity is not None and r['employee'] not in identity:
            gaps.append('رقم الهوية/الإقامة غير مسجل في الملف')
        if gaps:
            problems.append({'employee': r['employee'],
                             'number': r['number'], 'name': r['name'],
                             'gaps': gaps})
    result = {'run': rid, 'period': run['period'], 'rows': len(rows),
              'problems': problems, 'ready': not problems,
              'official': False}
    core.audit(c, u, 'statutory_export.wps_validated',
               {'run': rid, 'problems': len(problems)})
    return result


def prepare_wps(c, u, d):
    """Internal wage-file preparation from a finally-approved payroll run.

    Blocked until validate_wps is clean: the rejection names the
    employees and exactly what is missing."""
    check = validate_wps(c, u, d)
    if check['problems']:
        named = '؛ '.join(
            f"{p['name']} ({p['number']}): {'، '.join(p['gaps'])}"
            for p in check['problems'][:10])
        more = (f" وغيرهم {len(check['problems']) - 10}"
                if len(check['problems']) > 10 else '')
        raise core.Error(
            'حماية الأجور: لا يمكن التصدير قبل إكمال النقص — '
            f'{named}{more}', field='run')
    rid = check['run']
    run = c.execute("SELECT * FROM payroll WHERE org=? AND id=? AND status='approved'",
                    (u['org'], rid)).fetchone()
    rows = _wps_rows(c, u, rid)
    missing = []
    content = _csv(
        ['employee_number', 'employee_name', 'period', 'base_halalas',
         'allowance_halalas', 'deduction_halalas', 'net_halalas', 'iban_last4'],
        [[r['number'], r['name'], run['period'], r['base'], r['allowance'],
          r['deduction'], r['net'], r['iban_last4']] for r in rows])
    total = sum(r['net'] for r in rows)
    export_id = _store(c, u, 'wps_internal', run['period'], rid, len(rows),
                       total, content)
    return {'id': export_id, 'rows': len(rows), 'total_halalas': total,
            'missing_iban': missing, 'official': False}


def prepare_gosi(c, u, d):
    """Internal social-insurance preparation from approved monthly records."""
    core.require(u, 'admin', 'finance')
    d = validation.payload(d)
    period = validation.period(d)
    rows = c.execute(
        'SELECT e.number,e.name,i.employee_amount,i.employer_amount,i.reference '
        'FROM insurance_monthly i JOIN employees e ON e.org=i.org AND e.id=i.employee '
        "WHERE i.org=? AND i.period=? AND i.status='approved' ORDER BY e.number",
        (u['org'], period)).fetchall()
    if not rows:
        raise core.Error('الفترة: لا توجد سجلات تأمينات معتمدة لهذه الفترة — اختر فترة فيها سجلات معتمدة',field='period')
    content = _csv(
        ['employee_number', 'employee_name', 'period', 'employee_amount_halalas',
         'employer_amount_halalas', 'reference'],
        [[r['number'], r['name'], period, r['employee_amount'],
          r['employer_amount'], r['reference']] for r in rows])
    total = sum(r['employee_amount'] + r['employer_amount'] for r in rows)
    export_id = _store(c, u, 'gosi_internal', period, None, len(rows), total, content)
    return {'id': export_id, 'rows': len(rows), 'total_halalas': total,
            'official': False}


def snapshot(c, u):
    result = {'statutory_exports': [], 'statutory_checklist': CHECKLIST}
    if u['role'] not in ('admin', 'finance'):
        return result
    result['statutory_exports'] = [dict(r) for r in c.execute(
        'SELECT id,kind,period,run,rows,total_halalas,sha256,status,at,content '
        'FROM statutory_exports WHERE org=? ORDER BY id DESC LIMIT 50', (u['org'],))]
    return result

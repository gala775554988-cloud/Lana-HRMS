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


def prepare_wps(c, u, d):
    """Internal wage-file preparation from a finally-approved payroll run."""
    core.require(u, 'admin', 'finance')
    d = validation.payload(d)
    rid = validation.identifier(d, 'run')
    run = c.execute("SELECT * FROM payroll WHERE org=? AND id=? AND status='approved'",
                    (u['org'], rid)).fetchone()
    if not run:
        raise core.Error('يلزم مسير معتمد نهائيًا قبل تجهيز بيانات حماية الأجور')
    rows = c.execute(
        'SELECT e.number,e.name,l.base,l.allowance,l.deduction,l.net,'
        "COALESCE(b.last4,'') AS iban_last4 FROM payroll_lines l "
        'JOIN employees e ON e.org=l.org AND e.id=l.employee '
        'LEFT JOIN bank_accounts b ON b.org=l.org AND b.employee=l.employee '
        "AND b.status='approved' WHERE l.org=? AND l.run=? ORDER BY e.number",
        (u['org'], rid)).fetchall()
    if not rows:
        raise core.Error('لا توجد سطور رواتب')
    missing = [r['number'] for r in rows if not r['iban_last4']]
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

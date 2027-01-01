"""Work sites as an independent entity and attendance-device registry (RC60).

A work site belongs to a branch; employees are assigned to one current site
with full assignment history, and attendance rows may carry the site they
were recorded at. Devices (fingerprint/face/card/mobile) are registered
against a site; punch files use the documented CSV template
``employee_number,day,arrival,departure`` and flow through the existing
reviewed import pipeline (integrations.preview/apply) tagged with the
device. No live device protocol is claimed: sync is file-based and every
batch stays reviewable before it touches attendance.
"""
import sqlite3

import core
import validation
import workforce

SCHEMA = '''
CREATE TABLE IF NOT EXISTS work_sites(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,branch INTEGER NOT NULL,code TEXT NOT NULL,name TEXT NOT NULL,city TEXT NOT NULL,address TEXT NOT NULL DEFAULT '',active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),UNIQUE(org,id),UNIQUE(org,code),FOREIGN KEY(org,branch) REFERENCES branches(org,id));
CREATE TABLE IF NOT EXISTS employee_work_sites(org INTEGER NOT NULL,employee INTEGER NOT NULL,site INTEGER NOT NULL,assigned_by INTEGER NOT NULL REFERENCES users(id),at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,employee),FOREIGN KEY(org,employee) REFERENCES employees(org,id),FOREIGN KEY(org,site) REFERENCES work_sites(org,id));
CREATE TABLE IF NOT EXISTS employee_work_site_history(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,site INTEGER NOT NULL,actor INTEGER NOT NULL REFERENCES users(id),at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,FOREIGN KEY(org,employee) REFERENCES employees(org,id),FOREIGN KEY(org,site) REFERENCES work_sites(org,id));
CREATE TABLE IF NOT EXISTS attendance_devices(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,site INTEGER NOT NULL,code TEXT NOT NULL,name TEXT NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('fingerprint','face','card','mobile','other')),serial TEXT NOT NULL DEFAULT '',status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','inactive','maintenance')),last_sync_at TEXT,last_sync_rows INTEGER NOT NULL DEFAULT 0,created_by INTEGER NOT NULL REFERENCES users(id),UNIQUE(org,id),UNIQUE(org,code),FOREIGN KEY(org,site) REFERENCES work_sites(org,id));
'''

DEVICE_KINDS = ('fingerprint', 'face', 'card', 'mobile', 'other')
DEVICE_STATUSES = ('active', 'inactive', 'maintenance')


def _branch(c, u, branch_id):
    row = c.execute('SELECT * FROM branches WHERE org=? AND id=?',
                    (u['org'], branch_id)).fetchone()
    if not row:
        raise core.Error('الفرع غير موجود')
    return row


def site_row(c, u, site_id, active=False):
    row = c.execute('SELECT * FROM work_sites WHERE org=? AND id=?'
                    + (' AND active=1' if active else ''),
                    (u['org'], site_id)).fetchone()
    if not row:
        raise core.Error('موقع العمل غير موجود أو غير مفعّل')
    return row


def create_site(c, u, d):
    core.require(u, 'admin', 'hr')
    d = validation.payload(d)
    branch = _branch(c, u, validation.identifier(d, 'branch'))
    code = validation.text(d, 'code', limit=30).upper()
    try:
        i = c.execute(
            'INSERT INTO work_sites(org,branch,code,name,city,address) VALUES (?,?,?,?,?,?)',
            (u['org'], branch['id'], code, validation.text(d, 'name'),
             validation.text(d, 'city'),
             validation.text(d, 'address', limit=300, required=False))).lastrowid
    except sqlite3.IntegrityError:
        raise core.Error('رمز موقع العمل مستخدم مسبقًا')
    core.audit(c, u, 'work_site.created', {'id': i, 'branch': branch['id']})
    return i


def update_site(c, u, d):
    core.require(u, 'admin', 'hr')
    d = validation.payload(d)
    row = site_row(c, u, validation.identifier(d))
    branch = _branch(c, u, validation.identifier(d, 'branch', required=False,
                                                default=row['branch']))
    c.execute(
        'UPDATE work_sites SET branch=?,name=?,city=?,address=?,active=? '
        'WHERE org=? AND id=?',
        (branch['id'], validation.text(d, 'name', required=False, default=row['name']),
         validation.text(d, 'city', required=False, default=row['city']),
         validation.text(d, 'address', limit=300, required=False, default=row['address']),
         int(validation.boolean(d, 'active', required=False, default=bool(row['active']))),
         u['org'], row['id']))
    core.audit(c, u, 'work_site.updated', {'id': row['id']})
    return row['id']


def assign_employee(c, u, d):
    core.require(u, 'admin', 'hr')
    d = validation.payload(d)
    e = workforce.employee(c, u, validation.identifier(d, 'employee'), True)
    site = site_row(c, u, validation.identifier(d, 'site'), active=True)
    c.execute(
        'INSERT INTO employee_work_sites(org,employee,site,assigned_by) VALUES (?,?,?,?) '
        'ON CONFLICT(org,employee) DO UPDATE SET site=excluded.site,'
        'assigned_by=excluded.assigned_by,at=CURRENT_TIMESTAMP',
        (u['org'], e['id'], site['id'], u['id']))
    c.execute('INSERT INTO employee_work_site_history(org,employee,site,actor) '
              'VALUES (?,?,?,?)', (u['org'], e['id'], site['id'], u['id']))
    core.audit(c, u, 'work_site.assigned', {'employee': e['id'], 'site': site['id']})
    return e['id']


def create_device(c, u, d):
    core.require(u, 'admin', 'hr')
    d = validation.payload(d)
    site = site_row(c, u, validation.identifier(d, 'site'), active=True)
    code = validation.text(d, 'code', limit=30).upper()
    try:
        i = c.execute(
            'INSERT INTO attendance_devices(org,site,code,name,kind,serial,status,created_by) '
            'VALUES (?,?,?,?,?,?,?,?)',
            (u['org'], site['id'], code, validation.text(d, 'name'),
             validation.choice(d, 'kind', DEVICE_KINDS),
             validation.text(d, 'serial', limit=100, required=False),
             validation.choice(d, 'status', DEVICE_STATUSES, required=False, default='active'),
             u['id'])).lastrowid
    except sqlite3.IntegrityError:
        raise core.Error('رمز الجهاز مستخدم مسبقًا')
    core.audit(c, u, 'attendance_device.created', {'id': i, 'site': site['id']})
    return i


def update_device(c, u, d):
    core.require(u, 'admin', 'hr')
    d = validation.payload(d)
    row = device_row(c, u, validation.identifier(d))
    site = site_row(c, u, validation.identifier(d, 'site', required=False,
                                                default=row['site']), active=True)
    c.execute(
        'UPDATE attendance_devices SET site=?,name=?,kind=?,serial=?,status=? '
        'WHERE org=? AND id=?',
        (site['id'], validation.text(d, 'name', required=False, default=row['name']),
         validation.choice(d, 'kind', DEVICE_KINDS, required=False, default=row['kind']),
         validation.text(d, 'serial', limit=100, required=False, default=row['serial']),
         validation.choice(d, 'status', DEVICE_STATUSES, required=False,
                           default=row['status']),
         u['org'], row['id']))
    core.audit(c, u, 'attendance_device.updated', {'id': row['id']})
    return row['id']


def device_row(c, u, device_id, active=False):
    row = c.execute('SELECT * FROM attendance_devices WHERE org=? AND id=?'
                    + (" AND status='active'" if active else ''),
                    (u['org'], device_id)).fetchone()
    if not row:
        raise core.Error('جهاز البصمة غير موجود أو غير مفعّل')
    return row


def snapshot(c, u):
    result = {'work_sites': [], 'employee_work_sites': [],
              'employee_work_site_history': [], 'attendance_devices': []}
    if u['role'] in ('admin', 'hr'):
        result['work_sites'] = [dict(r) for r in c.execute(
            'SELECT s.*,b.name AS branch_name,(SELECT COUNT(*) FROM employee_work_sites a '
            'WHERE a.org=s.org AND a.site=s.id) AS employees FROM work_sites s '
            'JOIN branches b ON b.org=s.org AND b.id=s.branch WHERE s.org=? ORDER BY s.id',
            (u['org'],))]
        result['attendance_devices'] = [dict(r) for r in c.execute(
            'SELECT d.*,s.name AS site_name FROM attendance_devices d '
            'JOIN work_sites s ON s.org=d.org AND s.id=d.site WHERE d.org=? ORDER BY d.id',
            (u['org'],))]
        result['employee_work_site_history'] = [dict(r) for r in c.execute(
            'SELECT h.employee,e.name,h.site,s.name AS site_name,h.at '
            'FROM employee_work_site_history h '
            'JOIN employees e ON e.org=h.org AND e.id=h.employee '
            'JOIN work_sites s ON s.org=h.org AND s.id=h.site '
            'WHERE h.org=? ORDER BY h.id DESC LIMIT 100', (u['org'],))]
    if u['role'] in ('admin', 'hr', 'employee'):
        own = ' AND a.employee=?' if u['role'] == 'employee' else ''
        args = (u['org'], u['employee']) if own else (u['org'],)
        result['employee_work_sites'] = [dict(r) for r in c.execute(
            'SELECT a.employee,e.name,a.site,s.name AS site_name,s.code AS site_code,'
            'b.name AS branch_name,a.at FROM employee_work_sites a '
            'JOIN employees e ON e.org=a.org AND e.id=a.employee '
            'JOIN work_sites s ON s.org=a.org AND s.id=a.site '
            'JOIN branches b ON b.org=s.org AND b.id=s.branch WHERE a.org=?' + own
            + ' ORDER BY e.id', args)]
    return result

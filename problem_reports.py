"""Internal problem reports («بلّغ عن مشكلة», item 25).

Any signed-in role files a short report from the topbar; it lands in an
org-scoped table, notifies the organization's system admins through the
existing internal notices (automation_notices, shown in the notifications
centre/page), and is listed for system admins only on the security page
with a status workflow (new -> in_progress -> closed). No external mail.

Reporter identity (org, user, employee, effective role) and the timestamp
come from the server session/request only; the client supplies just the
description, an optional category and the current SPA page key, which is
whitelisted server-side. The table carries ``org`` so PostgreSQL RLS
classifies it with the standard tenant policy (postgres_rls.classify).
"""
import access
import core
import role_scope
import validation

SCHEMA = '''
CREATE TABLE IF NOT EXISTS problem_reports(
 id INTEGER PRIMARY KEY,
 org INTEGER NOT NULL REFERENCES organizations(id),
 user_id INTEGER NOT NULL REFERENCES users(id),
 employee INTEGER,
 role TEXT NOT NULL,
 page TEXT NOT NULL DEFAULT '',
 category TEXT NOT NULL DEFAULT 'other'
  CHECK(category IN ('bug','slow','data','suggestion','other')),
 description TEXT NOT NULL CHECK(length(description) BETWEEN 1 AND 2000),
 status TEXT NOT NULL DEFAULT 'new'
  CHECK(status IN ('new','in_progress','closed')),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(org,id),
 FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE INDEX IF NOT EXISTS problem_reports_org_status
 ON problem_reports(org,status,id);
'''

CATEGORIES = ('bug', 'slow', 'data', 'suggestion', 'other')
CATEGORY_LABELS = {
    'bug': 'عطل', 'slow': 'بطء', 'data': 'بيانات',
    'suggestion': 'اقتراح', 'other': 'أخرى',
}
STATUSES = ('new', 'in_progress', 'closed')
STATUS_LABELS = {
    'new': 'جديد', 'in_progress': 'قيد المعالجة', 'closed': 'مغلق',
}
DESCRIPTION_LIMIT = 2000


def _is_admin(c, u):
    return role_scope.persona(c, u) == 'admin'


def _require_admin(c, u):
    if not _is_admin(c, u):
        raise access.Denied(
            'قائمة بلاغات المشاكل لمدير النظام فقط')


def _admin_ids(c, org, exclude_user_id):
    """Active system-admin user ids in the org (never another org's)."""
    return [r[0] for r in c.execute(
        "SELECT u.id FROM users u WHERE u.org=? AND u.id!=? AND "
        "(u.system_role='admin' OR "
        "(u.system_role IS NULL AND u.role='admin')) AND "
        "NOT EXISTS(SELECT 1 FROM account_controls ac "
        "WHERE ac.org=u.org AND ac.user_id=u.id AND ac.disabled=1)",
        (org, exclude_user_id))]


def submit(c, u, d):
    """File a report as the signed-in user; notify org system admins."""
    d = validation.payload(d)
    raw = d.get('description')
    if not isinstance(raw, str) or not raw.strip():
        raise core.Error(
            'وصف المشكلة إلزامي: اكتب وصفًا قصيرًا للمشكلة في حقل '
            'الوصف قبل الإرسال')
    description = raw.strip()
    if len(description) > DESCRIPTION_LIMIT:
        raise core.Error(
            'وصف المشكلة أطول من المسموح (%d حرفًا كحد أقصى)؛ '
            'قصّر الوصف وحاول مجددًا' % DESCRIPTION_LIMIT)
    category = d.get('category') or 'other'
    if category not in CATEGORIES:
        raise core.Error(
            'نوع المشكلة: اختر عطلًا أو بطئًا أو بيانات '
            'أو اقتراحًا')
    # Current page is client-known (SPA); accept only known page keys.
    page = d.get('page')
    if page not in role_scope.ALL_PAGES:
        page = ''
    role = role_scope.persona(c, u)
    report_id = c.execute(
        'INSERT INTO problem_reports'
        '(org,user_id,employee,role,page,category,description) '
        'VALUES (?,?,?,?,?,?,?)',
        (u['org'], u['id'], u['employee'], role, page, category,
         description)).lastrowid
    reporter = c.execute(
        'SELECT COALESCE(e.name,u.username) FROM users u '
        'LEFT JOIN employees e ON e.org=u.org AND e.id=u.employee '
        'WHERE u.org=? AND u.id=?', (u['org'], u['id'])).fetchone()[0]
    message = 'بلاغ مشكلة جديد #%d من %s (%s)%s' % (
        report_id, reporter, role_scope.PERSONA_LABELS.get(role, role),
        (' — صفحة ' + page) if page else '')
    for admin_id in _admin_ids(c, u['org'], u['id']):
        c.execute(
            'INSERT INTO automation_notices'
            '(org,recipient,kind,target,event_key,message) '
            'VALUES (?,?,?,?,?,?) '
            'ON CONFLICT(org,recipient,kind,target,event_key) DO NOTHING',
            (u['org'], admin_id, 'problem_report', report_id,
             'created', message))
    core.audit(c, u, 'problem_report.created',
               {'id': report_id, 'category': category, 'page': page,
                'role': role})
    return {'id': report_id, 'message': 'تم إرسال بلاغك'}


def _rows(c, org, limit=200):
    rows = []
    for r in c.execute(
            'SELECT p.id,p.user_id,p.employee,p.role,p.page,p.category,'
            'p.description,p.status,p.created_at,p.updated_at,'
            'u.username,e.name AS employee_name '
            'FROM problem_reports p '
            'JOIN users u ON u.org=p.org AND u.id=p.user_id '
            'LEFT JOIN employees e ON e.org=p.org AND e.id=p.employee '
            'WHERE p.org=? ORDER BY p.id DESC LIMIT ?',
            (org, limit)):
        row = dict(r)
        row['role_label'] = role_scope.PERSONA_LABELS.get(
            row['role'], row['role'])
        row['category_label'] = CATEGORY_LABELS.get(
            row['category'], row['category'])
        row['status_label'] = STATUS_LABELS.get(
            row['status'], row['status'])
        row['reporter_name'] = row['employee_name'] or row['username']
        rows.append(row)
    return rows


def list_reports(c, u, d=None):
    """Admin-only report list for the caller's org (403 otherwise)."""
    _require_admin(c, u)
    return _rows(c, u['org'])


def set_status(c, u, d):
    """Admin-only status change: new / in_progress / closed."""
    _require_admin(c, u)
    d = validation.payload(d)
    report_id = validation.identifier(d)
    status = d.get('status')
    if status not in STATUSES:
        raise core.Error(
            'حالة البلاغ: اختر جديد أو قيد المعالجة أو مغلق')
    row = c.execute(
        'SELECT status FROM problem_reports WHERE org=? AND id=?',
        (u['org'], report_id)).fetchone()
    if not row:
        raise core.Error('البلاغ غير موجود في منشأتك')
    c.execute(
        'UPDATE problem_reports SET status=?,'
        'updated_at=CURRENT_TIMESTAMP WHERE org=? AND id=?',
        (status, u['org'], report_id))
    core.audit(c, u, 'problem_report.status',
               {'id': report_id, 'from': row[0], 'to': status})
    return {'id': report_id, 'status': status,
            'status_label': STATUS_LABELS[status]}


def snapshot(c, u):
    """Admin-section payload; absent entirely for every other role."""
    if not _is_admin(c, u):
        return {}
    return {'problem_reports': _rows(c, u['org'])}

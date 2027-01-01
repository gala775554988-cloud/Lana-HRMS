"""Role scope from the roots: each persona sees only its own pages/sections.

The server is the guard. Bootstrap publishes the allowed page list, the
state-section endpoint refuses sections outside the persona, and global
search only returns pages the persona may open. Admin sees everything.
Supervisor/manager derive from the real org chart (direct reports /
manages a supervisor), matching the PR #40 dashboard boards.
"""
import os

import text_search

ALL_PAGES = (
    'home', 'selfService', 'notices',
    'employees', 'archive', 'contracts', 'personnel', 'structure', 'hospitals',
    'compliance',
    'documents', 'benefits', 'discipline', 'exits',
    'payroll', 'payslips', 'banking', 'insurance', 'employerCosts',
    'ledger', 'costing', 'grades', 'planning', 'loans', 'accounts',
    'expenses',
    'attendance', 'attendanceRequests', 'shifts', 'worktime', 'leave',
    'leavePolicy',
    'reviewInbox', 'approvals', 'flex', 'tasks', 'assets',
    'recruitment', 'performance', 'training', 'reports',
    'saas', 'itAdmin', 'organization', 'branding', 'users', 'access',
    'security', 'automation', 'integrations',
)

_EMPLOYEE = (
    'home', 'selfService', 'notices', 'leave', 'attendanceRequests',
    'payslips', 'banking', 'loans', 'accounts', 'expenses', 'tasks',
    'documents', 'benefits', 'training', 'flex',
)
_SUPERVISOR = _EMPLOYEE + (
    'employees', 'hospitals', 'compliance', 'attendance', 'approvals', 'reviewInbox', 'performance',
    'assets',
)
_MANAGER = _SUPERVISOR + (
    'structure', 'personnel', 'planning', 'reports', 'discipline',
    'contracts',
)
_HR = (
    'home', 'selfService', 'notices', 'employees', 'archive', 'contracts', 'personnel',
    'structure', 'hospitals', 'compliance', 'documents', 'benefits', 'discipline', 'exits',
    'grades', 'planning', 'attendance', 'attendanceRequests', 'shifts',
    'worktime', 'leave', 'leavePolicy', 'reviewInbox', 'approvals',
    'flex', 'tasks', 'assets', 'recruitment', 'performance', 'training',
    'reports', 'integrations', 'access',
)
_HR_MANAGER = _HR + (
    'payroll', 'payslips', 'banking', 'insurance', 'employerCosts',
    'loans', 'accounts', 'expenses',
)
_PAYROLL = (
    'home', 'notices', 'selfService', 'hospitals', 'compliance', 'payroll', 'payslips', 'banking',
    'insurance', 'reports', 'tasks', 'documents', 'flex',
)
_FINANCE = (
    'home', 'selfService', 'notices', 'employees', 'hospitals', 'compliance', 'payroll', 'payslips', 'banking',
    'insurance', 'employerCosts', 'ledger', 'costing', 'grades',
    'planning', 'loans', 'accounts', 'expenses', 'reviewInbox',
    'approvals', 'tasks', 'reports', 'saas',
)

PERSONA_PAGES = {
    'admin': ALL_PAGES,
    'hr': _HR,
    'hr_manager': _HR_MANAGER,
    'finance': _FINANCE,
    'payroll': _PAYROLL,
    'manager': _MANAGER,
    'supervisor': _SUPERVISOR,
    'employee': _EMPLOYEE,
}

# Sidebar simplification (owner decision 2026-12-26, audit classification):
# these pages are hidden from the sidebar by default only. They stay in
# allowed_pages, reachable via global search (Ctrl+K), home services and
# parent pages, and every server guard is unchanged. An explicit
# visibility-matrix "show" rule for the role overrides the default and
# puts the page back in the menu; a matrix "hide" still removes access
# entirely (hidden_pages). Admin menu: 48 - 19 - saas (while disabled)
# = 28 visible.
MENU_HIDDEN_DEFAULT = (
    'archive', 'personnel', 'benefits', 'discipline', 'exits',
    'employerCosts', 'ledger', 'costing', 'grades', 'planning',
    'accounts', 'shifts', 'worktime', 'leavePolicy', 'approvals',
    'itAdmin', 'branding', 'automation', 'integrations',
)


def menu_pages_for(persona_key, allowed, rules=None):
    """Sidebar-visible subset of allowed pages for a persona.

    Default-hidden pages drop out unless the visibility matrix has an
    explicit show rule for them. Pages added by a grant (not in the
    persona list) always show: a grant means the person needs it.
    SaaS stays out of the menu while subscriptions are disabled."""
    rules = rules or {}
    persona_pages = set(PERSONA_PAGES.get(persona_key, ()))
    if persona_key == 'it':
        persona_pages = set(_IT)
    out = []
    for page in allowed:
        if rules.get('page:' + page) is False:
            continue  # explicit matrix hide (admin: menu only)
        if page == 'saas' and os.environ.get('MADAR_SAAS_ENABLED') != '1':
            continue
        if (page in MENU_HIDDEN_DEFAULT and page in persona_pages
                and rules.get('page:' + page) is not True):
            continue
        out.append(page)
    return out


def menu_pages(c, u, _persona=None, _pages=None, _rules=None):
    import permissions
    p = _persona if _persona is not None else persona(c, u)
    rules = _rules if _rules is not None else permissions.visibility_rules(c, u['org'], p)
    pages = _pages if _pages is not None else allowed_pages(c, u, _persona=p)
    return menu_pages_for(p, pages, rules)


PERSONA_LABELS = {
    'admin': 'مدير النظام',
    'hr': 'الموارد البشرية',
    'hr_manager': 'مدير الموارد البشرية',
    'finance': 'المالية',
    'payroll': 'مسؤول الرواتب',
    'manager': 'المدير',
    'supervisor': 'المشرف',
    'employee': 'الموظف',
}

# State sections each page needs; the client lazy-loads exactly these on
# first open and caches them for the session.
PAGE_SECTIONS = {
    'home': (),
    'notices': ('work',),
    # Portal payload lives in work (+people for own requests); tiles
    # lazy-load their own sections, so hr/finance gain no wider data.
    'selfService': ('people', 'work'),
    'employees': ('people',), 'archive': ('people',),
    'contracts': ('people',), 'personnel': ('people',),
    'structure': ('people',), 'hospitals': ('people',), 'compliance': ('people',),
    'grades': ('people',),
    'documents': ('people', 'ops'), 'benefits': ('people', 'talent'),
    'discipline': ('people', 'talent'), 'exits': ('people', 'talent'),
    'recruitment': ('people', 'talent'),
    'performance': ('people', 'talent'), 'training': ('people', 'talent'),
    'planning': ('people', 'talent'),
    'payroll': ('people', 'payroll'), 'payslips': ('people', 'payroll'),
    'banking': ('people', 'payroll'), 'insurance': ('people', 'payroll'),
    'employerCosts': ('people', 'payroll'),
    'ledger': ('people', 'payroll'), 'costing': ('people', 'payroll'),
    'loans': ('people', 'payroll'), 'accounts': ('people', 'payroll'),
    'expenses': ('people', 'ops'), 'assets': ('people', 'ops'),
    'integrations': ('ops',),
    'attendance': ('people', 'time'),
    'attendanceRequests': ('people', 'time'),
    'shifts': ('people', 'time'), 'worktime': ('people', 'time'),
    'leave': ('people', 'time'), 'leavePolicy': ('people', 'time'),
    'reviewInbox': ('people', 'work'), 'approvals': ('people', 'work'),
    'flex': ('people', 'work'), 'tasks': ('people', 'work'),
    'reports': ('people', 'ops'),
    'saas': ('admin',), 'users': ('admin', 'people'),
    'access': ('admin', 'people'), 'security': ('admin',),
    'automation': ('work', 'ops'), 'itAdmin': ('admin',),
    'organization': ('people',), 'branding': (),
}


def explicit_role(u):
    try:
        value = u['system_role']
    except (KeyError, IndexError, TypeError):
        return None
    return value if value in SYSTEM_ROLES else None


def persona(c, u):
    """Effective persona: stored role, refined by the org chart."""
    explicit = explicit_role(u)
    if explicit:
        return explicit
    if u['role'] in ('admin', 'hr', 'finance'):
        return u['role']
    if u['employee'] is None:
        return 'employee'
    # One query regardless of direct-report count (was one per report).
    row = c.execute(
        'SELECT EXISTS(SELECT 1 FROM org_assignments WHERE org=? '
        'AND manager=?), EXISTS(SELECT 1 FROM org_assignments '
        'WHERE org=? AND manager IN (SELECT employee FROM '
        'org_assignments WHERE org=? AND manager=?))',
        (u['org'], u['employee'], u['org'], u['org'],
         u['employee'])).fetchone()
    if not row[0]:
        return 'employee'
    return 'manager' if row[1] else 'supervisor'


def allowed_pages(c, u, _persona=None, _grants=None, _rules=None):
    # _persona/_grants/_rules let one bootstrap compute each once;
    # semantics identical to permissions.grant_pages/hidden_pages.
    p = _persona if _persona is not None else persona(c, u)
    pages = list(PERSONA_PAGES[p])
    import permissions
    grants = _grants if _grants is not None else permissions.grants_for(c, u)
    for permission in grants:
        for page in permissions.CATALOG[permission][1]:
            if page not in pages:
                pages.append(page)
    if p == 'admin':
        hidden = set()
    else:
        rules = _rules if _rules is not None else permissions.visibility_rules(c, u['org'], p)
        hidden = {k[5:] for k, v in rules.items()
                  if k.startswith('page:') and not v}
    order = {page: i for i, page in enumerate(ALL_PAGES)}
    return sorted((page for page in pages if page not in hidden),
                  key=lambda page: order.get(page, len(order)))


def allowed_sections(c, u, _persona=None, _grants=None, _rules=None):
    sections = []
    for page in allowed_pages(c, u, _persona=_persona, _grants=_grants,
                              _rules=_rules):
        for section in PAGE_SECTIONS.get(page, ()):
            if section not in sections:
                sections.append(section)
    return sections


# Dashboard boards an admin may preview as a role. Preview is view-only:
# the client rebuilds sidebar/services/search from these pages, while the
# admin's real permissions and data scope never change.
_IT = (
    'home', 'selfService', 'notices', 'tasks', 'documents', 'flex',
    'reports', 'itAdmin', 'users', 'access', 'security', 'automation',
    'integrations',
)
PREVIEW_VIEWS = {
    'executive': ('admin', 'الإدارة العليا', ALL_PAGES),
    'hr': ('hr', PERSONA_LABELS['hr'], _HR),
    'hr_manager': ('hr_manager', PERSONA_LABELS['hr_manager'],
                   _HR_MANAGER),
    'finance': ('finance', PERSONA_LABELS['finance'], _FINANCE),
    'managers': ('manager', PERSONA_LABELS['manager'], _MANAGER),
    'supervisors': ('supervisor', PERSONA_LABELS['supervisor'],
                    _SUPERVISOR),
    'employees': ('employee', PERSONA_LABELS['employee'], _EMPLOYEE),
    'it': ('it', 'الإدارة التقنية', _IT),
}


def _visibility_by_role(c, org, roles):
    """visibility_rules for several roles in one probe (was one
    savepoint-wrapped query per role on every admin bootstrap)."""
    marks = ','.join('?' * len(roles))
    try:
        c.execute('SAVEPOINT madar_probe')
        try:
            rows = c.execute(
                'SELECT role,key,visible FROM visibility_rules '
                f'WHERE org=? AND role IN ({marks})',
                (org, *roles)).fetchall()
        except Exception:
            c.execute('ROLLBACK TO madar_probe')
            c.execute('RELEASE madar_probe')
            return {role: {} for role in roles}
        c.execute('RELEASE madar_probe')
    except Exception:
        return {role: {} for role in roles}
    out = {role: {} for role in roles}
    for role, key, visible in rows:
        if role in out:
            out[role][key] = bool(visible)
    return out


def preview_roles(c, u, _persona=None):
    """Effective pages per previewable board, admin only.

    Each board's pages are that role's own pages minus whatever the
    visibility matrix hides from that role."""
    if (_persona if _persona is not None else persona(c, u)) != 'admin':
        return {}
    roles = sorted({role for role, _label, _pages in PREVIEW_VIEWS.values()})
    rules_by_role = _visibility_by_role(c, u['org'], roles)
    out = {}
    for view, (role, label, pages) in PREVIEW_VIEWS.items():
        rules = rules_by_role.get(role, {})
        hidden = {k[5:] for k, v in rules.items()
                  if k.startswith('page:') and not v}
        if role == 'admin':
            hidden = set()  # matrix never removes admin access
        allowed = [p for p in pages if p not in hidden]
        out[view] = {'role': role, 'label': label, 'pages': allowed,
                     'menu_pages': menu_pages_for(role, allowed, rules)}
    return out


def scope(c, u):
    """Bootstrap payload: the client renders navigation from this only."""
    import permissions
    p = persona(c, u)
    grants = permissions.grants_for(c, u)
    rules = permissions.visibility_rules(c, u['org'], p)
    # The sidebar is built from this list only, so it must be the
    # effective list: persona pages + extra grants - visibility-hidden
    # pages. Never fall back to the raw persona list.
    pages = allowed_pages(c, u, _persona=p, _grants=grants, _rules=rules)
    sections = []
    for page in pages:
        for section in PAGE_SECTIONS.get(page, ()):
            if section not in sections:
                sections.append(section)
    own_name = ''
    if u['employee']:
        row = c.execute('SELECT name FROM employees WHERE org=? AND id=?',
                        (u['org'], u['employee'])).fetchone()
        own_name = row[0] if row else ''
    return {
        'persona': p,
        'persona_label': PERSONA_LABELS[p],
        # Own name only (no wider data): lets global search offer the
        # employee their own file/services when they search their name.
        'employee_name': own_name,
        # Mirrors saas.enabled() without importing saas (cycle): the
        # client hides the saas page from the menu while subscriptions
        # are not enabled; the page stays in allowed_pages/reachable.
        'saas_enabled': os.environ.get('MADAR_SAAS_ENABLED') == '1',
        'allowed_pages': pages,
        # Sidebar subset (default-hidden pages stay allowed/searchable).
        'menu_pages': menu_pages(c, u, _persona=p, _pages=pages,
                                 _rules=rules),
        'page_sections': {page: list(PAGE_SECTIONS.get(page, ()))
                          for page in pages},
        'state_sections': sections,
        'preview_roles': preview_roles(c, u, _persona=p),
    }


# --- Explicit system roles (owner-controlled) ---------------------------
# users.role stays the coarse base role the domain guards check;
# users.system_role is the owner's explicit choice and wins over the
# org-chart derivation. Payroll maps to the finance base (so payroll
# endpoints and mandatory MFA apply) and is fenced by guard_route.
SYSTEM_ROLES = ('employee', 'supervisor', 'manager', 'hr', 'hr_manager',
                'finance',
                'payroll', 'admin')
BASE_ROLE = {'employee': 'employee', 'supervisor': 'employee',
             'manager': 'employee', 'hr': 'hr', 'hr_manager': 'hr',
             'finance': 'finance',
             'payroll': 'finance', 'admin': 'admin'}
ROLE_DESCRIPTIONS = {
    'employee': ('خدماته الذاتية فقط: ملفه، إجازاته، كشوفه، طلباته، '
                 'مستنداته وإشعاراته',
                 'دليل الموظفين، رواتب غيره، الحضور العام، إدارة النظام'),
    'supervisor': ('خدماته الذاتية + موظفو فريقه المباشر وحضورهم '
                   'وموافقاتهم وأداؤهم وعُهدهم',
                   'الرواتب، التوظيف، الاشتراكات، إدارة النظام'),
    'manager': ('خدماته + فريقه والمشرفون تحته، الهيكل التنظيمي، '
                'العقود، التقارير والتخطيط',
                'الرواتب والمالية، إدارة النظام والمستخدمين'),
    'hr': ('الموظفون والعقود والهيكل والحضور والإجازات والتوظيف '
           'والأداء والتدريب والطلبات والتقارير',
           'الرواتب والمالية والاشتراكات وإدارة النظام'),
    'hr_manager': ('كل الموظفين والموارد البشرية: ملفات وعقود وهيكل '
                   'وحضور وبصمة وإجازات وتوظيف وأداء وتدريب وطلبات '
                   'وموافقات ومنح صلاحيات، + الرواتب كاملة: مسيرات '
                   'وبدلات واستقطاعات وسلف وكشوف وبنوك وتأمينات وحماية '
                   'أجور وتقارير رواتب واعتمادها (مصادقة ثنائية إلزامية)',
                   'إدارة النظام: إعدادات المنشأة والهوية والاشتراكات '
                   'وأمان النظام وتغيير أدوار مدير النظام'),
    'finance': ('الرواتب والكشوف والبنوك والتأمينات والقيود والتكاليف '
                'والسلف والمصروفات والتقارير المالية',
                'التوظيف والإجازات والحضور وإدارة النظام'),
    'payroll': ('مسيرات الرواتب والكشوف والحسابات البنكية والتأمينات '
                'وحماية الأجور وتقارير الرواتب وملفه الذاتي '
                '(مصادقة ثنائية إلزامية)',
                'إدارة الموظفين والحضور والإجازات والقيود وإدارة النظام'),
    'admin': ('كل الصفحات والبيانات وإدارة المستخدمين والأدوار '
              'وإعدادات النظام (مصادقة ثنائية إلزامية)',
              'لا شيء داخل المنشأة'),
}
# Mutation routes a payroll officer may use; everything else is refused
# server-side even though the base role is finance.
PAYROLL_ROUTE_PREFIXES = (
    '/api/payroll', '/api/banking/', '/api/payslips/', '/api/insurance/',
    '/api/exports/wps', '/api/exports/gosi', '/api/hospitals/', '/api/reports/',
    '/api/compliance/',
    '/api/ui/', '/api/account/', '/api/portal/', '/api/employees/profile',
    '/api/approvals/read', '/api/automation/read', '/api/logout',
    '/api/problem-reports/submit',
    '/api/state/',
)


def guard_route(c, u, path):
    """Fence the payroll persona to payroll/self routes."""
    import core
    if persona(c, u) != 'payroll':
        return
    if not any(path == p or path.startswith(p)
               for p in PAYROLL_ROUTE_PREFIXES):
        raise core.Error('مسؤول الرواتب: هذه العملية خارج صلاحيات الدور')


def apply_role(c, actor, target, role):
    """Set a user's explicit system role. Admin only; the last admin and
    the actor's own admin role cannot be removed."""
    import core
    core.require(actor, 'admin')
    if role not in SYSTEM_ROLES:
        raise core.Error('الدور: اختر دورًا صحيحًا من الأدوار الثمانية',field='role')
    current = explicit_role(target) or persona(c, target)
    if target['id'] == actor['id'] and role != 'admin':
        raise core.Error('لا تستطيع تخفيض دورك بنفسك؛ اطلب من مدير نظام آخر')
    if current == 'admin' and role != 'admin':
        admins = c.execute(
            "SELECT count(*) FROM users WHERE org=? AND "
            "(system_role='admin' OR (system_role IS NULL AND role='admin'))",
            (actor['org'],)).fetchone()[0]
        if admins <= 1:
            raise core.Error('لا يمكن إزالة آخر مدير نظام في المنشأة')
    c.execute('UPDATE users SET role=?,system_role=? WHERE org=? AND id=?',
              (BASE_ROLE[role], role, actor['org'], target['id']))
    core.audit(c, actor, 'user.role_changed',
               {'user': target['id'], 'from': current, 'to': role})
    return {'user': target['id'], 'role': role,
            'label': PERSONA_LABELS[role]}


def set_employee_role(c, actor, d):
    """Roles page action: change an employee's system role by employee id."""
    import core
    import validation
    core.require(actor, 'admin')
    d = validation.payload(d)
    employee_id = validation.identifier(d, 'employee')
    role = d.get('role')
    target = c.execute('SELECT id,org,username,role,employee,system_role '
                       'FROM users WHERE org=? AND employee=?',
                       (actor['org'], employee_id)).fetchone()
    if not target:
        raise core.Error('لا يوجد حساب دخول لهذا الموظف بعد؛ '
                         'أدخل رقم هويته في ملفه لإنشاء الحساب')
    return apply_role(c, actor, target, role)


def _manager_sets(c, org):
    managers = {r[0] for r in c.execute(
        'SELECT DISTINCT manager FROM org_assignments '
        'WHERE org=? AND manager IS NOT NULL', (org,))}
    grand = {r[0] for r in c.execute(
        'SELECT DISTINCT manager FROM org_assignments WHERE org=? '
        'AND employee IN (SELECT DISTINCT manager FROM org_assignments '
        'WHERE org=? AND manager IS NOT NULL)', (org, org))}
    return managers, grand


def _role_of(emp, base, explicit, managers, grand):
    if explicit in SYSTEM_ROLES:
        return explicit
    if base in ('admin', 'hr', 'finance'):
        return base
    if base is None:
        return None
    if emp in grand:
        return 'manager'
    if emp in managers:
        return 'supervisor'
    return 'employee'


SEARCH_LIMIT = 20


def search_employees(c, u, d):
    """Search-first employee picker for roles/grants: never dumps the
    whole directory. Max 20 rows per page, server-side pagination,
    filters by text (name/number/username), department and role.
    SQL does the paging; effective roles resolve for the page only."""
    import core
    import validation
    if persona(c, u) not in ('admin', 'hr', 'hr_manager'):
        raise core.Error('لا تملك الصلاحية')
    d = validation.payload(d or {})
    # Tolerant Arabic/Latin folding (أإآ/ة/ى, diacritics, tatweel, case):
    # LIKE cannot fold, so text matching happens in Python over the
    # org/department-scoped candidates below; SQL keeps scope authority.
    q = text_search.normalize(str(d.get('q') or '').strip()[:80])
    department = str(d.get('department') or '').strip()[:80]
    role = d.get('role') or ''
    if role and role not in SYSTEM_ROLES and role != 'none':
        raise core.Error('الدور: اختر دورًا صحيحًا من الأدوار الثمانية',field='role')
    try:
        page = max(1, int(d.get('page') or 1))
    except (TypeError, ValueError):
        page = 1
    where = ['e.org=?']
    args = [u['org']]
    if department:
        where.append('e.department=?')
        args.append(department)
    managers, grand = _manager_sets(c, u['org'])
    base_sql = ('FROM employees e LEFT JOIN users u '
                'ON u.org=e.org AND u.employee=e.id WHERE '
                + ' AND '.join(where))
    if role or q:
        ids = [r[0] for r in c.execute(
            'SELECT e.id,u.role,u.system_role,e.name,e.number,'
            'u.username ' + base_sql + ' ORDER BY e.id', args)
            if (not q or text_search.matches(q, r[3], r[4], r[5]))
            and (not role
                 or (_role_of(r[0], r[1], r[2], managers, grand)
                     or 'none') == role)]
        total = len(ids)
        pages = max(1, (total + SEARCH_LIMIT - 1) // SEARCH_LIMIT)
        page = min(page, pages)
        page_ids = ids[(page - 1) * SEARCH_LIMIT:page * SEARCH_LIMIT]
        if not page_ids:
            return {'rows': [], 'total': total, 'page': page,
                    'pages': pages, 'limit': SEARCH_LIMIT}
        marks = ','.join('?' * len(page_ids))
        rows = [dict(r) for r in c.execute(
            'SELECT e.id,e.number,e.name,e.department,e.active,'
            'u.id AS user_id,u.username,u.role,u.system_role '
            'FROM employees e LEFT JOIN users u '
            'ON u.org=e.org AND u.employee=e.id '
            f'WHERE e.org=? AND e.id IN ({marks}) ORDER BY e.id',
            [u['org'], *page_ids])]
    else:
        total = c.execute('SELECT count(*) ' + base_sql,
                          args).fetchone()[0]
        pages = max(1, (total + SEARCH_LIMIT - 1) // SEARCH_LIMIT)
        page = min(page, pages)
        rows = [dict(r) for r in c.execute(
            'SELECT e.id,e.number,e.name,e.department,e.active,'
            'u.id AS user_id,u.username,u.role,u.system_role '
            + base_sql + ' ORDER BY e.id LIMIT ? OFFSET ?',
            [*args, SEARCH_LIMIT, (page - 1) * SEARCH_LIMIT])]
    for item in rows:
        item['effective_role'] = _role_of(
            item['id'], item.pop('role'), item['system_role'],
            managers, grand)
        item['explicit'] = bool(item.pop('system_role'))
        item['role_label'] = (PERSONA_LABELS[item['effective_role']]
                              if item['effective_role'] else 'بدون حساب')
    return {'rows': rows, 'total': total, 'page': page,
            'pages': pages, 'limit': SEARCH_LIMIT}


def overview(c, u):
    """Roles & permissions page payload (admin/HR). Employee rows are
    NOT included: the picker searches via search_employees so a
    1600-employee org never ships its whole directory in state."""
    import core
    if persona(c, u) not in ('admin', 'hr', 'hr_manager'):
        raise core.Error('لا تملك الصلاحية')
    roles = [{'key': key, 'label': PERSONA_LABELS[key],
              'pages': len(PERSONA_PAGES[key]),
              'sees': ROLE_DESCRIPTIONS[key][0],
              'hidden': ROLE_DESCRIPTIONS[key][1]}
             for key in SYSTEM_ROLES]
    total = c.execute('SELECT count(*) FROM employees WHERE org=?',
                      (u['org'],)).fetchone()[0]
    # Department dictionary changes rarely; 30s process cache, keyed
    # by database fingerprint + org (core.cache_*), never shared
    # across tenants. Total above stays live.
    import core
    departments = core.cache_get(c, 'departments', u['org'])
    if departments is None:
        departments = [r[0] for r in c.execute(
            'SELECT DISTINCT department FROM employees WHERE org=? '
            'ORDER BY department', (u['org'],))]
        core.cache_put(c, 'departments', u['org'], departments)
    return {'roles_overview': roles, 'role_employees': [],
            'employee_total': total, 'employee_departments': departments}


# --- Hierarchical data scope (Jisr-style subtree) -----------------------
def direct_reports(c, org, employee):
    if employee is None:
        return []
    return [r[0] for r in c.execute(
        'SELECT employee FROM org_assignments WHERE org=? AND manager=?',
        (org, employee))]


def subtree(c, org, employee):
    """All descendants under employee (full hierarchy), cycle-safe."""
    children = {}
    for emp, mgr in c.execute(
            'SELECT employee,manager FROM org_assignments '
            'WHERE org=? AND manager IS NOT NULL', (org,)):
        children.setdefault(mgr, []).append(emp)
    seen, queue = set(), list(children.get(employee, []))
    while queue:
        cur = queue.pop()
        if cur in seen or cur == employee:
            continue
        seen.add(cur)
        queue.extend(children.get(cur, []))
    return seen


def scope_employee_ids(c, u, _persona=None, _grants=None, permission=None):
    """Employee ids whose data this user may see, or None for all.

    employee: self only. supervisor: self + direct reports.
    manager: self + full subtree. admin/hr/finance/payroll: all
    (their pages/routes are fenced separately)."""
    p = _persona if _persona is not None else persona(c, u)
    if p in ('admin', 'hr', 'hr_manager', 'finance', 'payroll'):
        return None
    own = u['employee']
    if own is None:
        return set()
    if p == 'supervisor':
        scope = {own, *direct_reports(c, u['org'], own)}
    elif p == 'manager':
        scope = {own, *subtree(c, u['org'], own)}
    else:
        scope = {own}
    # A grant widens data scope ONLY for its own permission.  The old
    # widest-scope rule let one unrelated 'all' grant (e.g. attendance)
    # expose the whole employee directory, photos and leave balances.
    if permission:
        if _grants is None:
            import permissions
            _grants = permissions.grants_for(c, u)
        perms = (permission,) if isinstance(permission, str) else permission
        scopes = {_grants[p] for p in perms if p in _grants}
        if 'all' in scopes:
            return None
        if 'team' in scopes:
            scope |= subtree(c, u['org'], own)
    return scope


_ID_LIST_KEYS = {'employees', 'task_candidates', 'team', 'role_employees',
                'employee_picker', 'picker_employees'}
_EXEMPT_KEYS = {'branches',
                'departments', 'positions', 'shifts', 'forms'}


def _row_in_scope(c, u, key, row, scope):
    if not isinstance(row, dict):
        return True
    if key in _ID_LIST_KEYS:
        return row.get('id') in scope
    if isinstance(row.get('employee'), int):
        return row['employee'] in scope
    if isinstance(row.get('employee_id'), int):
        return row['employee_id'] in scope
    if isinstance(row.get('assignee'), int):
        return row['assignee'] in scope or row.get('issuer') == u['id']
    if isinstance(row.get('principal'), int) or \
            isinstance(row.get('substitute'), int):
        return row.get('principal') in scope or \
            row.get('substitute') in scope
    return True


def filter_state(c, u, data, _persona=None, _grants=None):
    """Server-side subtree filter for supervisor/manager state payloads.

    Producers run widened (hr proxy) so team rows exist; every row that
    references an employee outside the scope is dropped here, in every
    section (employees, attendance, leave, approvals, reports data)."""
    p = _persona if _persona is not None else persona(c, u)
    if _grants is None:
        import permissions
        _grants = permissions.grants_for(c, u)
    if p not in ('supervisor', 'manager') and not _grants:
        return data
    scope = scope_employee_ids(c, u, _persona=p, _grants=_grants)
    # Per-key grant scopes: a permission widens only its own data keys.
    _KEY_PERMS = (
        (('employees', 'residency_alerts', 'employee_picker',
          'picker_employees'), ('employees.view', 'accounts.manage')),
        (('requests', 'approvals', 'review_inbox', 'routed_requests'),
         ('approvals.act',)),
        (('payroll', 'payslips', 'loans', 'banking', 'insurance',
          'adjustments', 'costing', 'accounting'),
         ('payroll.view', 'payroll.edit', 'payroll.approve',
          'adjustments.manage')),
        (('attendance', 'shifts', 'leave_balances', 'worktime'),
         ('attendance.manage',)),
        (('documents', 'letters'), ('documents.manage',)),
        (('forms', 'custom_requests'), ('requests.manage',)),
        (('reports',), ('reports.view',)),
    )
    def _key_scope(key):
        for names, perms in _KEY_PERMS:
            if key in names or any(key.startswith(n + '_') for n in names):
                return scope_employee_ids(c, u, _persona=p,
                                          _grants=_grants, permission=perms)
        return scope
    if scope is not None:
        # Org-wide producers dragged in by a shared section must not leak
        # to a subtree/grant-scoped user (recruitment, outbox, imports,
        # statutory file contents).
        for key in ('candidates','interviews','job_offers','vacancies',
                    'onboarding_tasks','recruiters','notify_outbox',
                    'notify_channels','notify_templates',
                    'attendance_imports','integration_plans',
                    'statutory_exports'):
            if isinstance(data.get(key), list):
                data = {**data, key: []}
    out = {}
    for key, value in data.items():
        if key == 'routed_requests' and isinstance(value, dict):
            routed = {}
            for kind, targets in value.items():
                if scope is None:
                    routed[kind] = list(targets)
                    continue
                table = 'requests' if kind == 'leave' else 'loans'
                # One batched lookup per kind (was one query per
                # pending routed request), chunked for bind limits.
                owners = {}
                targets = list(targets)
                for i in range(0, len(targets), 400):
                    chunk = targets[i:i + 400]
                    marks = ','.join('?' * len(chunk))
                    for row_id, employee in c.execute(
                            f'SELECT id,employee FROM {table} '
                            f'WHERE org=? AND id IN ({marks})',
                            (u['org'], *chunk)):
                        owners[row_id] = employee
                ks = _key_scope('routed_requests')
                routed[kind] = [t for t in targets
                                if ks is None or owners.get(t) in ks]
            out[key] = routed
        elif isinstance(value, list) and key not in _EXEMPT_KEYS:
            ks = _key_scope(key)
            if ks is None:
                out[key] = value
            elif key == 'payroll':
                # Org-wide payroll aggregates have no owner row; a
                # scoped grant must not receive run totals for all.
                out[key] = []
            else:
                out[key] = [row for row in value
                            if _row_in_scope(c, u, key, row, ks)]
        else:
            out[key] = value
    return out

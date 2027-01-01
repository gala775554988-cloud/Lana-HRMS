"""Extra permission grants + per-role visibility matrix (Jisr-style).

Grants: HR manager (or admin) grants specific extra permissions to one
or many employees with a data scope (own/team/all). They apply
server-side immediately: pages appear, routes open, data scope widens.
HR cannot grant system-admin or grant to themselves; admin grants all.

Visibility: system admin shows/hides any page, employee-file section/
field, or sensitive action per role. Hidden fields never reach the API;
hidden pages are refused. Admin is never hidden from anything.
"""
import core

SCHEMA = '''
CREATE TABLE IF NOT EXISTS permission_grants(org INTEGER NOT NULL,user_id INTEGER NOT NULL REFERENCES users(id),permission TEXT NOT NULL,scope TEXT NOT NULL DEFAULT 'team' CHECK(scope IN ('own','team','all')),granted_by INTEGER NOT NULL REFERENCES users(id),created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,user_id,permission));
CREATE TABLE IF NOT EXISTS visibility_rules(org INTEGER NOT NULL,role TEXT NOT NULL,key TEXT NOT NULL,visible INTEGER NOT NULL DEFAULT 1,updated_by INTEGER NOT NULL REFERENCES users(id),updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,role,key));
'''

# permission -> (label, pages, route prefixes, proxy base role)
CATALOG = {
    'payroll.view': ('عرض الرواتب والكشوف', ('payroll', 'payslips'),
                     (), 'finance'),
    'payroll.edit': ('إنشاء/تعديل مسيرات الرواتب', ('payroll',),
                     ('/api/payroll',), 'finance'),
    'payroll.approve': ('اعتماد الرواتب وحماية الأجور',
                        ('payroll', 'banking', 'insurance'),
                        ('/api/payroll/review', '/api/payroll/approve-final',
                         '/api/banking/', '/api/payslips/',
                         '/api/insurance/', '/api/exports/wps',
                         '/api/exports/gosi'), 'finance'),
    'attendance.manage': ('البصمة والحضور والورديات',
                          ('attendance', 'shifts', 'attendanceRequests'),
                          ('/api/attendance', '/api/shifts',
                           '/api/attendance-requests/', '/api/shifts/assign',
                           '/api/worktime/'), 'hr'),
    'adjustments.manage': ('الإضافات والخصومات', ('payroll',),
                           ('/api/payroll/adjustment',), 'finance'),
    'approvals.act': ('الموافقات', ('approvals', 'reviewInbox'),
                      ('/api/approvals/decide', '/api/approvals/bulk',
                       '/api/forms/decide'), 'hr'),
    'requests.manage': ('إدارة الطلبات المخصصة', ('flex',),
                        ('/api/forms/save', '/api/forms/examples'), 'hr'),
    'reports.view': ('التقارير', ('reports',),
                     ('/api/reports/',), 'hr'),
    'documents.manage': ('المستندات والخطابات', ('documents',),
                         ('/api/documents/',), 'hr'),
    'employees.view': ('عرض دليل الموظفين', ('employees',), (), 'hr'),
    'accounts.manage': ('عرض وتعديل بيانات حسابات الموظفين',
                        ('employees',),
                        ('/api/activation/', '/api/account-admin/'), 'hr'),
}
SCOPES = ('own', 'team', 'all')
SCOPE_LABELS = {'own': 'بياناتي', 'team': 'فريقي', 'all': 'الكل'}


def _probe(c, sql, args):
    """Optional-table read that never poisons a PostgreSQL transaction."""
    try:
        c.execute('SAVEPOINT madar_probe')
        try:
            rows = c.execute(sql, args).fetchall()
        except Exception:
            c.execute('ROLLBACK TO madar_probe')
            c.execute('RELEASE madar_probe')
            return []
        c.execute('RELEASE madar_probe')
        return rows
    except Exception:
        return []


def grants_for(c, u):
    rows = _probe(c, 'SELECT permission,scope FROM permission_grants '
                  'WHERE org=? AND user_id=?', (u['org'], u['id']))
    return {r[0]: r[1] for r in rows if r[0] in CATALOG}


def has(c, u, permission):
    return permission in grants_for(c, u)


def grant_pages(c, u):
    pages = []
    for permission in grants_for(c, u):
        for page in CATALOG[permission][1]:
            if page not in pages:
                pages.append(page)
    return pages


def grant_scope(c, u):
    """Widest grant scope: None=all, 'team', 'own', or '' when no grants."""
    scopes = set(grants_for(c, u).values())
    if 'all' in scopes:
        return None
    if 'team' in scopes:
        return 'team'
    if 'own' in scopes:
        return 'own'
    return ''


def route_proxy(c, u, path):
    """Base role to execute a granted route as, or None."""
    for permission in grants_for(c, u):
        _, _, prefixes, proxy = CATALOG[permission]
        # Exact route, or subtree only where entry ends in '/':
        # '/api/payroll' (edit) must not open review/approve-final.
        if any(path == p or (p.endswith('/') and path.startswith(p))
               for p in prefixes):
            return proxy
    return None


def route_grant(c, u, path):
    """(permission, scope, proxy) opening this route, or None."""
    grants = grants_for(c, u)
    for permission, scope in grants.items():
        _, _, prefixes, proxy = CATALOG[permission]
        if any(path == p or (p.endswith('/') and path.startswith(p))
               for p in prefixes):
            return permission, scope, proxy
    return None


# Record tables whose row carries the owning employee, by route prefix.
_RECORD_OWNER = (
    ('/api/documents/letter', 'letters'),
    ('/api/documents/', 'documents'),
    ('/api/approvals/', None),  # resolved per request kind below
    ('/api/forms/decide', 'flex_requests'),
    ('/api/payroll/adjustment/decide', 'payroll_adjustments'),
    ('/api/attendance-requests/', 'attendance_requests'),
    ('/api/worktime/', 'overtime_requests'),
)
# Org-wide granted actions a scoped (own/team) grant may never run:
# they have no single owning employee to scope-check.
_ORG_WIDE = ('/api/payroll', '/api/payroll/review',
             '/api/payroll/approve-final', '/api/forms/save',
             '/api/forms/examples', '/api/shifts', '/api/attendance',
             '/api/banking/', '/api/insurance/', '/api/exports/',
             '/api/payslips/publish')


def guard_grant_scope(c, u, path, d):
    """Enforce own/team scope on granted mutation routes.

    Executing as the proxy role checks role+org only; without this a
    'own'-scoped documents grant could decide any employee's document.
    Admin/hr/finance base roles and 'all' grants are unaffected.
    """
    if u['role'] != 'employee':
        return
    found = route_grant(c, u, path)
    if not found:
        return
    permission, scope, _proxy = found
    if scope == 'all':
        return
    if path in _ORG_WIDE or any(path.startswith(p) for p in _ORG_WIDE
                                if p.endswith('/')):
        raise core.Error('هذه العملية على مستوى المنشأة وتحتاج نطاق «الكل»')
    import role_scope
    allowed = role_scope.scope_employee_ids(
        c, u, permission=permission)
    if allowed is None:
        return
    targets = set()
    if isinstance(d, dict):
        for key in ('employee', 'employee_id', 'target_employee',
                    'assignee'):
            if type(d.get(key)) is int:
                targets.add(d[key])
        ids = d.get('ids') or d.get('requests') or []
        record_ids = [i for i in ids if type(i) is int] if isinstance(
            ids, list) else []
        if type(d.get('id')) is int:
            record_ids.append(d['id'])
    else:
        record_ids = []
    if record_ids and not targets:
        table = None
        for prefix, name in _RECORD_OWNER:
            if path.startswith(prefix):
                table = name
                break
        if path.startswith('/api/approvals/'):
            kind = (d or {}).get('kind')
            table = {'leave': 'requests', 'loan': 'loans'}.get(kind)
        if table:
            marks = ','.join('?' * len(record_ids))
            try:
                rows = c.execute(
                    f'SELECT employee FROM {table} WHERE org=? '
                    f'AND id IN ({marks})', (u['org'], *record_ids))
                targets = {r[0] for r in rows}
            except Exception:
                targets = set()
            if len(targets) < len(set(record_ids)):
                raise core.Error('السجل خارج نطاق صلاحيتك')
    if targets and not targets <= allowed:
        raise core.Error('هذا السجل خارج نطاق صلاحيتك الممنوحة')
    if not targets and permission != 'accounts.manage':
        # No resolvable owner: fail closed for scoped grants, except
        # accounts routes which enforce their own scope in activation.
        raise core.Error('هذه العملية تحتاج نطاق «الكل» لصلاحيتك')


def _can_grant(c, actor):
    import role_scope
    return role_scope.persona(c, actor) in ('admin', 'hr', 'hr_manager')


def set_grants(c, actor, d):
    """Grant/revoke permissions for one or many employees (bulk)."""
    import role_scope
    import validation
    if not _can_grant(c, actor):
        raise core.Error('منح الصلاحيات لمدير النظام أو الموارد البشرية فقط')
    d = validation.payload(d)
    employees = d.get('employees') or (
        [d['employee']] if d.get('employee') else [])
    permissions = d.get('permissions') or []
    scope = d.get('scope', 'team')
    action = d.get('action', 'grant')
    if (not isinstance(employees, list) or not employees
            or len(employees) > 200
            or any(type(e) is not int for e in employees)):
        raise core.Error('اختر موظفًا واحدًا على الأقل')
    if (not isinstance(permissions, list) or not permissions
            or any(p not in CATALOG for p in permissions)):
        raise core.Error('اختر صلاحية صالحة واحدة على الأقل')
    if scope not in SCOPES or action not in ('grant', 'revoke'):
        raise core.Error('الصلاحية: اختر إجراءً معروفًا ونطاقًا صحيحًا (بياناتي/فريقي/الكل)',field='grants')
    if action == 'grant' and 'accounts.manage' in permissions and \
            role_scope.persona(c, actor) != 'admin':
        # Account administration can reset passwords; only the system
        # admin may delegate it (hr_manager delegating it was an
        # escalation chain against the admin account itself).
        raise core.Error(
            'منح صلاحية بيانات الحسابات لمدير النظام فقط')
    if action == 'grant' and role_scope.persona(c, actor) not in (
            'admin', 'hr_manager') and any(
            p.startswith('payroll.') for p in permissions):
        raise core.Error(
            'منح صلاحيات الرواتب أو بيانات الحسابات لمدير النظام '
            'أو مدير الموارد البشرية فقط')
    changed = []
    for employee_id in employees:
        target = c.execute(
            'SELECT * FROM users WHERE org=? AND employee=?',
            (actor['org'], employee_id)).fetchone()
        if not target:
            raise core.Error('أحد الموظفين بلا حساب دخول بعد')
        if target['id'] == actor['id'] and \
                role_scope.persona(c, actor) != 'admin':
            raise core.Error('لا تستطيع منح نفسك صلاحيات إضافية')
        for permission in permissions:
            if action == 'grant':
                c.execute(
                    'INSERT INTO permission_grants(org,user_id,permission,'
                    'scope,granted_by) VALUES (?,?,?,?,?) '
                    'ON CONFLICT(org,user_id,permission) DO UPDATE SET '
                    'scope=excluded.scope,granted_by=excluded.granted_by,'
                    'created_at=CURRENT_TIMESTAMP',
                    (actor['org'], target['id'], permission, scope,
                     actor['id']))
            else:
                c.execute(
                    'DELETE FROM permission_grants WHERE org=? AND '
                    'user_id=? AND permission=?',
                    (actor['org'], target['id'], permission))
            changed.append({'employee': employee_id,
                            'permission': permission, 'scope': scope,
                            'action': action})
    core.audit(c, actor, 'permissions.' + action,
               {'changes': changed, 'by_role': role_scope.persona(c, actor)})
    return {'changed': len(changed)}


def grants_snapshot(c, u):
    if not _can_grant(c, u):
        return {}
    rows = [dict(r) for r in c.execute(
        'SELECT g.user_id,g.permission,g.scope,g.created_at,'
        'e.id AS employee,e.name AS employee_name,e.number,'
        'gu.username AS granted_by_name FROM permission_grants g '
        'JOIN users tu ON tu.id=g.user_id '
        'LEFT JOIN employees e ON e.org=g.org AND e.id=tu.employee '
        'LEFT JOIN users gu ON gu.id=g.granted_by '
        'WHERE g.org=? ORDER BY g.created_at DESC', (u['org'],))]
    for row in rows:
        row['label'] = CATALOG.get(row['permission'],
                                   (row['permission'],))[0]
        row['scope_label'] = SCOPE_LABELS.get(row['scope'], row['scope'])
    return {
        'permission_grants': rows,
        'grant_catalog': [{'key': k, 'label': v[0]}
                          for k, v in CATALOG.items()],
        'grant_scopes': [{'key': k, 'label': SCOPE_LABELS[k]}
                         for k in SCOPES],
    }


# --- Visibility matrix ---------------------------------------------------
FIELD_GROUPS = {
    'personal': 'المعلومات الشخصية', 'identity': 'الهوية / الإقامة',
    'passport': 'جواز السفر', 'address': 'العنوان الوطني',
    'emergency': 'جهة اتصال الطوارئ', 'job': 'المعلومات الوظيفية',
    'contract': 'العقد', 'salary': 'الراتب والبدلات',
    'bank': 'الحساب البنكي والآيبان', 'insurance': 'التأمين الصحي',
    'policies': 'السياسات والأرصدة', 'cost': 'التكلفة على المنشأة',
}
ACTIONS = {
    'add': 'زر إضافة موظف', 'edit': 'زر تعديل',
    'delete': 'زر حذف/أرشفة', 'export': 'تصدير Excel',
    'approve': 'أزرار الاعتماد',
}
ACTION_ROUTES = {
    'add': ('/api/employees/full', '/api/employees',
            '/api/employees/import/preview',
            '/api/employees/import/apply',
            '/api/employees/import/template'),
    'edit': ('/api/employees/update',),
    'delete': ('/api/employees/archive',
               '/api/employees/bulk-archive',
               '/api/employees/bulk-delete'),
    'export': ('/api/ui/export', '/api/reports/xlsx',
               '/api/employees/import/export'),
    'approve': ('/api/approvals/decide', '/api/approvals/bulk',
                '/api/payroll/approve-final', '/api/payroll/review',
                '/api/forms/decide', '/api/leave/decide',
                '/api/loans/decide', '/api/expenses/decide',
                '/api/payroll/adjustment/decide'),
}
VISIBILITY_ROLES = ('employee', 'supervisor', 'manager', 'hr',
                    'hr_manager',
                    'finance', 'payroll')


def visibility_rules(c, org, role):
    rows = _probe(c, 'SELECT key,visible FROM visibility_rules '
                  'WHERE org=? AND role=?', (org, role))
    return {r[0]: bool(r[1]) for r in rows}


def is_visible(c, u, key):
    import role_scope
    persona = role_scope.persona(c, u)
    if persona == 'admin':
        return True
    return visibility_rules(c, u['org'], persona).get(key, True)


def hidden_pages(c, u):
    import role_scope
    persona = role_scope.persona(c, u)
    if persona == 'admin':
        return set()
    return {k[5:] for k, v in visibility_rules(c, u['org'], persona).items()
            if k.startswith('page:') and not v}


PAGE_ROUTES = (
    ('/api/payroll', 'payroll'), ('/api/payslips/', 'payslips'),
    ('/api/banking/', 'banking'), ('/api/insurance/', 'insurance'),
    ('/api/employer-costs/', 'employerCosts'),
    ('/api/accounting/', 'ledger'), ('/api/costing/', 'costing'),
    ('/api/grades/', 'grades'), ('/api/planning/', 'planning'),
    ('/api/loans', 'loans'), ('/api/expenses/', 'expenses'),
    ('/api/attendance', 'attendance'), ('/api/shifts', 'shifts'),
    ('/api/worktime/', 'worktime'), ('/api/leave', 'leave'),
    ('/api/leave-policy/', 'leavePolicy'),
    ('/api/leave-types/', 'leavePolicy'),
    ('/api/recruitment/', 'recruitment'),
    ('/api/performance/', 'performance'),
    ('/api/training/', 'training'), ('/api/discipline/', 'discipline'),
    ('/api/benefits/', 'benefits'), ('/api/exits/', 'exits'),
    ('/api/documents/', 'documents'), ('/api/assets', 'assets'),
    ('/api/contracts', 'contracts'), ('/api/personnel/', 'personnel'),
    ('/api/employees', 'employees'), ('/api/reports/', 'reports'),
    ('/api/forms/save', 'flex'), ('/api/forms/examples', 'flex'),
    ('/api/automation/', 'automation'),
    ('/api/integrations/', 'integrations'),
    ('/api/imports/', 'integrations'),
    ('/api/saas/', 'saas'), ('/api/access/', 'access'),
    ('/api/roles/', 'access'), ('/api/permissions/', 'access'),
)


def guard_page(c, u, path):
    hidden = hidden_pages(c, u)
    if not hidden:
        return
    for prefix, page in PAGE_ROUTES:
        if page in hidden and (path == prefix or
                               path.startswith(prefix.rstrip('/') + '/')):
            raise core.Error('هذه الصفحة مخفية عن دورك بقرار مدير النظام')


def guard_action(c, u, path):
    for action, prefixes in ACTION_ROUTES.items():
        if any(path == p for p in prefixes):
            if not is_visible(c, u, 'action:' + action):
                raise core.Error('هذا الإجراء مخفي عن دورك بقرار مدير النظام')


def strip_hidden_fields(c, u, details):
    """Remove hidden employee-file sections/fields from an API payload."""
    import employee_details
    import role_scope
    if role_scope.persona(c, u) == 'admin':
        return details
    rules = visibility_rules(c, u['org'], role_scope.persona(c, u))
    hidden = {k[6:] for k, v in rules.items()
              if k.startswith('field:') and not v}
    if not hidden:
        return details
    out = dict(details)
    for section, keys in employee_details.SECTIONS.items():
        if section in hidden:
            for key in keys:
                out.pop(key, None)
    if 'identity' in hidden:
        out.pop('identity_number', None)
    if 'passport' in hidden:
        out.pop('passport_number', None)
    if 'bank' in hidden:
        out.pop('iban', None)
        out.pop('bank_name', None)
    if 'salary' in hidden:
        out.pop('base_sar', None)
        out.pop('allowance_sar', None)
    if 'cost' in hidden or 'salary' in hidden:
        out.pop('cost_components', None)
        out.pop('total_cost_sar', None)
    for key in hidden:  # individual field keys
        out.pop(key, None)
    return out


def visibility_snapshot(c, u):
    import role_scope
    if role_scope.persona(c, u) != 'admin':
        return {}
    rules = {}
    for role in VISIBILITY_ROLES + ('admin',):
        rules[role] = visibility_rules(c, u['org'], role)
    return {
        'visibility': {
            'roles': [{'key': r, 'label': role_scope.PERSONA_LABELS[r],
                       'pages': list(role_scope.PERSONA_PAGES[r])}
                      for r in VISIBILITY_ROLES] + [
                # Admin row controls his sidebar menu only; it never
                # removes his access to any page.
                {'key': 'admin',
                 'label': role_scope.PERSONA_LABELS['admin']
                 + ' (القائمة فقط)',
                 'pages': list(role_scope.ALL_PAGES)}],
            'menu_hidden_default': list(role_scope.MENU_HIDDEN_DEFAULT),
            'fields': [{'key': k, 'label': v}
                       for k, v in FIELD_GROUPS.items()],
            'actions': [{'key': k, 'label': v}
                        for k, v in ACTIONS.items()],
            'rules': rules,
        }
    }


def set_visibility(c, actor, d):
    import role_scope
    import validation
    core.require(actor, 'admin')
    d = validation.payload(d)
    role = d.get('role')
    if role not in VISIBILITY_ROLES + ('admin',):
        raise core.Error('الدور: اختر دورًا صحيحًا من الأدوار الثمانية',field='role')
    if d.get('reset'):
        c.execute('DELETE FROM visibility_rules WHERE org=? AND role=?',
                  (actor['org'], role))
        core.audit(c, actor, 'visibility.reset', {'role': role})
        return {'role': role, 'reset': True}
    rules = d.get('rules')
    if not isinstance(rules, dict) or len(rules) > 200:
        raise core.Error('قواعد الظهور: أرسل قواعد ظهور صحيحة لهذا الدور',field='rules')
    valid_pages = set(role_scope.ALL_PAGES)
    for key, visible in rules.items():
        if visible is not None and type(visible) is not bool:
            raise core.Error('قيمة الظهور: اختر إظهار أو إخفاء',field='rules')
        if role == 'admin' and not key.startswith('page:'):
            raise core.Error('مدير النظام: قواعد القائمة فقط، '
                             'لا تُخفى عنه الحقول أو الأزرار')
        if key.startswith('page:') and key[5:] in valid_pages:
            pass
        elif key.startswith('field:') and key[6:] in FIELD_GROUPS:
            pass
        elif key.startswith('action:') and key[7:] in ACTIONS:
            pass
        else:
            raise core.Error('مفتاح الظهور: صفحة أو قسم غير معروف (' + str(key) + ')',field='rules')
    for key, visible in rules.items():
        if visible is None:
            # Back to the default (e.g. menu-hidden but still allowed).
            c.execute('DELETE FROM visibility_rules '
                      'WHERE org=? AND role=? AND key=?',
                      (actor['org'], role, key))
            continue
        c.execute(
            'INSERT INTO visibility_rules(org,role,key,visible,updated_by) '
            'VALUES (?,?,?,?,?) ON CONFLICT(org,role,key) DO UPDATE SET '
            'visible=excluded.visible,updated_by=excluded.updated_by,'
            'updated_at=CURRENT_TIMESTAMP',
            (actor['org'], role, key, int(visible), actor['id']))
    core.audit(c, actor, 'visibility.updated',
               {'role': role, 'rules': rules})
    return {'role': role, 'saved': len(rules)}


def preview_visibility(c, actor, d):
    """'View as role' preview with draft rules, before saving."""
    import role_scope
    import validation
    core.require(actor, 'admin')
    d = validation.payload(d)
    role = d.get('role')
    if role not in VISIBILITY_ROLES + ('admin',):
        raise core.Error('الدور: اختر دورًا صحيحًا من الأدوار الثمانية',field='role')
    draft = d.get('rules') or {}
    saved = visibility_rules(c, actor['org'], role)
    merged = {**saved, **draft}
    merged = {k: v for k, v in merged.items() if v is not None}
    if role == 'admin':
        allowed = list(role_scope.ALL_PAGES)
    else:
        allowed = [p for p in role_scope.PERSONA_PAGES[role]
                   if merged.get('page:' + p, True)]
    # Preview shows the sidebar menu: default-hidden pages stay out
    # unless the matrix explicitly shows them.
    pages = role_scope.menu_pages_for(role, allowed, merged)
    fields = [label for key, label in FIELD_GROUPS.items()
              if merged.get('field:' + key, True)]
    hidden_fields = [label for key, label in FIELD_GROUPS.items()
                     if not merged.get('field:' + key, True)]
    actions = [label for key, label in ACTIONS.items()
               if merged.get('action:' + key, True)]
    return {'role': role, 'label': role_scope.PERSONA_LABELS[role],
            'pages': pages, 'page_count': len(pages),
            'fields': fields, 'hidden_fields': hidden_fields,
            'actions': actions}

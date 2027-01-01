"""Central review queue. The source modules remain authoritative for decisions.
Escalations are operational alerts, never a grant of approval permissions.
"""
import datetime as dt, json
import core, access, custom_routes, approvals, flexible, expenses, discipline, attendance_requests, personnel_changes
SCHEMA='''CREATE TABLE IF NOT EXISTS inbox_observed(org INTEGER NOT NULL REFERENCES organizations(id),kind TEXT NOT NULL,target INTEGER NOT NULL,stage INTEGER NOT NULL,first_seen TEXT NOT NULL,PRIMARY KEY(org,kind,target,stage));'''
LABELS={'employer_cost':'تكلفة صاحب العمل','personnel':'تغيير وظيفي','leave':'إجازة','loan':'سلفة','flex':'طلب مخصص','expense':'مصروفات أو تعويض','attendance':'طلب دوام','discipline':'مراجعة تحقيق','overtime':'عمل إضافي','document':'وثيقة','letter':'خطاب','exit':'إنهاء الخدمة','training':'تسجيل تدريب','direct_leave':'إجازة (مباشرة)','direct_loan':'سلفة (مباشرة)','salary_certificate':'تعريف راتب','payroll_adjustment':'تعديل راتب'}
PAGES={'employer_cost':'employerCosts','personnel':'personnel','leave':'approvals','loan':'approvals','flex':'flex','expense':'expenses','attendance':'attendanceRequests','discipline':'discipline','overtime':'worktime','document':'documents','letter':'documents','exit':'exits','training':'training','direct_leave':'leave','direct_loan':'loans','salary_certificate':'payslips','payroll_adjustment':'payroll'}

def users(c,org):
    return [u for x in custom_routes.active_users(c,org) if not access.profile(c,u:={**x,'org':org})]

def _finance_authority(u):
    if u['role'] in ('admin','finance'):return True
    try:return u['system_role']=='hr_manager'
    except (KeyError,IndexError,TypeError):return False

def pending(c,org):
    import accounting
    for r in c.execute("SELECT * FROM employer_cost_journals WHERE org=? AND status='draft' ORDER BY id",(org,)):
        row={**dict(r),'employee_name':'مسير '+r['period']}
        yield 'employer_cost',row,1,1,lambda u,r=r:u['role'] in ('admin','finance') and accounting.can_review(c,u,r)
    # SQL identifiers below are internal constants, never supplied by callers.
    def rows(table,status='pending',extra=''):
        return c.execute(f'SELECT r.*,e.name AS employee_name FROM {table} r JOIN employees e ON e.org=r.org AND e.id=r.employee WHERE r.org=? AND r.status=? AND e.active=1 '+extra,(org,status)).fetchall()
    for r in rows('approval_cases'):
        route=custom_routes.case(c,r);stage=route[1] if route else r['stage'];total=len(route[0]) if route else 2
        yield r['kind'],r,stage,total,lambda u,r=r:approvals.eligible(c,u,r)
    for kind,table,mod in [('personnel','personnel_changes',personnel_changes),('flex','flex_requests',flexible),('expense','expense_claims',expenses),('attendance','attendance_requests',attendance_requests),('discipline','discipline_cases',discipline)]:
        for r in rows(table,'review' if kind=='discipline' else 'pending'):
            route=json.loads(r['route']);h=mod.history(c,r) if kind!='flex' else None
            def check(u,mod=mod,r=r,route=route,h=h):
                return mod.allowed(c,u,r,route) if h is None else mod.allowed(c,u,r,route,h)
            yield kind,r,r['stage'],len(route),check
    for kind,table,role,creator in [('overtime','overtime_requests','hr','created_by'),('document','documents','hr','created_by'),('letter','letters','hr','created_by'),('exit','exits','hr','created_by'),('training','training_enrollments','hr','requested_by'),('direct_leave','requests','hr',None),('direct_loan','loans','finance','created_by')]:
        extra=''
        if kind.startswith('direct_'):
            subtype=kind[7:];extra=f"AND NOT EXISTS (SELECT 1 FROM approval_cases a WHERE a.org=r.org AND a.kind='{subtype}' AND a.target=r.id)"
        for r in rows(table,extra=extra):
            yield kind,r,1,1,lambda u,r=r,role=role,creator=creator: u['role'] in ('admin',role) and u['employee']!=r['employee'] and (creator is None or u['id']!=r[creator])
    for r in rows('salary_certificates'):
        yield 'salary_certificate',r,1,1,lambda u,r=r:_finance_authority(u) and u['id']!=r['requester'] and u['employee']!=r['employee']
    for r in rows('payroll_adjustments'):
        yield 'payroll_adjustment',r,1,1,lambda u,r=r:_finance_authority(u) and u['id']!=r['created_by'] and u['employee']!=r['employee']

ROLE_HOLDERS={'employer_cost':'المالية / مدير النظام','overtime':'الموارد البشرية / مدير النظام','document':'الموارد البشرية / مدير النظام','letter':'الموارد البشرية / مدير النظام','exit':'الموارد البشرية / مدير النظام','training':'الموارد البشرية / مدير النظام','direct_leave':'الموارد البشرية / مدير النظام','direct_loan':'المالية / مدير النظام','salary_certificate':'المالية / مدير النظام','payroll_adjustment':'المالية / مدير النظام'}
def holders(c,kind,r,stage):
    """Current/next holder labels for tracking, role when no named person."""
    try:
        if kind in ('leave','loan'):
            route=custom_routes.case(c,r)
            if route:labels=[x['label'] for x in route[0]]
            else:
                mgr=c.execute('SELECT name FROM employees WHERE org=? AND id=?',(r['org'],r['manager'])).fetchone()
                labels=['المدير المباشر'+(' ('+mgr['name']+')' if mgr else ''),'الموارد البشرية' if kind=='leave' else 'المالية']
        elif 'route' in r.keys() and r['route']:
            steps=json.loads(r['route']);labels=[]
            for step in steps:
                if isinstance(step,dict):labels.append(step.get('label') or step.get('role') or 'المراجع المختص')
                else:labels.append(str(step))
        else:
            labels=[ROLE_HOLDERS.get(kind,'المراجع المختص')]
    except Exception:
        labels=[ROLE_HOLDERS.get(kind,'المراجع المختص')]
    cur=labels[stage-1] if 1<=stage<=len(labels) else labels[-1]
    nxt=labels[stage] if stage<len(labels) else None
    return cur,nxt

def snapshot(c,u):
    if not any(x['id']==u['id'] for x in users(c,u['org'])):return {'review_inbox':[]}
    out=[]
    for kind,r,stage,total,check in pending(c,u['org']):
        if check(u):
            cur,nxt=holders(c,kind,r,stage);out.append({'kind':kind,'id':r['id'],'employee':r['employee'] if 'employee' in r.keys() else None,'employee_name':r['employee_name'],'label':LABELS[kind],'stage':stage,'total':total,'page':PAGES[kind],'current_holder':cur,'next_holder':nxt})
    return {'review_inbox':sorted(out,key=lambda x:(x['kind'], -x['id']))}

def reminders(c,org,now,rule,send):
    eligible_users=users(c,org);admins=[u['id'] for u in eligible_users if u['role']=='admin'];today=now.date()
    for kind,r,stage,total,check in pending(c,org):
        # Older source tables lack a submission timestamp. Start timing when the worker first observes this stage.
        c.execute('INSERT OR IGNORE INTO inbox_observed VALUES (?,?,?,?,?)',(org,kind,r['id'],stage,today.isoformat()))
        since=c.execute('SELECT first_seen FROM inbox_observed WHERE org=? AND kind=? AND target=? AND stage=?',(org,kind,r['id'],stage)).fetchone()[0]
        age=(today-dt.date.fromisoformat(since)).days
        if rule['kind']=='inbox_escalation':
            import escalation
            levels=escalation.levels(c,org)
            if levels:
                for level in levels:
                    if age>=level['days'] and level['recipient'] in admins:
                        send(rule,r['id'],f"{kind}:{stage}:level:{level['level']}",'تنبيه إداري: تأخر اعتماد (مستوى '+str(level['level'])+'). راجع إعدادات المسارات.',[level['recipient']])
                continue
        if age<rule['days']:continue
        key=f'{kind}:{stage}';ids=[u['id'] for u in eligible_users if check(u)]
        if rule['kind']=='inbox_pending':
            send(rule,r['id'],key,'يوجد طلب بانتظار مراجعتك في صندوق الموافقات: '+LABELS[kind],ids)
        elif rule['kind']=='inbox_escalation':
            # No employee name, case ID, category or approval authority is exposed by the alert.
            send(rule,r['id'],key,'تنبيه إداري: توجد مرحلة موافقة متأخرة أو بلا مراجع متاح. راجع إعدادات المسارات.',admins)

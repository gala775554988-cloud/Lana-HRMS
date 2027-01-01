"""Opt-in approval routes. Decisions, balance changes and notices share a transaction."""
import core, workforce, custom_routes
from contextlib import contextmanager
SCHEMA='''
CREATE TABLE IF NOT EXISTS approval_policies(org INTEGER NOT NULL REFERENCES organizations(id),kind TEXT NOT NULL CHECK(kind IN ('leave','loan')),enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),PRIMARY KEY(org,kind));
CREATE TABLE IF NOT EXISTS approval_cases(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('leave','loan')),target INTEGER NOT NULL,employee INTEGER NOT NULL,creator INTEGER NOT NULL REFERENCES users(id),manager INTEGER NOT NULL,stage INTEGER NOT NULL DEFAULT 1 CHECK(stage IN (1,2)),status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),UNIQUE(org,kind,target),UNIQUE(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id),FOREIGN KEY(org,manager) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS approval_decisions(org INTEGER NOT NULL,case_id INTEGER NOT NULL,stage INTEGER NOT NULL,actor INTEGER NOT NULL REFERENCES users(id),actor_employee INTEGER,decision TEXT NOT NULL CHECK(decision IN ('approved','rejected')),note TEXT NOT NULL,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,case_id,stage),FOREIGN KEY(org,case_id) REFERENCES approval_cases(org,id));
CREATE TABLE IF NOT EXISTS parallel_approval_votes(org INTEGER NOT NULL,case_id INTEGER NOT NULL,stage INTEGER NOT NULL,actor INTEGER NOT NULL REFERENCES users(id),actor_employee INTEGER,decision TEXT NOT NULL CHECK(decision IN ('approved','rejected')),note TEXT NOT NULL,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,case_id,stage,actor),FOREIGN KEY(org,case_id) REFERENCES approval_cases(org,id));
CREATE TABLE IF NOT EXISTS approval_notices(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,recipient INTEGER NOT NULL REFERENCES users(id),case_id INTEGER NOT NULL,message TEXT NOT NULL,read_at TEXT,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,FOREIGN KEY(org,case_id) REFERENCES approval_cases(org,id));
'''
KINDS=('leave','loan')
@contextmanager
def atomic(c):
    c.execute('SAVEPOINT approval_unit')
    try:yield
    except Exception:
        c.execute('ROLLBACK TO approval_unit');c.execute('RELEASE approval_unit');raise
    c.execute('RELEASE approval_unit')

def configure(c,u,d):
    core.require(u,'admin');kind=d['kind'];enabled=d['enabled']
    if kind not in KINDS or type(enabled) is not bool:raise core.Error('سياسة الاعتماد: اختر نوع طلب صحيحًا وحالة تفعيل واضحة',field='kind')
    c.execute('INSERT INTO approval_policies VALUES (?,?,?) ON CONFLICT(org,kind) DO UPDATE SET enabled=excluded.enabled',(u['org'],kind,int(enabled)))
    core.audit(c,u,'approval.policy',{'kind':kind,'enabled':enabled});return kind

def enabled(c,u,kind):
    r=c.execute('SELECT enabled FROM approval_policies WHERE org=? AND kind=?',(u['org'],kind)).fetchone();return bool(r and r['enabled'])

def eligible(c,u,r):
    import access
    if access.profile(c,u):return False
    if r['status']!='pending' or u['org']!=r['org'] or u['id']==r['creator'] or u['employee']==r['employee']:return False
    if u['employee'] is not None and not c.execute('SELECT 1 FROM employees WHERE org=? AND id=? AND active=1',(u['org'],u['employee'])).fetchone():return False
    creator=c.execute('SELECT employee FROM users WHERE org=? AND id=?',(r['org'],r['creator'])).fetchone()
    if u['employee'] is not None and creator and creator['employee']==u['employee']:return False
    if c.execute('SELECT 1 FROM approval_decisions WHERE org=? AND case_id=? AND (actor=? OR actor_employee=?)',(u['org'],r['id'],u['id'],u['employee'])).fetchone():return False
    if c.execute('SELECT 1 FROM parallel_approval_votes WHERE org=? AND case_id=? AND (actor=? OR actor_employee=?)',(u['org'],r['id'],u['id'],u['employee'])).fetchone():return False
    route=custom_routes.case(c,r)
    if route:return custom_routes.eligible(u,r,route)
    if r['stage']==1:return u['employee']==r['manager']
    return (u['role'] in ('admin','hr' if r['kind']=='leave' else 'finance') or ('system_role' in u.keys() and u['system_role']=='hr_manager')) and u['employee']!=r['manager']

def recipients(c,r):
    return [u for u in c.execute('SELECT * FROM users WHERE org=?',(r['org'],)) if eligible(c,u,r)]

def notify(c,r,ids,message):
    c.executemany('INSERT INTO approval_notices(org,recipient,case_id,message) VALUES (?,?,?,?)',[(r['org'],i,r['id'],message) for i in set(ids)])

def create(c,u,kind,target,employee):
    if not enabled(c,u,kind):return
    m=c.execute('SELECT a.manager FROM org_assignments a JOIN employees e ON e.org=a.org AND e.id=a.manager AND e.active=1 WHERE a.org=? AND a.employee=?',(u['org'],employee)).fetchone()
    rule=custom_routes.select_rule(c,u['org'],kind,target,employee)
    custom=rule['steps'] if rule else custom_routes.configuration(c,u['org'],kind)
    if custom:
        manager=m['manager'] if m else None
        steps=custom_routes.resolve(c,u,kind,employee,manager,custom)
        if rule:
            for step in steps:step['rule_name']=rule['name'];step['rule_id']=rule['id']
        i=c.execute('INSERT INTO approval_cases(org,kind,target,employee,creator,manager) VALUES (?,?,?,?,?,?)',(u['org'],kind,target,employee,u['id'],manager or employee)).lastrowid
        c.execute('INSERT INTO custom_approval_cases(org,case_id,steps) VALUES (?,?,?)',(u['org'],i,__import__('json').dumps(steps,ensure_ascii=False)))
        r=dict(c.execute('SELECT * FROM approval_cases WHERE id=?',(i,)).fetchone());first=recipients(c,r)
    else:
        if not m:raise core.Error('عيّن مديرًا مباشرًا نشطًا قبل تقديم الطلب')
        i=c.execute('INSERT INTO approval_cases(org,kind,target,employee,creator,manager) VALUES (?,?,?,?,?,?)',(u['org'],kind,target,employee,u['id'],m['manager'])).lastrowid
        r=dict(c.execute('SELECT * FROM approval_cases WHERE id=?',(i,)).fetchone());first=recipients(c,r);second=recipients(c,{**r,'stage':2})
        if not first or not second:raise core.Error('يجب توفير مدير ومراجع نهائي مستقلين بحسابات نشطة')
    notify(c,r,[x['id'] for x in first],'طلب جديد بانتظار موافقتك');core.audit(c,u,'approval.started',{'case':i,'kind':kind,'target':target})

def guard(c,u,kind,target):
    if c.execute('SELECT 1 FROM approval_cases WHERE org=? AND kind=? AND target=?',(u['org'],kind,target)).fetchone():raise core.Error('القرار متاح من مركز الموافقات فقط')

def decide(c,u,d):
    import loans
    with atomic(c):
        r=c.execute('SELECT * FROM approval_cases WHERE org=? AND id=?',(u['org'],d['id'])).fetchone();status=d['status'];note=d.get('note','')
        if not r or not eligible(c,u,r):raise core.Error('الطلب غير متاح لهذا المستخدم')
        if status not in ('approved','rejected') or not isinstance(note,str) or len(note)>500 or (status=='rejected' and not note.strip()):raise core.Error('القرار: اختر اعتماد أو رفض، وعند الرفض اكتب سبب الرفض (حتى 500 حرف)',field='status')
        if status=='approved':workforce.employee(c,u,r['employee'],True)
        route=custom_routes.case(c,r);stage=route[1] if route else r['stage'];total=len(route[0]) if route else 2
        if 'stage' in d and (type(d['stage']) is not int or d['stage']!=stage):raise core.Error('تغيرت مرحلة الطلب؛ حدّث الصفحة')
        if route and route[0][stage-1]['type']=='parallel':
            c.execute('INSERT INTO parallel_approval_votes(org,case_id,stage,actor,actor_employee,decision,note) VALUES (?,?,?,?,?,?,?)',(u['org'],r['id'],stage,u['id'],u['employee'],status,note.strip()))
            core.audit(c,u,'approval.parallel_vote',{'case':r['id'],'stage':stage,'status':status})
            if status=='approved' and route[0][stage-1].get('mode','all')=='all':
                if not custom_routes.next_possible(c,r,route[0],stage):raise core.Error('لا يمكن إكمال المسار بمراجعين مستقلين')
                count=c.execute('SELECT COUNT(*) FROM parallel_approval_votes WHERE org=? AND case_id=? AND stage=? AND decision=?',(r['org'],r['id'],stage,'approved')).fetchone()[0]
                if count<len(route[0][stage-1]['ids']):return r['id']
        c.execute('INSERT INTO approval_decisions(org,case_id,stage,actor,actor_employee,decision,note) VALUES (?,?,?,?,?,?,?)',(u['org'],r['id'],stage,u['id'],u['employee'],status,note.strip()))
        if status=='approved' and stage<total:
            if route:
                c.execute('UPDATE custom_approval_cases SET current=? WHERE org=? AND case_id=?',(stage+1,r['org'],r['id']))
                if not custom_routes.next_possible(c,r,route[0],stage+1):raise core.Error('هذا القرار يمنع اكتمال مسار مستقل؛ اختر مراجعًا آخر')
            c.execute('UPDATE approval_cases SET stage=2 WHERE id=?',(r['id'],));n=recipients(c,{**dict(r),'stage':2})
            if not n:raise core.Error('لا يوجد مراجع نهائي مستقل')
            notify(c,r,[x['id'] for x in n],'طلب بانتظار المراجعة النهائية');notify(c,r,[r['creator']],'تم اعتماد مرحلة من الطلب')
        else:
            # Manager rejection does not grant direct access to HR/finance functions.
            if stage<total:
                table='requests' if r['kind']=='leave' else 'loans'
                if table=='loans':changed=c.execute("UPDATE loans SET status='rejected',decided_by=?,decided_at=CURRENT_TIMESTAMP,decision_note=? WHERE org=? AND id=? AND status='pending'",(u['id'],note.strip(),u['org'],r['target'])).rowcount
                else:changed=c.execute("UPDATE requests SET status='rejected',decision_note=? WHERE org=? AND id=? AND status='pending'",(note.strip(),u['org'],r['target'])).rowcount
                if changed!=1:raise core.Error('الطلب الأصلي غير متاح')
                core.audit(c,u,r['kind']+'.rejected',{'id':r['target']})
            else:
                fn=core._decide_leave if r['kind']=='leave' else loans._decide_loan
                fn(c,u,{'id':r['target'],'status':status,'note':note.strip()})
            c.execute('UPDATE approval_cases SET status=? WHERE id=?',(status,r['id']));notify(c,r,[r['creator']],'تم اعتماد الطلب نهائيًا' if status=='approved' else 'تم رفض الطلب')
        core.audit(c,u,'approval.decision',{'case':r['id'],'stage':stage,'status':status});return r['id']

def _default_candidate(c,r,dest):
    # A substitute for the default route's manager stage: an active
    # employee account, independent of creator/employee/prior deciders,
    # with an independent final reviewer still available afterwards.
    if dest['employee'] is None or dest['employee']==r['manager']:return False
    simulated={**dict(r),'manager':dest['employee']}
    return eligible(c,dest,simulated) and bool(recipients(c,{**simulated,'stage':2}))

def delegate(c,u,d):
    import access, json
    core.require(u,'admin')
    if access.profile(c,u):raise core.Error('لا تملك صلاحية التفويض')
    cid,stage,uid,reason=(d.get(k) for k in ('id','stage','user','reason'))
    if any(type(x) is not int for x in (cid,stage,uid)) or not isinstance(reason,str) or not 1<=len(reason.strip())<=500:raise core.Error('حدد المراجع البديل وسبب التفويض')
    with atomic(c):
        r=c.execute('SELECT * FROM approval_cases WHERE org=? AND id=? AND status=\'pending\'',(u['org'],cid)).fetchone()
        if not r:raise core.Error('الطلب غير متاح')
        route=custom_routes.case(c,r)
        if not route:
            # Default manager -> HR/finance route: reassign the manager
            # stage (e.g. the direct manager was archived after filing).
            if stage!=1 or r['stage']!=1:raise core.Error('التفويض في المسار الافتراضي متاح لمرحلة المدير المباشر فقط')
            if u['id']==r['creator'] or u['employee']==r['employee']:raise core.Error('لا يجوز تفويض طلبك الشخصي')
            dest=c.execute('SELECT * FROM users WHERE org=? AND id=?',(u['org'],uid)).fetchone()
            if not dest or not _default_candidate(c,r,dest):raise core.Error('المراجع البديل غير مستقل أو لا يمكن إكمال المسار بمراجع نهائي مستقل')
            old_manager=r['manager']
            c.execute('UPDATE approval_cases SET manager=? WHERE org=? AND id=?',(dest['employee'],u['org'],cid))
            core.audit(c,u,'approval.delegated',{'case':cid,'stage':stage,'from_employee':old_manager,'to':uid,'to_employee':dest['employee'],'reason':reason.strip()})
            notify(c,r,[x['id'] for x in c.execute('SELECT id FROM users WHERE org=? AND employee=?',(u['org'],old_manager))],'تم نقل مراجعة الطلب إلى مراجع بديل')
            notify(c,r,[uid],'طلب بانتظار مراجعتك بالتفويض')
            return cid
        if stage!=route[1] or stage>=len(route[0]):raise core.Error('التفويض متاح للمراحل المحددة غير النهائية فقط')
        import escalation
        if escalation.blocks_transfer(c,r,stage):raise core.Error('ألغ الإنابات المجدولة قبل النقل الدائم')
        steps,current=route;s=steps[current-1]
        if s['type']!='user' or len(s['ids'])!=1:raise core.Error('التفويض متاح لمراجع محدد بالاسم فقط')
        old=s['ids'][0];source=c.execute('SELECT * FROM users WHERE org=? AND id=?',(u['org'],old)).fetchone()
        dest=c.execute('SELECT * FROM users WHERE org=? AND id=?',(u['org'],uid)).fetchone()
        if not source or not dest or old==uid or source['role']!=dest['role'] or custom_routes.identity(source)==custom_routes.identity(dest):raise core.Error('اختر حسابًا مستقلاً من نفس الدور الأساسي')
        if u['id']==r['creator'] or u['employee']==r['employee']:raise core.Error('لا يجوز تفويض طلبك الشخصي')
        s['ids']=[uid];s['value']=uid;s['label']='مراجع مفوض: '+dest['username']
        c.execute('UPDATE custom_approval_cases SET steps=? WHERE org=? AND case_id=?',(json.dumps(steps,ensure_ascii=False),u['org'],cid))
        if not eligible(c,dest,r) or not custom_routes.next_possible(c,r,steps,current):raise core.Error('المراجع البديل غير مستقل أو لا يمكن إكمال المسار')
        core.audit(c,u,'approval.delegated',{'case':cid,'stage':stage,'from':old,'to':uid,'reason':reason.strip()})
        notify(c,r,[old],'تم نقل مراجعة الطلب إلى مراجع بديل');notify(c,r,[uid],'طلب بانتظار مراجعتك بالتفويض')
    return cid

def bulk_decide(c,u,d):
    items=d.get('items');status=d.get('status');note=d.get('note','')
    if not isinstance(items,list) or not 1<=len(items)<=25 or any(not isinstance(x,dict) or type(x.get('id')) is not int or type(x.get('stage')) is not int for x in items) or len({x['id'] for x in items})!=len(items):raise core.Error('اختر من طلب واحد إلى 25 طلبًا مختلفًا')
    with atomic(c):
        for x in items:decide(c,u,{'id':x['id'],'stage':x['stage'],'status':status,'note':note})
        core.audit(c,u,'approval.bulk_decision',{'ids':[x['id'] for x in items],'status':status})
    return len(items)

def mark_read(c,u,d):
    if c.execute('UPDATE approval_notices SET read_at=COALESCE(read_at,CURRENT_TIMESTAMP) WHERE org=? AND recipient=? AND id=?',(u['org'],u['id'],d['id'])).rowcount!=1:raise core.Error('الإشعار غير موجود')
    return d['id']

def routed_requests(c,u):
    """Pending routed leave/loan ids, cheap enough for time/payroll
    sections so those pages never depend on the work section."""
    routed={'leave':[],'loan':[]}
    for r in c.execute("SELECT kind,target FROM approval_cases WHERE org=? AND status='pending'",(u['org'],)):
        if r[0] in routed:routed[r[0]].append(r[1])
    return routed

def snapshot(c,u):
    cases=[];routed={'leave':[],'loan':[]}
    for r in c.execute('SELECT a.*,e.name FROM approval_cases a JOIN employees e ON e.org=a.org AND e.id=a.employee WHERE a.org=? ORDER BY a.id DESC',(u['org'],)):
        can=eligible(c,u,r);own=u['id']==r['creator'] or u['employee']==r['employee'];reviewer=u['role'] in ('admin','hr' if r['kind']=='leave' else 'finance') or ('system_role' in u.keys() and u['system_role']=='hr_manager');route=custom_routes.case(c,r);manager=(u['employee']==r['manager'] if not route else False);previous=bool(c.execute('SELECT 1 FROM approval_decisions WHERE org=? AND case_id=? AND actor=?',(r['org'],r['id'],u['id'])).fetchone())
        voted=bool(c.execute('SELECT 1 FROM parallel_approval_votes WHERE org=? AND case_id=? AND actor=?',(r['org'],r['id'],u['id'])).fetchone())
        if not (can or own or reviewer or manager or previous or voted):continue
        routed[r['kind']].append(r['target'])
        item={k:r[k] for k in ('id','kind','target','name','stage','status')};item['employee']=r['employee'];item['actionable']=can;item['stage']=route[1] if route else r['stage'];item['total_stages']=len(route[0]) if route else 2;item['stage_label']=route[0][route[1]-1]['label'] if route else ('المدير المباشر' if r['stage']==1 else 'الموارد البشرية' if r['kind']=='leave' else 'المالية')
        if route and route[0][route[1]-1]['type']=='parallel':
            item['parallel_mode']=route[0][route[1]-1].get('mode','all');item['parallel_total']=1 if item['parallel_mode']=='any' else len(route[0][route[1]-1]['ids']);item['parallel_approved']=c.execute('SELECT COUNT(*) FROM parallel_approval_votes WHERE org=? AND case_id=? AND stage=? AND decision=?',(r['org'],r['id'],route[1],'approved')).fetchone()[0]
        item['rule_name']=route[0][0].get('rule_name') if route else None
        if u['role']=='admin' and r['status']=='pending' and not route and r['stage']==1:
            item['delegate_candidates']=[x['id'] for x in custom_routes.active_users(c,u['org']) if _default_candidate(c,r,{**x,'org':u['org']})]
        if u['role']=='admin' and r['status']=='pending' and route and route[1]<len(route[0]) and route[0][route[1]-1]['type']=='user':
            import escalation
            original,current=custom_routes.raw_case(c,r);old=original[current-1]['ids'][0]
            item['delegate_candidates']=[uid for uid in escalation.people(c,u['org']) if escalation.candidate(c,r,old,uid,original,current)]
        item['history']=[dict(x) for x in c.execute("SELECT d.stage,d.decision,d.at,COALESCE(e.name,du.username) AS actor_name FROM approval_decisions d LEFT JOIN users du ON du.org=d.org AND du.id=d.actor LEFT JOIN employees e ON e.org=d.org AND e.id=d.actor_employee WHERE d.org=? AND d.case_id=? ORDER BY d.stage",(u['org'],r['id']))]
        # Request tracking: where the request stands, with whom, and where
        # it goes next. Names only for people already visible in this
        # snapshot's scope (creator/manager/deciders/step assignees).
        def person_name(uid):
            row=c.execute("SELECT COALESCE(e.name,uu.username) AS n FROM users uu LEFT JOIN employees e ON e.org=uu.org AND e.id=uu.employee WHERE uu.org=? AND uu.id=?",(u['org'],uid)).fetchone()
            return row['n'] if row else None
        creator=c.execute("SELECT COALESCE(e.name,uu.username) AS n FROM users uu LEFT JOIN employees e ON e.org=uu.org AND e.id=uu.employee WHERE uu.org=? AND uu.id=?",(u['org'],r['creator'])).fetchone()
        item['creator_name']=creator['n'] if creator else None
        if route:
            labels=[]
            for step in route[0]:
                label=step['label']
                if step.get('type') in ('parallel','role','manager') and step.get('ids'):
                    names=[person_name(i) for i in step['ids']]
                    names=[n for n in names if n]
                    if names:label=label+' ('+'، '.join(names)+')'
                labels.append(label)
        else:
            mgr=c.execute('SELECT name FROM employees WHERE org=? AND id=?',(u['org'],r['manager'])).fetchone()
            labels=['المدير المباشر'+(' ('+mgr['name']+')' if mgr else ''),'الموارد البشرية' if r['kind']=='leave' else 'المالية']
        decided={h['stage']:h for h in item['history']}
        steps=[]
        for idx,label in enumerate(labels,1):
            h=decided.get(idx)
            if h:state='rejected' if h['decision']=='rejected' else 'done'
            elif r['status']=='pending' and idx==item['stage']:state='current'
            elif r['status']!='pending' and idx<=item['stage']:state='done'
            else:state='upcoming'
            steps.append({'label':label,'state':state,'actor_name':h['actor_name'] if h else None,'at':h['at'] if h else None})
        item['tracking']={'creator_name':item['creator_name'],'steps':steps,
          'current_holder':labels[item['stage']-1] if r['status']=='pending' else None,
          'next_holder':labels[item['stage']] if r['status']=='pending' and item['stage']<len(labels) else None}
        item['parallel_history']=[dict(x) for x in c.execute('SELECT stage,decision,at FROM parallel_approval_votes WHERE org=? AND case_id=? ORDER BY stage,at,actor',(u['org'],r['id']))]
        # Minimum request facts for an informed decision, without free-text private notes.
        if r['kind']=='leave':
            details=c.execute("SELECT r.start,r.end,r.days,COALESCE(t.name,'سنوية') AS type_name FROM requests r LEFT JOIN leave_type_requests t ON t.org=r.org AND t.request_id=r.id WHERE r.org=? AND r.id=?",(r['org'],r['target'])).fetchone()
        else:
            details=c.execute('SELECT principal,months,first_period FROM loans WHERE org=? AND id=?',(r['org'],r['target'])).fetchone()
        item['details']=dict(details) if details else {};cases.append(item)
    notices=[dict(r) for r in c.execute('SELECT id,case_id,message,read_at,at FROM approval_notices WHERE org=? AND recipient=? ORDER BY id DESC',(u['org'],u['id']))]
    policies={k:enabled(c,u,k) for k in KINDS} if u['role']=='admin' else {}
    return {'approval_cases':cases,'approval_notices':notices,'approval_policies':policies,'routed_requests':routed,'custom_approval_routes':{k:custom_routes.configuration(c,u['org'],k) for k in KINDS} if u['role']=='admin' else {},'conditional_approval_rules':custom_routes.rules(c,u['org']) if u['role']=='admin' else [],'approval_users':custom_routes.active_users(c,u['org']) if u['role']=='admin' else []}

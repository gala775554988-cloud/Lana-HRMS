"""Restricted administrative case records; no automatic payroll or employment effects."""
import datetime as dt, json
import core, workforce, flexible, custom_routes, approvals

KINDS=('attendance','conduct','policy','other')
OUTCOMES=('dismiss','verbal_warning','written_warning','final_warning','refer')
SCHEMA='''
CREATE TABLE IF NOT EXISTS discipline_routes(org INTEGER PRIMARY KEY REFERENCES organizations(id),steps TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS discipline_cases(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,creator INTEGER NOT NULL REFERENCES users(id),creator_employee INTEGER,reference TEXT NOT NULL,kind TEXT NOT NULL,incident TEXT NOT NULL,facts TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'investigation' CHECK(status IN ('investigation','notified','responded','review','closed')),route TEXT NOT NULL,stage INTEGER NOT NULL DEFAULT 1,response TEXT,proposal TEXT,reason TEXT,outcome TEXT,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,notified_at TEXT,responded_at TEXT,closed_at TEXT,UNIQUE(org,id),UNIQUE(org,reference),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS discipline_reviews(org INTEGER NOT NULL,case_id INTEGER NOT NULL,stage INTEGER NOT NULL,actor INTEGER NOT NULL REFERENCES users(id),actor_employee INTEGER,decision TEXT NOT NULL CHECK(decision IN ('approve','dismiss')),note TEXT NOT NULL,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,case_id,stage),FOREIGN KEY(org,case_id) REFERENCES discipline_cases(org,id));
'''
def config(c,org):
    r=c.execute('SELECT steps FROM discipline_routes WHERE org=?',(org,)).fetchone()
    return json.loads(r[0]) if r else [{'type':'role','value':'admin'}] # independent admin by default

def configure(c,u,d):
    core.require(u,'admin');steps=custom_routes.validate_steps(c,u,'leave',d.get('steps'))
    c.execute('INSERT INTO discipline_routes VALUES (?,?) ON CONFLICT(org) DO UPDATE SET steps=excluded.steps',(u['org'],flexible.dump(steps)));core.audit(c,u,'discipline.route',{});return u['org']

def active(c,u):return u['id'] in {x['id'] for x in custom_routes.active_users(c,u['org'])}
def owner(u,r):return u['employee'] is not None and u['employee']==r['employee']
def investigator(c,u,r):return u['role'] in ('admin','hr') and active(c,u) and u['id']==r['creator'] and not owner(u,r)
def get(c,u,d):
    if type(d.get('id')) is not int:raise core.Error('الحالة غير متاحة')
    r=c.execute('SELECT * FROM discipline_cases WHERE org=? AND id=?',(u['org'],d['id'])).fetchone()
    if not r:raise core.Error('الحالة غير متاحة')
    return r

def create(c,u,d):
    core.require(u,'admin','hr');eid=d.get('employee')
    if type(eid) is not int:raise core.Error('الموظف: اختر موظفًا صحيحًا من القائمة',field='employee')
    workforce.employee(c,u,eid,True)
    if not active(c,u) or eid==u['employee']:raise core.Error('لا يمكن فتح تحقيق شخصي')
    k=d.get('kind');ref=flexible.string(d.get('reference'),80,field='reference');facts=flexible.string(d.get('facts'),2000,field='facts')
    if k not in KINDS:raise core.Error('نوع الحالة: اختر نوعًا صحيحًا من القائمة',field='kind')
    day=d.get('incident')
    try:
        date=core.date_value(day,'incident','تاريخ الواقعة')
        if date.isoformat()!=day or date>dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).date():raise ValueError()
    except (ValueError,TypeError):raise core.Error('تاريخ الواقعة: أدخل تاريخًا صحيحًا',field='incident')
    m=c.execute('SELECT manager FROM org_assignments WHERE org=? AND employee=?',(u['org'],eid)).fetchone()
    # Resolve only named or authorized independent reviewers; retain original route.
    steps=config(c,u['org']);route=custom_routes.resolve(c,u,'leave',eid,m[0] if m else None,steps)
    i=c.execute('INSERT INTO discipline_cases(org,employee,creator,creator_employee,reference,kind,incident,facts,route) VALUES (?,?,?,?,?,?,?,?,?)',(u['org'],eid,u['id'],u['employee'],ref,k,day,facts,flexible.dump(route))).lastrowid
    core.audit(c,u,'discipline.opened',{'id':i});return i

def move(c,u,r,status,fields):
    sql=','.join(k+'=?' for k in fields)
    if c.execute('UPDATE discipline_cases SET status=?'+(','+sql if sql else '')+' WHERE org=? AND id=? AND status=? AND stage=?',(status,*fields.values(),u['org'],r['id'],r['status'],r['stage'])).rowcount!=1:raise core.Error('تغيرت الحالة؛ حدّث الصفحة')
    core.audit(c,u,'discipline.'+status,{'id':r['id']});return r['id']

def notify(c,u,d):
    r=get(c,u,d)
    if not investigator(c,u,r) or r['status']!='investigation':raise core.Error('الحالة غير متاحة للإبلاغ')
    return move(c,u,r,'notified',{'notified_at':dt.datetime.now(dt.timezone.utc).isoformat()})

def respond(c,u,d):
    r=get(c,u,d)
    if not owner(u,r) or not active(c,u) or r['status']!='notified':raise core.Error('الحالة غير متاحة للرد')
    response=flexible.string(d.get('response'),3000,field='response')
    return move(c,u,r,'responded',{'response':response,'responded_at':dt.datetime.now(dt.timezone.utc).isoformat()})

def propose(c,u,d):
    r=get(c,u,d)
    if not investigator(c,u,r) or r['status']!='responded':raise core.Error('يلزم تسجيل رد الموظف قبل الاقتراح')
    proposal=d.get('proposal');reason=flexible.string(d.get('reason'),2000,field='reason')
    if proposal not in OUTCOMES:raise core.Error('التوصية: اختر توصية صحيحة من القائمة',field='proposal')
    return move(c,u,r,'review',{'proposal':proposal,'reason':reason})

def history(c,r):return [dict(x) for x in c.execute('SELECT * FROM discipline_reviews WHERE org=? AND case_id=? ORDER BY stage',(r['org'],r['id']))]
def eligible(u,r,route,stage):
    s=route[stage-1]
    return u['id'] in s['ids'] and not owner(u,r) and u['id']!=r['creator'] and (u['employee'] is None or u['employee']!=r['creator_employee']) and (s['type']!='role' or s['value']==u['role']) and (stage!=len(route) or u['role'] in ('admin','hr'))
def allowed(c,u,r,route,h):
    return r['status']=='review' and active(c,u) and eligible(u,r,route,r['stage']) and all(x['actor']!=u['id'] and (u['employee'] is None or x['actor_employee']!=u['employee']) for x in h)

def review(c,u,d):
    r=get(c,u,d);route=json.loads(r['route']);h=history(c,r);decision=d.get('decision');note=flexible.string(d.get('note'),2000,field='note')
    if decision not in ('approve','dismiss') or d.get('stage')!=r['stage'] or not allowed(c,u,r,route,h):raise core.Error('لا تملك صلاحية هذه المرحلة')
    final=decision=='dismiss' or r['stage']==len(route)
    # Only HR/admin can close a case, even if a previous stage is assigned elsewhere.
    if decision=='dismiss' and u['role'] not in ('admin','hr'):raise core.Error('الإغلاق للموارد البشرية أو الإدارة')
    with approvals.atomic(c):
        if not final:
            users=custom_routes.active_users(c,u['org']);used=[('employee',x['actor_employee']) if x['actor_employee'] is not None else ('user',x['actor']) for x in h]+[custom_routes.identity(u)]
            remaining=[{**s,'ids':[x['id'] for x in users if eligible(x,r,route,j)]} for j,s in enumerate(route[r['stage']:],r['stage']+1)]
            if not custom_routes.feasible(remaining,users,used):raise core.Error('لا يمكن إكمال المسار بمراجعين مستقلين')
        c.execute('INSERT INTO discipline_reviews(org,case_id,stage,actor,actor_employee,decision,note) VALUES (?,?,?,?,?,?,?)',(u['org'],r['id'],r['stage'],u['id'],u['employee'],decision,note))
        return move(c,u,r,'closed' if final else 'review',{'outcome':'dismiss' if decision=='dismiss' else r['proposal'],'closed_at':dt.datetime.now(dt.timezone.utc).isoformat()} if final else {'stage':r['stage']+1})

def snapshot(c,u):
    rows=[];admin=u['role']=='admin'
    if active(c,u):
        for r in c.execute('SELECT x.*,e.name FROM discipline_cases x JOIN employees e ON e.org=x.org AND e.id=x.employee WHERE x.org=? ORDER BY x.id DESC',(u['org'],)):
            route=json.loads(r['route']);h=history(c,r);actionable=allowed(c,u,r,route,h);own=owner(u,r);staff=u['role'] in ('admin','hr') and not own
            if not (staff or (own and r['status']!='investigation') or actionable or any(x['actor']==u['id'] for x in h)):continue
            # Employees see the allegation and own response; proposed decisions and reviewers' internal notes remain private until final outcome.
            item={k:r[k] for k in ('id','employee','name','reference','kind','incident','facts','status','response','outcome','created_at','notified_at','responded_at','closed_at')}
            item.update(can_notify=investigator(c,u,r) and r['status']=='investigation',can_respond=own and r['status']=='notified',can_propose=investigator(c,u,r) and r['status']=='responded',actionable=actionable,can_dismiss=actionable and u['role'] in ('admin','hr'))
            if not own:item.update(proposal=r['proposal'],reason=r['reason'],stage=r['stage'],total=len(route),current_label=route[r['stage']-1]['label'],history=[{k:x[k] for k in ('stage','decision','note','at')} for x in h])
            elif r['status']=='closed':item['final_note']=h[-1]['note'] if h else ''
            rows.append(item)
    return {'discipline_cases':rows,'discipline_route':config(c,u['org']) if admin else [],'discipline_users':custom_routes.active_users(c,u['org']) if admin else []}

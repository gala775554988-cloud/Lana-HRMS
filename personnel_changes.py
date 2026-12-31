"""Personnel changes: frozen routes, independent approval and explicit execution."""
import datetime as dt, json
import core, workforce, structure, custom_routes, flexible, approvals, access, grades
KINDS=('promotion','transfer','salary')
SCHEMA='''
CREATE TABLE IF NOT EXISTS personnel_routes(org INTEGER NOT NULL REFERENCES organizations(id),kind TEXT NOT NULL,steps TEXT NOT NULL,PRIMARY KEY(org,kind));
CREATE TABLE IF NOT EXISTS personnel_changes(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('promotion','transfer','salary')),effective TEXT NOT NULL,reason TEXT NOT NULL,before_data TEXT NOT NULL,after_data TEXT NOT NULL,route TEXT NOT NULL,stage INTEGER NOT NULL DEFAULT 1,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','applied','cancelled')),creator INTEGER NOT NULL REFERENCES users(id),applied_by INTEGER REFERENCES users(id),applied_at TEXT,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE UNIQUE INDEX IF NOT EXISTS personnel_open ON personnel_changes(org,employee) WHERE status IN ('pending','approved');
CREATE TABLE IF NOT EXISTS personnel_decisions(org INTEGER NOT NULL,claim INTEGER NOT NULL,stage INTEGER NOT NULL,actor INTEGER NOT NULL REFERENCES users(id),actor_employee INTEGER,decision TEXT NOT NULL,note TEXT NOT NULL,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,claim,stage),FOREIGN KEY(org,claim) REFERENCES personnel_changes(org,id));
'''
def today():return dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).date()
def kind(k):
    if k not in KINDS:raise core.Error('نوع التغيير الوظيفي: اختر نوعًا صحيحًا من القائمة',field='kind')
    return k
def category(k):return 'loan' if k=='salary' else 'leave'
def config(c,org,k):
    r=c.execute('SELECT steps FROM personnel_routes WHERE org=? AND kind=?',(org,k)).fetchone()
    return json.loads(r[0]) if r else [{'type':'role','value':'finance' if k=='salary' else 'hr'}]
def configure(c,u,d):
    core.require(u,'admin');k=kind(d.get('kind'));steps=custom_routes.validate_steps(c,u,category(k),d.get('steps'))
    if k=='salary':
        users={x['id']:x for x in custom_routes.active_users(c,u['org'])}
        if any(s['type']=='manager' or (s['value'] if s['type']=='role' else users[s['value']]['role']) not in ('admin','finance') for s in steps):raise core.Error('مسار الراتب محصور بالمالية ومدير النظام')
    c.execute('INSERT INTO personnel_routes VALUES(?,?,?) ON CONFLICT(org,kind) DO UPDATE SET steps=excluded.steps',(u['org'],k,flexible.dump(steps)));core.audit(c,u,'personnel.route',{'kind':k});return k
def current(c,u,e,k):
    if k=='salary':return {'base':e['base'],'allowance':e['allowance']}
    r=c.execute('SELECT position,manager FROM org_assignments WHERE org=? AND employee=?',(u['org'],e['id'])).fetchone()
    return dict(r) if r else {'position':None,'manager':None}
def independent(c,u,r):
    creator=c.execute('SELECT id,employee FROM users WHERE org=? AND id=?',(r['org'],r['creator'])).fetchone()
    return creator is not None and custom_routes.identity(u)!=custom_routes.identity(creator) and u['employee']!=r['employee']
def executor(c,u,r):return u['role'] in custom_routes.final_roles(category(r['kind'])) and independent(c,u,r) and any(x['id']==u['id'] for x in custom_routes.active_users(c,u['org']))
def submit(c,u,d):
    k=kind(d.get('kind'));core.require(u,*custom_routes.final_roles(category(k)));eid=d.get('employee')
    if type(eid) is not int or eid==u['employee']:raise core.Error('اختر موظفًا آخر')
    e=workforce.employee(c,u,eid,True);day=core.date_value(d.get('effective'),'effective','تاريخ السريان');reason=flexible.string(d.get('reason'),1000,field='reason')
    if day<today() or (k=='salary' and day.day!=1):raise core.Error('اختر تاريخًا غير سابق، وتعديلات الراتب تبدأ أول الشهر')
    before=current(c,u,e,k)
    if k=='salary':
        after={x:core.nonnegative(d.get(x)) for x in ('base','allowance')}
        if after['base']<=0:raise core.Error('الراتب الأساسي يجب أن يكون موجبًا')
        if c.execute("SELECT 1 FROM personnel_changes WHERE org=? AND employee=? AND kind='salary' AND status='applied' AND effective>=?",(u['org'],eid,day.isoformat())).fetchone():raise core.Error('يوجد تعديل راتب منفذ في التاريخ نفسه أو بعده')
        if c.execute('SELECT 1 FROM payroll WHERE org=? AND period>=?',(u['org'],day.isoformat()[:7])).fetchone():raise core.Error('تاريخ التنفيذ: توجد مسيرات رواتب في فترة هذا التاريخ أو بعدها — اختر تاريخًا بعد آخر مسير',field='effective_date')
    else:
        p=structure.lookup(c,u,'positions',d.get('position'));m=d.get('manager')
        if m is not None:
            if type(m) is not int or m==eid:raise core.Error('المدير المباشر: اختر مديرًا آخر غير الموظف نفسه',field='manager')
            workforce.employee(c,u,m,True)
        after={'position':p['id'],'manager':m}
    if k=='promotion':grades.promotion_guard(c,u['org'],before['position'],after['position'])
    if before==after:raise core.Error('لا يوجد تغيير')
    if c.execute("SELECT 1 FROM personnel_changes WHERE org=? AND employee=? AND status IN ('pending','approved')",(u['org'],eid)).fetchone():raise core.Error('يوجد تغيير وظيفي مفتوح')
    m=c.execute('SELECT manager FROM org_assignments WHERE org=? AND employee=?',(u['org'],eid)).fetchone()
    route=custom_routes.resolve(c,u,category(k),eid,m[0] if m else None,config(c,u['org'],k))
    i=c.execute('INSERT INTO personnel_changes(org,employee,kind,effective,reason,before_data,after_data,route,creator) VALUES(?,?,?,?,?,?,?,?,?)',(u['org'],eid,k,day.isoformat(),reason,flexible.dump(before),flexible.dump(after),flexible.dump(route),u['id'])).lastrowid
    core.audit(c,u,'personnel.submitted',{'id':i,'kind':k});return i
def history(c,r):return [dict(x) for x in c.execute('SELECT * FROM personnel_decisions WHERE org=? AND claim=? ORDER BY stage',(r['org'],r['id']))]
def allowed(c,u,r,route,h):
    if r['org']!=u['org'] or r['status']!='pending' or not independent(c,u,r) or access.profile(c,u):return False
    if not any(x['id']==u['id'] for x in custom_routes.active_users(c,u['org'])):return False
    if r['kind']=='salary' and u['role'] not in ('admin','finance'):return False
    if any(x['actor']==u['id'] or (u['employee'] is not None and x['actor_employee']==u['employee']) for x in h):return False
    s=route[r['stage']-1]
    return u['id'] in s['ids'] and (s['type']!='role' or s['value']==u['role']) and (r['stage']!=len(route) or executor(c,u,r))
def get(c,u,d):
    r=c.execute('SELECT * FROM personnel_changes WHERE org=? AND id=?',(u['org'],d.get('id'))).fetchone()
    if not r:raise core.Error('الطلب غير متاح')
    return r
def decide(c,u,d):
    r=get(c,u,d);route=json.loads(r['route']);h=history(c,r);decision=d.get('decision');note=flexible.string(d.get('note',''),500,False,field='note')
    if decision=='rejected' and not note:raise core.Error('سبب الرفض إلزامي: حدد سبب رفض التعديل الوظيفي في حقل note')
    if decision not in ('approved','rejected') or d.get('stage')!=r['stage'] or not allowed(c,u,r,route,h):raise core.Error('القرار غير متاح')
    workforce.employee(c,u,r['employee'],True)
    final=decision=='rejected' or r['stage']==len(route)
    with approvals.atomic(c):
        if not final:
            users=[x for x in custom_routes.active_users(c,u['org']) if not access.profile(c,{**x,'org':u['org']})];byid={x['id']:x for x in users};used=[('employee',x['actor_employee']) if x['actor_employee'] is not None else ('user',x['actor']) for x in h]+[custom_routes.identity(u)]
            rem=[{**s,'ids':[i for i in s['ids'] if i in byid and (s['type']!='role' or s['value']==byid[i]['role']) and (r['kind']!='salary' or byid[i]['role'] in ('admin','finance')) and (j!=len(route)-1 or byid[i]['role'] in custom_routes.final_roles(category(r['kind'])))]} for j,s in enumerate(route[r['stage']:],r['stage'])]
            if not custom_routes.feasible(rem,users,used):raise core.Error('لا يمكن إكمال مسار المراجعة')
        c.execute('INSERT INTO personnel_decisions(org,claim,stage,actor,actor_employee,decision,note) VALUES(?,?,?,?,?,?,?)',(u['org'],r['id'],r['stage'],u['id'],u['employee'],decision,note));c.execute('UPDATE personnel_changes SET stage=?,status=? WHERE org=? AND id=?',(r['stage'] if final else r['stage']+1,decision if final else 'pending',u['org'],r['id']));core.audit(c,u,'personnel.decided',{'id':r['id'],'decision':decision})
    return r['id']
def apply(c,u,d):
    r=get(c,u,d)
    if r['status']!='approved' or not executor(c,u,r) or access.profile(c,u) or r['effective']>today().isoformat():raise core.Error('التنفيذ غير متاح قبل الاعتماد وتاريخ السريان')
    e=workforce.employee(c,u,r['employee'],True);old=json.loads(r['before_data']);new=json.loads(r['after_data'])
    if current(c,u,e,r['kind'])!=old:raise core.Error('تغيرت بيانات الموظف منذ تقديم الطلب')
    with approvals.atomic(c):
        if r['kind']=='salary':
            if c.execute('SELECT 1 FROM payroll WHERE org=? AND period>=?',(u['org'],r['effective'][:7])).fetchone():raise core.Error('الفترة المالية مغلقة')
            c.execute('UPDATE employees SET base=?,allowance=? WHERE org=? AND id=?',(new['base'],new['allowance'],u['org'],e['id']))
        else:
            if r['kind']=='promotion':grades.promotion_guard(c,u['org'],old['position'],new['position'])
            structure.assign(c,u,{'employee':e['id'],**new})
        c.execute("UPDATE personnel_changes SET status='applied',applied_by=?,applied_at=CURRENT_TIMESTAMP WHERE org=? AND id=?",(u['id'],u['org'],r['id']));core.audit(c,u,'personnel.applied',{'id':r['id']})
    return r['id']
def cancel(c,u,d):
    r=get(c,u,d);reason=flexible.string(d.get('reason'),500,field='reason')
    if r['status'] not in ('pending','approved') or (u['id']!=r['creator'] and not executor(c,u,r)):raise core.Error('الإلغاء غير متاح')
    c.execute("UPDATE personnel_changes SET status='cancelled' WHERE org=? AND id=?",(u['org'],r['id']));core.audit(c,u,'personnel.cancelled',{'id':r['id'],'reason':reason});return r['id']
def payroll_guard(c,u,p):
    if c.execute("SELECT 1 FROM personnel_changes WHERE org=? AND kind='salary' AND status IN ('pending','approved') AND effective<=?",(u['org'],p+'-01')).fetchone():raise core.Error('يوجد تعديل راتب ينتظر الاعتماد أو التنفيذ لهذه الفترة')
def historical_salary(c,u,run,p):
    # Earlier periods use the salary immediately before the first later effective change.
    seen=set()
    for r in c.execute("SELECT employee,before_data FROM personnel_changes WHERE org=? AND kind='salary' AND status='applied' AND effective>? ORDER BY effective,id",(u['org'],p+'-01')):
        if r['employee'] in seen:continue
        seen.add(r['employee']);old=json.loads(r['before_data']);c.execute('UPDATE payroll_lines SET base=?,allowance=?,net=? WHERE org=? AND run=? AND employee=?',(old['base'],old['allowance'],old['base']+old['allowance'],u['org'],run,r['employee']))
def snapshot(c,u):
    out=[];admin=u['role']=='admin'
    for r in c.execute('SELECT r.*,e.name FROM personnel_changes r JOIN employees e ON e.org=r.org AND e.id=r.employee WHERE r.org=? ORDER BY r.id DESC',(u['org'],)):
        route=json.loads(r['route']);h=history(c,r);act=allowed(c,u,r,route,h)
        if not (u['id']==r['creator'] or u['employee']==r['employee'] or executor(c,u,r) or act or any(x['actor']==u['id'] for x in h)):continue
        if r['kind']=='salary' and u['role'] not in ('admin','finance') and (u['employee']!=r['employee'] or r['status']!='applied'):continue
        out.append({**{k:r[k] for k in ('id','employee','name','kind','effective','reason','stage','status','applied_at')},'before':json.loads(r['before_data']),'after':json.loads(r['after_data']),'total':len(route),'label':route[r['stage']-1]['label'],'actionable':act,'can_apply':r['status']=='approved' and executor(c,u,r) and r['effective']<=today().isoformat(),'can_cancel':r['status'] in ('pending','approved') and (u['id']==r['creator'] or executor(c,u,r)),**({'salary_band_review':grades.assessment(c,u['org'],r['employee'],json.loads(r['after_data'])['base'])} if r['kind']=='salary' and u['role'] in ('admin','finance') else {}),'history':[{k:x[k] for k in ('stage','decision','note','at')} for x in h]})
    return {'personnel_changes':out,'personnel_routes':{k:config(c,u['org'],k) for k in KINDS} if admin else {},'personnel_users':custom_routes.active_users(c,u['org']) if admin else []}

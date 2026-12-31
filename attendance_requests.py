"""Reviewed attendance corrections and work arrangements with frozen routes."""
import json, datetime as dt
import core, workforce, scheduling, custom_routes, approvals, flexible, access
KINDS={'correction':'تصحيح البصمة','permission':'استئذان','remote':'عمل عن بعد','field':'مهمة خارجية'}
SCHEMA='''
CREATE TABLE IF NOT EXISTS attendance_routes(org INTEGER NOT NULL REFERENCES organizations(id),kind TEXT NOT NULL,steps TEXT NOT NULL,PRIMARY KEY(org,kind));
CREATE TABLE IF NOT EXISTS attendance_requests(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('correction','permission','remote','field')),day TEXT NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,reason TEXT NOT NULL,original TEXT,route TEXT NOT NULL,stage INTEGER NOT NULL DEFAULT 1,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),creator INTEGER NOT NULL REFERENCES users(id),created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS attendance_decisions(org INTEGER NOT NULL,request INTEGER NOT NULL,stage INTEGER NOT NULL,actor INTEGER NOT NULL REFERENCES users(id),actor_employee INTEGER,decision TEXT NOT NULL,note TEXT NOT NULL,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,request,stage),FOREIGN KEY(org,request) REFERENCES attendance_requests(org,id));
'''
def config(c,org,k):
    r=c.execute('SELECT steps FROM attendance_routes WHERE org=? AND kind=?',(org,k)).fetchone();return json.loads(r[0]) if r else [{'type':'role','value':'hr'}]
def configure(c,u,d):
    core.require(u,'admin');k=d.get('kind')
    if k not in KINDS:raise core.Error('نوع الطلب: اختر نوعًا صحيحًا من القائمة',field='kind')
    steps=custom_routes.validate_steps(c,u,'leave',d.get('steps'))
    c.execute('INSERT INTO attendance_routes VALUES (?,?,?) ON CONFLICT(org,kind) DO UPDATE SET steps=excluded.steps',(u['org'],k,flexible.dump(steps)));core.audit(c,u,'attendance.route',{'kind':k});return k

def current(c,org,eid,day):
    r=c.execute('SELECT id,arrival,departure,source FROM attendance WHERE org=? AND employee=? AND day=?',(org,eid,day)).fetchone();return dict(r) if r else None

def validate(c,org,eid,k,day,start,end):
    a,b=map(scheduling.minutes,(start,end));date=core.date_value(day,'day','التاريخ');now=dt.datetime.now(dt.timezone(dt.timedelta(hours=3)))
    if not a<b:raise core.Error('وقت النهاية: يجب أن يكون بعد وقت البداية في اليوم نفسه',field='end')
    if k=='correction':
        if date>now.date() or (date==now.date() and b>now.hour*60+now.minute):raise core.Error('تاريخ التصحيح: لا يمكن تصحيح حضور في المستقبل — اختر تاريخًا ووقتًا مضيا',field='date')
        if c.execute('SELECT 1 FROM payroll WHERE org=? AND period=?',(org,day[:7])).fetchone():raise core.Error('فترة الرواتب مغلقة للتصحيح')
        if c.execute("SELECT 1 FROM overtime_requests WHERE org=? AND employee=? AND day=? AND status!='rejected'",(org,eid,day)).fetchone():raise core.Error('يوجد طلب عمل إضافي مرتبط بهذا اليوم')
    if c.execute("SELECT 1 FROM requests WHERE org=? AND employee=? AND status='approved' AND ? BETWEEN start AND end",(org,eid,day)).fetchone():raise core.Error('يوجد تعارض مع إجازة معتمدة')

def submit(c,u,d):
    core.require(u,'admin','hr','employee');eid=u['employee'] if u['role']=='employee' else d['employee'];workforce.employee(c,u,eid,True);k=d.get('kind')
    if k not in KINDS:raise core.Error('نوع الطلب: اختر نوعًا صحيحًا من القائمة',field='kind')
    day=core.date_value(d.get('day'),'day','التاريخ').isoformat();start,end=(f'{m//60:02d}:{m%60:02d}' for m in map(scheduling.minutes,(d['start'],d['end'])));reason=flexible.string(d.get('reason'),500,field='reason');validate(c,u['org'],eid,k,day,start,end)
    if c.execute("SELECT 1 FROM attendance_requests WHERE org=? AND employee=? AND day=? AND status!='rejected' AND ((kind='correction' AND ?='correction' AND status='pending') OR (kind!='correction' AND ?!='correction' AND start<? AND end>?))",(u['org'],eid,day,k,k,end,start)).fetchone():raise core.Error('طلب متداخل أو تصحيح معلق')
    before=current(c,u['org'],eid,day) if k=='correction' else None
    if k=='correction' and before and (before['arrival'],before['departure'])==(start,end):raise core.Error('لا يوجد تغيير في الحضور')
    manager=c.execute('SELECT manager FROM org_assignments WHERE org=? AND employee=?',(u['org'],eid)).fetchone();route=custom_routes.resolve(c,u,'leave',eid,manager[0] if manager else None,config(c,u['org'],k))
    users=available(c,u['org']);ids={x['id'] for x in users}
    for step in route:step['ids']=[i for i in step['ids'] if i in ids]
    if not custom_routes.feasible(route,users):raise core.Error('لا يوجد مراجع مستقل غير مقيّد')
    i=c.execute('INSERT INTO attendance_requests(org,employee,kind,day,start,end,reason,original,route,creator) VALUES (?,?,?,?,?,?,?,?,?,?)',(u['org'],eid,k,day,start,end,reason,flexible.dump(before),flexible.dump(route),u['id'])).lastrowid;core.audit(c,u,'attendance.request',{'id':i,'kind':k});return i

def history(c,r):return [dict(x) for x in c.execute('SELECT * FROM attendance_decisions WHERE org=? AND request=? ORDER BY stage',(r['org'],r['id']))]
def available(c,org):return [u for u in custom_routes.active_users(c,org) if not access.profile(c,dict(u,org=org))]
def allowed(c,u,r,route,h):
    if r['org']!=u['org'] or r['status']!='pending' or r['creator']==u['id'] or r['employee']==u['employee']:return False
    if u['id'] not in {x['id'] for x in available(c,u['org'])}:return False
    if any(x['actor']==u['id'] or (u['employee'] is not None and x['actor_employee']==u['employee']) for x in h):return False
    s=route[r['stage']-1];return u['id'] in s['ids'] and (s['type']!='role' or s['value']==u['role']) and (r['stage']!=len(route) or u['role'] in ('hr','admin'))
def decide(c,u,d):
    r=c.execute('SELECT * FROM attendance_requests WHERE org=? AND id=?',(u['org'],d.get('id'))).fetchone();decision=d.get('decision');note=flexible.string(d.get('note',''),500,False,field='note')
    if decision=='rejected' and not note:raise core.Error('سبب الرفض إلزامي: حدد سبب رفض طلب الدوام في حقل note')
    if not r or decision not in ('approved','rejected'):raise core.Error('القرار: اختر اعتماد أو رفض لطلب موجود',field='decision')
    route=json.loads(r['route']);h=history(c,r)
    if d.get('stage')!=r['stage'] or not allowed(c,u,r,route,h):raise core.Error('لا تملك صلاحية هذه المرحلة')
    final=decision=='rejected' or r['stage']==len(route)
    with approvals.atomic(c):
        if not final:
            users=available(c,u['org']);byid={x['id']:x for x in users};used=[('employee',x['actor_employee']) if x['actor_employee'] is not None else ('user',x['actor']) for x in h]+[custom_routes.identity(u)]
            remaining=[{**s,'ids':[i for i in s['ids'] if i in byid and (s['type']!='role' or s['value']==byid[i]['role']) and (j!=len(route)-1 or byid[i]['role'] in ('hr','admin'))]} for j,s in enumerate(route[r['stage']:],r['stage'])]
            if not custom_routes.feasible(remaining,users,used):raise core.Error('القرار يمنع إكمال المسار')
        if final and decision=='approved':
            workforce.employee(c,u,r['employee'],True);validate(c,r['org'],r['employee'],r['kind'],r['day'],r['start'],r['end'])
            if r['kind']=='correction':
                before=json.loads(r['original'])
                if current(c,r['org'],r['employee'],r['day'])!=before:raise core.Error('تغير سجل الحضور؛ يلزم طلب جديد')
                if before:c.execute("UPDATE attendance SET arrival=?,departure=?,source='approved_correction' WHERE org=? AND id=?",(r['start'],r['end'],r['org'],before['id']))
                else:c.execute("INSERT INTO attendance(org,employee,day,arrival,departure,source) VALUES (?,?,?,?,?,'approved_correction')",(r['org'],r['employee'],r['day'],r['start'],r['end']))
        c.execute('INSERT INTO attendance_decisions(org,request,stage,actor,actor_employee,decision,note) VALUES (?,?,?,?,?,?,?)',(r['org'],r['id'],r['stage'],u['id'],u['employee'],decision,note));c.execute('UPDATE attendance_requests SET stage=?,status=? WHERE org=? AND id=?',(r['stage'] if final else r['stage']+1,decision if final else 'pending',r['org'],r['id']));core.audit(c,u,'attendance.request_decision',{'id':r['id'],'stage':r['stage'],'decision':decision})
    return r['id']
def snapshot(c,u):
    rows=[];admin=u['role']=='admin'
    for r in c.execute('SELECT r.*,e.name FROM attendance_requests r JOIN employees e ON e.org=r.org AND e.id=r.employee WHERE r.org=? ORDER BY r.id DESC',(u['org'],)):
        route=json.loads(r['route']);h=history(c,r);actionable=allowed(c,u,r,route,h)
        if not (u['role'] in ('admin','hr') or (u['employee'] is not None and r['employee']==u['employee']) or r['creator']==u['id'] or actionable or any(x['actor']==u['id'] for x in h)):continue
        item={k:v for k,v in dict(r).items() if k not in ('route','org','creator','original')};item.update(original=json.loads(r['original']),actionable=actionable,total=len(route),current_label=route[r['stage']-1]['label'],history=[{k:x[k] for k in ('stage','decision','note','at')} for x in h]);rows.append(item)
    return {'attendance_requests':rows,'attendance_routes':{k:config(c,u['org'],k) for k in KINDS} if admin else {},'attendance_users':available(c,u['org']) if admin else []}

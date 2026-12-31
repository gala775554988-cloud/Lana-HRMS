"""Expense and business-trip claims, frozen approval paths, reviewed payroll handoff."""
import json, datetime as dt
import core, flexible, custom_routes, approvals, payroll_extra, workforce
KINDS=('expense','trip','reimbursement')
SCHEMA='''
CREATE TABLE IF NOT EXISTS expense_routes(org INTEGER NOT NULL REFERENCES organizations(id),kind TEXT NOT NULL,steps TEXT NOT NULL,PRIMARY KEY(org,kind));
CREATE TABLE IF NOT EXISTS expense_claims(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('expense','trip','reimbursement')),reference TEXT NOT NULL,description TEXT NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,amount INTEGER NOT NULL CHECK(amount>0),route TEXT NOT NULL,stage INTEGER NOT NULL DEFAULT 1,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),creator INTEGER NOT NULL REFERENCES users(id),adjustment INTEGER,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(org,id),UNIQUE(org,employee,reference),UNIQUE(org,adjustment),FOREIGN KEY(org,employee) REFERENCES employees(org,id),FOREIGN KEY(org,adjustment) REFERENCES payroll_adjustments(org,id));
CREATE TABLE IF NOT EXISTS expense_decisions(org INTEGER NOT NULL,claim INTEGER NOT NULL,stage INTEGER NOT NULL,actor INTEGER NOT NULL REFERENCES users(id),actor_employee INTEGER,decision TEXT NOT NULL,note TEXT NOT NULL,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,claim,stage),FOREIGN KEY(org,claim) REFERENCES expense_claims(org,id));
'''
def kind(v):
    if v not in KINDS:raise core.Error('نوع المطالبة: اختر نوعًا صحيحًا من القائمة',field='kind')
    return v

def config(c,org,k):
    r=c.execute('SELECT steps FROM expense_routes WHERE org=? AND kind=?',(org,k)).fetchone()
    return json.loads(r[0]) if r else [{'type':'role','value':'finance'}]

def configure(c,u,d):
    core.require(u,'admin');k=kind(d.get('kind'));steps=custom_routes.validate_steps(c,u,'loan',d.get('steps'))
    c.execute('INSERT INTO expense_routes VALUES (?,?,?) ON CONFLICT(org,kind) DO UPDATE SET steps=excluded.steps',(u['org'],k,flexible.dump(steps)));core.audit(c,u,'expense.route',{'kind':k});return k

def submit(c,u,d):
    core.require(u,'employee','hr','admin','finance');eid=u['employee'] if u['role']=='employee' else d.get('employee');workforce.employee(c,u,eid,True)
    k=kind(d.get('kind'));ref=flexible.string(d.get('reference'),80,field='reference');desc=flexible.string(d.get('description'),1000,field='description');amount=core.nonnegative(d.get('amount'))
    if not amount:raise core.Error('المبلغ يجب أن يكون موجبًا')
    start,end=(d.get(x) for x in ('start','end'))
    try:
        a,b=core.date_value(start,'start','من تاريخ'),core.date_value(end,'end','إلى تاريخ')
        if a.isoformat()!=start or b.isoformat()!=end or b<a or (b-a).days>366:raise ValueError()
    except (ValueError,TypeError):raise core.Error('فترة المصروف: أدخل تاريخي بداية ونهاية صحيحين والنهاية بعد البداية',field='end')
    m=c.execute('SELECT manager FROM org_assignments WHERE org=? AND employee=?',(u['org'],eid)).fetchone()
    route=custom_routes.resolve(c,u,'loan',eid,m[0] if m else None,config(c,u['org'],k))
    i=c.execute('INSERT INTO expense_claims(org,employee,kind,reference,description,start,end,amount,route,creator) VALUES (?,?,?,?,?,?,?,?,?,?)',(u['org'],eid,k,ref,desc,start,end,amount,flexible.dump(route),u['id'])).lastrowid
    core.audit(c,u,'expense.submitted',{'id':i});return i

def history(c,r):return [dict(x) for x in c.execute('SELECT * FROM expense_decisions WHERE org=? AND claim=? ORDER BY stage',(r['org'],r['id']))]

def allowed(c,u,r,route,h):
    if r['org']!=u['org'] or r['status']!='pending' or r['creator']==u['id'] or r['employee']==u['employee']:return False
    if u['id'] not in {x['id'] for x in custom_routes.active_users(c,u['org'])}:return False
    if any(x['actor']==u['id'] or (u['employee'] is not None and x['actor_employee']==u['employee']) for x in h):return False
    s=route[r['stage']-1]
    return u['id'] in s['ids'] and (s['type']!='role' or s['value']==u['role']) and (r['stage']!=len(route) or u['role'] in ('finance','admin'))

def decide(c,u,d):
    r=c.execute('SELECT * FROM expense_claims WHERE org=? AND id=?',(u['org'],d.get('id'))).fetchone();decision=d.get('decision');note=flexible.string(d.get('note',''),500,False,field='note')
    if not r or decision not in ('approved','rejected'):raise core.Error('القرار: اختر اعتماد أو رفض لمطالبة موجودة',field='decision')
    route=json.loads(r['route']);h=history(c,r)
    if d.get('stage')!=r['stage'] or not allowed(c,u,r,route,h):raise core.Error('لا تملك صلاحية هذه المرحلة')
    final=decision=='rejected' or r['stage']==len(route)
    with approvals.atomic(c):
        if not final:
            users=custom_routes.active_users(c,u['org']);byid={x['id']:x for x in users};used=[('employee',x['actor_employee']) if x['actor_employee'] is not None else ('user',x['actor']) for x in h]+[custom_routes.identity(u)]
            remaining=[{**s,'ids':[i for i in s['ids'] if i in byid and (s['type']!='role' or s['value']==byid[i]['role']) and (j!=len(route)-1 or byid[i]['role'] in ('finance','admin'))]} for j,s in enumerate(route[r['stage']:],r['stage'])]
            if not custom_routes.feasible(remaining,users,used):raise core.Error('القرار يمنع إكمال المسار')
        c.execute('INSERT INTO expense_decisions(org,claim,stage,actor,actor_employee,decision,note) VALUES (?,?,?,?,?,?,?)',(u['org'],r['id'],r['stage'],u['id'],u['employee'],decision,note));c.execute('UPDATE expense_claims SET stage=?,status=? WHERE org=? AND id=?',(r['stage'] if final else r['stage']+1,decision if final else 'pending',u['org'],r['id']));core.audit(c,u,'expense.decided',{'id':r['id'],'decision':decision,'stage':r['stage']})
    return r['id']

def handoff(c,u,d):
    core.require(u,'admin','finance');r=c.execute("SELECT * FROM expense_claims WHERE org=? AND id=? AND status='approved' AND adjustment IS NULL",(u['org'],d.get('id'))).fetchone()
    if not r or r['employee']==u['employee'] or r['creator']==u['id']:raise core.Error('المطالبة غير متاحة للترحيل')
    with approvals.atomic(c):
        i=payroll_extra.create(c,u,{'employee':r['employee'],'period':d.get('period'),'kind':'allowance','amount':r['amount'],'reference':'EXP-'+str(r['id']),'note':'مطالبة مصروفات '+str(r['id'])+' — مراجعة مالية لازمة'})
        c.execute('UPDATE expense_claims SET adjustment=? WHERE org=? AND id=?',(i,u['org'],r['id']));core.audit(c,u,'expense.payroll_handoff',{'id':r['id'],'adjustment':i})
    return i

def snapshot(c,u):
    rows=[];admin=u['role']=='admin'
    for r in c.execute('SELECT x.*,e.name,a.status AS adjustment_status,a.period AS payroll_period,l.run FROM expense_claims x JOIN employees e ON e.org=x.org AND e.id=x.employee LEFT JOIN payroll_adjustments a ON a.org=x.org AND a.id=x.adjustment LEFT JOIN payroll_adjustment_lines l ON l.org=a.org AND l.adjustment=a.id WHERE x.org=? ORDER BY x.id DESC',(u['org'],)):
        route=json.loads(r['route']);h=history(c,r);actionable=allowed(c,u,r,route,h)
        if not (u['role'] in ('admin','finance') or r['employee']==u['employee'] or r['creator']==u['id'] or actionable or any(x['actor']==u['id'] for x in h)):continue
        item={k:v for k,v in dict(r).items() if k not in ('route','org','creator')};item.update(actionable=actionable,total=len(route),current_label=route[r['stage']-1]['label'],can_handoff=u['role'] in ('admin','finance') and r['status']=='approved' and r['adjustment'] is None and r['creator']!=u['id'] and r['employee']!=u['employee'],history=[{k:x[k] for k in ('stage','decision','note','at')} for x in h]);rows.append(item)
    return {'expenses':rows,'expense_routes':{k:config(c,u['org'],k) for k in KINDS} if admin else {},'expense_users':custom_routes.active_users(c,u['org']) if admin else []}

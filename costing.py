"""Approved monthly cost allocations; frozen payroll snapshots, no ledger posting."""
import core, grades, structure, workforce, loans, approvals, custom_routes
SCHEMA='''
CREATE TABLE IF NOT EXISTS cost_centers(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),code TEXT NOT NULL,name TEXT NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('branch','department','project')),branch INTEGER,department INTEGER,UNIQUE(org,id),UNIQUE(org,code),FOREIGN KEY(org,branch) REFERENCES branches(org,id),FOREIGN KEY(org,department) REFERENCES departments(org,id));
CREATE TABLE IF NOT EXISTS cost_plans(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,effective TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),creator INTEGER NOT NULL REFERENCES users(id),reviewer INTEGER REFERENCES users(id),note TEXT NOT NULL,decision_note TEXT,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE UNIQUE INDEX IF NOT EXISTS cost_plan_pending ON cost_plans(org,employee,effective) WHERE status='pending';
CREATE TABLE IF NOT EXISTS cost_plan_parts(org INTEGER NOT NULL,plan INTEGER NOT NULL,center INTEGER NOT NULL,bps INTEGER NOT NULL CHECK(bps BETWEEN 1 AND 10000),PRIMARY KEY(org,plan,center),FOREIGN KEY(org,plan) REFERENCES cost_plans(org,id),FOREIGN KEY(org,center) REFERENCES cost_centers(org,id));
CREATE TABLE IF NOT EXISTS cost_run_parts(org INTEGER NOT NULL,run INTEGER NOT NULL,employee INTEGER NOT NULL,center INTEGER NOT NULL,code TEXT NOT NULL,name TEXT NOT NULL,bps INTEGER NOT NULL,gross INTEGER NOT NULL,net INTEGER NOT NULL,plan INTEGER,PRIMARY KEY(org,run,employee,center),FOREIGN KEY(org,run) REFERENCES payroll(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id),FOREIGN KEY(org,plan) REFERENCES cost_plans(org,id));
'''
def create(c,u,d):
    grades.require(c,u,'admin','finance');k=d.get('kind');code=structure.clean(d,'code').upper();name=structure.clean(d,'name');b=dep=None
    if k=='branch':b=structure.lookup(c,u,'branches',d.get('branch'))['id']
    elif k=='department':
        r=structure.lookup(c,u,'departments',d.get('department'));dep=r['id'];b=r['branch']
    elif k!='project':raise core.Error('نوع مركز التكلفة: اختر فرعًا أو قسمًا أو مشروعًا',field='kind')
    if code=='UNALLOCATED' or c.execute('SELECT 1 FROM cost_centers WHERE org=? AND code=?',(u['org'],code)).fetchone():raise core.Error('رمز مركز التكلفة غير متاح')
    i=c.execute('INSERT INTO cost_centers(org,code,name,kind,branch,department) VALUES(?,?,?,?,?,?)',(u['org'],code,name,k,b,dep)).lastrowid;core.audit(c,u,'cost.center.created',{'id':i});return i

def unlocked(c,u,p):
    if c.execute('SELECT 1 FROM payroll WHERE org=? AND period>=?',(u['org'],p)).fetchone():raise core.Error('يوجد مسير في فترة السريان أو بعدها')

def propose(c,u,d):
    grades.require(c,u,'admin','finance');eid=d.get('employee');workforce.employee(c,u,eid,True);p=loans.period(d.get('effective'));note=structure.clean(d,'note');parts=d.get('parts')
    if type(eid) is not int or not isinstance(parts,list) or not 1<=len(parts)<=20:raise core.Error('حدد الموظف ومن 1 إلى 20 مركزًا')
    seen=set();total=0;rows=[]
    for x in parts:
        if not isinstance(x,dict):raise core.Error('التوزيع: كل جزء يحتاج مركز تكلفة ونسبة صحيحة',field='parts')
        center=structure.lookup(c,u,'cost_centers',x.get('center'))['id'];bps=x.get('bps')
        if type(bps) is not int or not 1<=bps<=10000 or center in seen:raise core.Error('النسبة: بين 0.01% و100% ولكل مركز مرة واحدة فقط',field='parts')
        seen.add(center);total+=bps;rows.append((center,bps))
    if total!=10000:raise core.Error('مجموع نسب التوزيع يجب أن يساوي 100%')
    with approvals.atomic(c):
        unlocked(c,u,p)
        if c.execute("SELECT 1 FROM cost_plans WHERE org=? AND employee=? AND effective=? AND status='pending'",(u['org'],eid,p)).fetchone():raise core.Error('يوجد توزيع معلق لنفس الفترة')
        i=c.execute('INSERT INTO cost_plans(org,employee,effective,creator,note) VALUES(?,?,?,?,?)',(u['org'],eid,p,u['id'],note)).lastrowid
        c.executemany('INSERT INTO cost_plan_parts VALUES(?,?,?,?)',[(u['org'],i,k,v) for k,v in rows]);core.audit(c,u,'cost.plan.proposed',{'id':i})
    return i

def can_review(c,u,r):
    a=c.execute('SELECT id,employee FROM users WHERE org=? AND id=?',(u['org'],r['creator'])).fetchone()
    return bool(r['status']=='pending' and a and custom_routes.identity(a)!=custom_routes.identity(u) and u['employee']!=r['employee'])

def decide(c,u,d):
    grades.require(c,u,'admin','finance');r=structure.lookup(c,u,'cost_plans',d.get('id'));status=d.get('decision');note=structure.clean(d,'note')
    if status not in ('approved','rejected') or not can_review(c,u,r):raise core.Error('يلزم مراجع مستقل وتوزيع معلق')
    with approvals.atomic(c):
        if status=='approved':unlocked(c,u,r['effective']);workforce.employee(c,u,r['employee'],True)
        if c.execute("UPDATE cost_plans SET status=?,reviewer=?,decision_note=? WHERE org=? AND id=? AND status='pending'",(status,u['id'],note,u['org'],r['id'])).rowcount!=1:raise core.Error('تمت المراجعة مسبقًا')
        core.audit(c,u,'cost.plan.decided',{'id':r['id'],'decision':status})
    return r['id']

def split(amount,parts):
    # Largest remainder, deterministic by center id; preserves every halala.
    q=[(amount*b//10000,amount*b%10000,k) for k,b in parts];left=amount-sum(x[0] for x in q)
    extra={x[2] for x in sorted(q,key=lambda x:(-x[1],x[2]))[:left]};return {k:n+int(k in extra) for n,_,k in q}

def freeze(c,u,run,p):
    org=u['org']
    for l in c.execute('SELECT * FROM payroll_lines WHERE org=? AND run=?',(org,run)).fetchall():
        e=l['employee'];r=c.execute("SELECT * FROM cost_plans WHERE org=? AND employee=? AND effective<=? AND status='approved' ORDER BY effective DESC,id DESC LIMIT 1",(org,e,p)).fetchone()
        if c.execute("SELECT 1 FROM cost_plans WHERE org=? AND employee=? AND effective<=? AND effective>=? AND status='pending'",(org,e,p,r['effective'] if r else '0000-00')).fetchone():raise core.Error('توجد توزيعات تكلفة غير مراجعة للفترة')
        rows=[dict(x) for x in c.execute('SELECT p.center,p.bps,s.code,s.name FROM cost_plan_parts p JOIN cost_centers s ON s.org=p.org AND s.id=p.center WHERE p.org=? AND p.plan=? ORDER BY p.center',(org,r['id']))] if r else [{'center':0,'bps':10000,'code':'UNALLOCATED','name':'غير موزع'}]
        parts=[(x['center'],x['bps']) for x in rows]
        if sum(v for _,v in parts)!=10000:raise core.Error('توزيع تكلفة غير مكتمل')
        gross=split(l['base']+l['allowance'],parts);net=split(l['net'],parts)
        c.executemany('INSERT INTO cost_run_parts VALUES(?,?,?,?,?,?,?,?,?,?)',[(org,run,e,x['center'],x['code'],x['name'],x['bps'],gross[x['center']],net[x['center']],r['id'] if r else None) for x in rows])

def snapshot(c,u):
    if u['role'] not in ('admin','finance') or grades.access.profile(c,u):return {}
    org=u['org'];plans=[]
    for r in c.execute('SELECT p.*,e.name FROM cost_plans p JOIN employees e ON e.org=p.org AND e.id=p.employee WHERE p.org=? ORDER BY p.effective DESC,p.id DESC',(org,)):
        x=dict(r);x['can_review']=can_review(c,u,r);x['parts']=[dict(y) for y in c.execute('SELECT p.center,p.bps,s.code,s.name FROM cost_plan_parts p JOIN cost_centers s ON s.org=p.org AND s.id=p.center WHERE p.org=? AND p.plan=? ORDER BY p.center',(org,r['id']))];plans.append(x)
    return {'cost_centers':[dict(r) for r in c.execute('SELECT * FROM cost_centers WHERE org=? ORDER BY code',(org,))],'cost_branches':[dict(r) for r in c.execute('SELECT id,name FROM branches WHERE org=? ORDER BY id',(org,))],'cost_departments':[dict(r) for r in c.execute('SELECT d.id,d.name,b.name AS branch FROM departments d JOIN branches b ON b.org=d.org AND b.id=d.branch WHERE d.org=? ORDER BY d.id',(org,))],'cost_plans':plans,'cost_summary':[dict(r) for r in c.execute('SELECT p.period,p.status,x.code,x.name,SUM(x.gross) AS gross,SUM(x.net) AS net,COUNT(*) AS employees FROM cost_run_parts x JOIN payroll p ON p.org=x.org AND p.id=x.run WHERE x.org=? GROUP BY x.run,p.period,p.status,x.code,x.name ORDER BY p.period DESC,x.code',(org,))]}

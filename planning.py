"""Annual workforce plans and review links. Budgets are advisory, not payroll authorizations."""
import core, grades, structure, personnel_changes as pc, custom_routes, approvals
SCHEMA='''
CREATE TABLE IF NOT EXISTS workforce_plans(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,position INTEGER NOT NULL,year INTEGER NOT NULL,revision INTEGER NOT NULL,target INTEGER NOT NULL CHECK(target BETWEEN 0 AND 10000),annual_budget INTEGER NOT NULL CHECK(annual_budget>=0),status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),creator INTEGER NOT NULL REFERENCES users(id),reviewer INTEGER REFERENCES users(id),note TEXT NOT NULL,decision_note TEXT,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,decided_at TEXT,UNIQUE(org,position,year,revision),FOREIGN KEY(org,position) REFERENCES positions(org,id));
CREATE UNIQUE INDEX IF NOT EXISTS workforce_plan_pending ON workforce_plans(org,position,year) WHERE status='pending';
CREATE TABLE IF NOT EXISTS annual_reviews(org INTEGER NOT NULL,employee INTEGER NOT NULL,year INTEGER NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('salary','promotion')),change_id INTEGER NOT NULL,PRIMARY KEY(org,employee,year,kind),UNIQUE(org,change_id),FOREIGN KEY(org,employee) REFERENCES employees(org,id),FOREIGN KEY(org,change_id) REFERENCES personnel_changes(org,id));
'''
def year(v):
    if type(v) is not int or not 2000<=v<=2100:raise core.Error('السنة: بين 2000 و2100',field='year')
    return v

def propose(c,u,d):
    grades.require(c,u,'admin','finance');p=structure.lookup(c,u,'positions',d.get('position'));y=year(d.get('year'));n=d.get('target');budget=core.nonnegative(d.get('annual_budget'));note=structure.clean(d,'note')
    if type(n) is not int or not 0<=n<=10000 or (n==0 and budget!=0) or (n>0 and budget==0):raise core.Error('عدد الوظائف والميزانية غير متوافقين')
    with approvals.atomic(c):
        if c.execute("SELECT 1 FROM workforce_plans WHERE org=? AND position=? AND year=? AND status='pending'",(u['org'],p['id'],y)).fetchone():raise core.Error('توجد خطة قيد المراجعة')
        rev=c.execute('SELECT COALESCE(MAX(revision),0) FROM workforce_plans WHERE org=? AND position=? AND year=?',(u['org'],p['id'],y)).fetchone()[0]+1
        i=c.execute('INSERT INTO workforce_plans(org,position,year,revision,target,annual_budget,creator,note) VALUES(?,?,?,?,?,?,?,?)',(u['org'],p['id'],y,rev,n,budget,u['id'],note)).lastrowid
        core.audit(c,u,'planning.proposed',{'id':i})
    return i

def can_review(c,u,r):
    a=c.execute('SELECT id,employee FROM users WHERE org=? AND id=?',(u['org'],r['creator'])).fetchone()
    return bool(r['status']=='pending' and a and custom_routes.identity(a)!=custom_routes.identity(u))

def decide(c,u,d):
    grades.require(c,u,'admin','finance');r=structure.lookup(c,u,'workforce_plans',d.get('id'));decision=d.get('decision');note=structure.clean(d,'note')
    if decision not in ('approved','rejected') or not can_review(c,u,r):raise core.Error('يلزم مراجع مستقل وخطة معلقة')
    with approvals.atomic(c):
        changed=c.execute("UPDATE workforce_plans SET status=?,reviewer=?,decision_note=?,decided_at=CURRENT_TIMESTAMP WHERE org=? AND id=? AND status='pending'",(decision,u['id'],note,u['org'],r['id'])).rowcount
        if changed!=1:raise core.Error('تمت مراجعة الخطة مسبقًا')
        core.audit(c,u,'planning.decided',{'id':r['id'],'decision':decision})
    return r['id']

def annual(c,u,d):
    k=d.get('kind')
    if k not in ('salary','promotion'):raise core.Error('نوع المراجعة: اختر راتب أو ترقية',field='kind')
    grades.require(c,u,*custom_routes.final_roles(pc.category(k)));y=year(d.get('year'));eid=d.get('employee')
    if type(eid) is not int or y!=pc.today().year:raise core.Error('المراجعة للسنة الحالية فقط')
    with approvals.atomic(c):
        if c.execute('SELECT 1 FROM annual_reviews WHERE org=? AND employee=? AND year=? AND kind=?',(u['org'],eid,y,k)).fetchone():raise core.Error('توجد مراجعة سنوية لهذا النوع')
        i=pc.submit(c,u,d)
        c.execute('INSERT INTO annual_reviews VALUES(?,?,?,?,?)',(u['org'],eid,y,k,i));core.audit(c,u,'planning.annual_review',{'id':i,'year':y,'kind':k})
    return i

def snapshot(c,u):
    if u['role'] not in ('admin','hr','finance') or grades.access.profile(c,u):return {}
    org=u['org'];fin=u['role'] in ('admin','finance');hr=u['role'] in ('admin','hr')
    plans=[]
    for r in c.execute('SELECT w.*,p.title,d.name AS department,b.name AS branch FROM workforce_plans w JOIN positions p ON p.org=w.org AND p.id=w.position JOIN departments d ON d.org=p.org AND d.id=p.department JOIN branches b ON b.org=d.org AND b.id=d.branch WHERE w.org=? ORDER BY w.year DESC,w.position,w.revision DESC',(org,)):
        if not fin and r['status']!='approved':continue
        active=bool(r['status']=='approved' and not c.execute("SELECT 1 FROM workforce_plans WHERE org=? AND position=? AND year=? AND status='approved' AND revision>?",(org,r['position'],r['year'],r['revision'])).fetchone())
        if not fin and not active:continue
        n,total=c.execute('SELECT COUNT(*),COALESCE(SUM(e.base+e.allowance),0) FROM org_assignments a JOIN employees e ON e.org=a.org AND e.id=a.employee WHERE a.org=? AND a.position=? AND e.active=1',(org,r['position'])).fetchone()
        x={k:r[k] for k in ('id','position','year','revision','target','status','title','department','branch')};x.update(active=active,current=n,gap=r['target']-n)
        if fin:x.update(annual_budget=r['annual_budget'],annualized_current=total*12,budget_gap=r['annual_budget']-total*12,note=r['note'],decision_note=r['decision_note'],can_review=can_review(c,u,r))
        plans.append(x)
    reviews=[dict(r) for r in c.execute('SELECT a.year,a.kind,a.change_id,a.employee,e.name,p.status,p.effective FROM annual_reviews a JOIN personnel_changes p ON p.org=a.org AND p.id=a.change_id JOIN employees e ON e.org=a.org AND e.id=a.employee WHERE a.org=? ORDER BY a.year DESC,a.change_id DESC',(org,)) if (r['kind']=='salary' and fin) or (r['kind']=='promotion' and hr)]
    return {'workforce_plans':plans,'annual_reviews':reviews,'planning_year':pc.today().year}

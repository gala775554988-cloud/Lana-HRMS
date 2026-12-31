"""Performance cycles, weighted goals, self assessments and independent review."""
import datetime as dt
import core, structure, workforce
SCHEMA='''
CREATE TABLE IF NOT EXISTS performance_cycles(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),title TEXT NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','open','closed')),UNIQUE(org,id),UNIQUE(org,title));
CREATE TABLE IF NOT EXISTS performance_reviews(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,cycle INTEGER NOT NULL,employee INTEGER NOT NULL,manager INTEGER NOT NULL,status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','self_review','manager_review','finalized')),self_note TEXT,manager_note TEXT,score INTEGER CHECK(score BETWEEN 0 AND 10000),finalized_by INTEGER REFERENCES users(id),UNIQUE(org,id),UNIQUE(org,cycle,employee),CHECK(employee<>manager),FOREIGN KEY(org,cycle) REFERENCES performance_cycles(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id),FOREIGN KEY(org,manager) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS performance_goals(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,review INTEGER NOT NULL,title TEXT NOT NULL,target INTEGER NOT NULL CHECK(target>0),unit TEXT NOT NULL,weight INTEGER NOT NULL CHECK(weight BETWEEN 1 AND 100),actual INTEGER CHECK(actual>=0),rating INTEGER CHECK(rating BETWEEN 0 AND 100),UNIQUE(org,id),FOREIGN KEY(org,review) REFERENCES performance_reviews(org,id));
'''
def clean(d,k,n=150):
    v=d.get(k)
    label={'name':'الاسم','title':'العنوان','note':'الملاحظات'}.get(k,k)
    if not isinstance(v,str) or not v.strip() or len(v.strip())>n:raise core.Error(f"{label}: حقل مطلوب بحد أقصى {n} حرفًا",field=k)
    return v.strip()
def get(c,u,table,i):return structure.lookup(c,u,table,i)
def event(c,u,k,i):core.audit(c,u,'performance.'+k,{'id':i});return i
def cycle(c,u,d):
    core.require(u,'admin','hr');a=core.date_value(d.get('start'),'start','تاريخ البداية');b=core.date_value(d.get('end'),'end','تاريخ النهاية')
    if not 0<=(b-a).days<=366:raise core.Error('فترة دورة التقييم: النهاية بعد البداية وبحد أقصى 366 يومًا',field='end')
    i=c.execute('INSERT INTO performance_cycles(org,title,start,end) VALUES (?,?,?,?)',(u['org'],clean(d,'title'),a.isoformat(),b.isoformat())).lastrowid;return event(c,u,'cycle.created',i)
def transition(c,u,d):
    core.require(u,'admin','hr');r=get(c,u,'performance_cycles',d['id']);s=d['status']
    if (r['status'],s) not in [('draft','open'),('open','closed')]:raise core.Error('انتقال غير مسموح')
    reviews=c.execute('SELECT * FROM performance_reviews WHERE org=? AND cycle=?',(u['org'],r['id'])).fetchall()
    if s=='open' and (not reviews or any(c.execute('SELECT COALESCE(SUM(weight),0) FROM performance_goals WHERE org=? AND review=?',(u['org'],x['id'])).fetchone()[0]!=100 for x in reviews)):raise core.Error('يجب تحديد أهداف بأوزان مجموعها 100 لكل موظف')
    if s=='closed' and any(x['status']!='finalized' for x in reviews):raise core.Error('توجد تقييمات غير معتمدة')
    c.execute('UPDATE performance_cycles SET status=? WHERE org=? AND id=?',(s,u['org'],r['id']));return event(c,u,'cycle.'+s,r['id'])
def assign(c,u,d):
    core.require(u,'admin','hr');r=get(c,u,'performance_cycles',d['cycle']);e=workforce.employee(c,u,d['employee'],True)
    if r['status']!='draft':raise core.Error('الدورة ليست مسودة')
    m=c.execute('SELECT manager FROM org_assignments WHERE org=? AND employee=?',(u['org'],e['id'])).fetchone()
    if not m or m['manager'] is None:raise core.Error('يجب تعيين مدير مباشر في الهيكل التنظيمي')
    workforce.employee(c,u,m['manager'],True)
    i=c.execute('INSERT INTO performance_reviews(org,cycle,employee,manager) VALUES (?,?,?,?)',(u['org'],r['id'],e['id'],m['manager'])).lastrowid;return event(c,u,'review.assigned',i)
def goal(c,u,d):
    core.require(u,'admin','hr');r=get(c,u,'performance_reviews',d['review']);cy=get(c,u,'performance_cycles',r['cycle']);w=d['weight'];t=core.nonnegative(d['target'])
    if cy['status']!='draft' or not t or type(w) is not int or not 1<=w<=100:raise core.Error('الهدف والوزن: عنوان الهدف مطلوب والوزن بين 1 و100 والدورة في حالة مسودة',field='weight')
    if c.execute('SELECT COALESCE(SUM(weight),0) FROM performance_goals WHERE org=? AND review=?',(u['org'],r['id'])).fetchone()[0]+w>100:raise core.Error('مجموع الأوزان يتجاوز 100')
    i=c.execute('INSERT INTO performance_goals(org,review,title,target,unit,weight) VALUES (?,?,?,?,?,?)',(u['org'],r['id'],clean(d,'title'),t,clean(d,'unit',40),w)).lastrowid;return event(c,u,'goal.created',i)
def assess(c,u,d):
    r=get(c,u,'performance_reviews',d['id']);cy=get(c,u,'performance_cycles',r['cycle']);phase=d['phase']
    if cy['status']!='open':raise core.Error('الدورة غير مفتوحة')
    if phase=='self' and u['employee']==r['employee'] and r['status']=='draft':field='actual';next_status='self_review';note='self_note'
    elif phase=='manager' and u['employee']==r['manager'] and r['status']=='self_review':field='rating';next_status='manager_review';note='manager_note'
    else:raise core.Error('التقييم: غير مخول لهذه المرحلة أو المرحلة غير متاحة الآن',field='stage')
    goals=c.execute('SELECT * FROM performance_goals WHERE org=? AND review=?',(u['org'],r['id'])).fetchall();vals=d['values'];comment=clean(d,'note',1000)
    if not isinstance(vals,dict) or set(vals)!={str(g['id']) for g in goals} or not goals:raise core.Error('أكمل جميع الأهداف')
    for v in vals.values():
        core.nonnegative(v)
        if field=='rating' and v>100:raise core.Error('التقييم من صفر إلى 100')
    score=sum(g['weight']*vals[str(g['id'])] for g in goals) if field=='rating' else None
    for g in goals:c.execute(f'UPDATE performance_goals SET {field}=? WHERE org=? AND id=?',(vals[str(g['id'])],u['org'],g['id']))
    c.execute(f'UPDATE performance_reviews SET status=?,{note}=?,score=? WHERE org=? AND id=?',(next_status,comment,score,u['org'],r['id']));return event(c,u,'review.'+next_status,r['id'])
def finalize(c,u,d):
    core.require(u,'admin','hr');r=get(c,u,'performance_reviews',d['id'])
    if r['status']!='manager_review' or u['employee'] in (r['employee'],r['manager']) or get(c,u,'performance_cycles',r['cycle'])['status']!='open':raise core.Error('الاعتماد يتطلب مراجعًا مستقلًا بعد تقييم المدير')
    c.execute("UPDATE performance_reviews SET status='finalized',finalized_by=? WHERE org=? AND id=?",(u['id'],u['org'],r['id']));return event(c,u,'review.finalized',r['id'])
def snapshot(c,u):
    out={'performance_cycles':[],'performance_reviews':[],'performance_goals':[],'performance_employee':u['employee']}
    if u['role']=='finance':return out
    args=(u['org'],);scope=''
    if u['role'] not in ('admin','hr'):scope=' AND (r.employee=? OR r.manager=?)';args+=(u['employee'],u['employee'])
    out['performance_reviews']=[dict(r) for r in c.execute('SELECT r.*,e.name,m.name AS manager_name FROM performance_reviews r JOIN employees e ON e.org=r.org AND e.id=r.employee JOIN employees m ON m.org=r.org AND m.id=r.manager WHERE r.org=?'+scope+' ORDER BY r.id DESC',args)]
    ids={r['id'] for r in out['performance_reviews']};cycles={r['cycle'] for r in out['performance_reviews']}
    out['performance_cycles']=[dict(r) for r in c.execute('SELECT * FROM performance_cycles WHERE org=? ORDER BY id DESC',(u['org'],)) if u['role'] in ('admin','hr') or r['id'] in cycles]
    out['performance_goals']=[dict(r) for r in c.execute('SELECT * FROM performance_goals WHERE org=? ORDER BY id',(u['org'],)) if r['review'] in ids]
    return out

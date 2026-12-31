"""Training catalogue, enrollment, verified completion and individual development plans."""
import datetime as dt
import core, workforce
SCHEMA='''
CREATE TABLE IF NOT EXISTS training_courses(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),title TEXT NOT NULL,provider TEXT NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,hours INTEGER NOT NULL CHECK(hours>0),capacity INTEGER NOT NULL CHECK(capacity>0),status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','closed','cancelled')),UNIQUE(org,id));
CREATE TABLE IF NOT EXISTS training_enrollments(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,course INTEGER NOT NULL,employee INTEGER NOT NULL,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','submitted','completed','returned')),requested_by INTEGER NOT NULL REFERENCES users(id),reviewed_by INTEGER REFERENCES users(id),evidence TEXT,certificate TEXT,completed_by INTEGER REFERENCES users(id),UNIQUE(org,course,employee),UNIQUE(org,certificate),FOREIGN KEY(org,course) REFERENCES training_courses(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS development_plans(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,title TEXT NOT NULL,goal TEXT NOT NULL,due TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','submitted','completed')),created_by INTEGER NOT NULL REFERENCES users(id),evidence TEXT,completed_by INTEGER REFERENCES users(id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
'''
def clean(d,k,n=200):
    v=d[k]
    label={'title':'العنوان','provider':'المزود','goal':'الهدف','evidence':'الإثبات'}.get(k,k)
    if not isinstance(v,str) or not v.strip() or len(v.strip())>n:raise core.Error(f"{label}: حقل مطلوب بحد أقصى {n} حرفًا",field=k)
    return v.strip()
def date(d,k):return core.date_value(d.get(k),k,{'start':'تاريخ البداية','end':'تاريخ النهاية','due':'تاريخ الاستحقاق'}.get(k,'التاريخ')).isoformat()
def today():return dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).date().isoformat()
def get(c,u,t,i):
    r=c.execute(f'SELECT * FROM {t} WHERE org=? AND id=?',(u['org'],i)).fetchone()
    if not r:raise core.Error('السجل غير موجود')
    return r
def event(c,u,k,i):core.audit(c,u,'training.'+k,{'id':i});return i
def staff(u):core.require(u,'admin','hr')
def create(c,u,d):
    staff(u);a,b=date(d,'start'),date(d,'end');h,n=d['hours'],d['capacity']
    if a>b or type(h) is not int or not 1<=h<=10000 or type(n) is not int or not 1<=n<=10000:raise core.Error('الساعات والسعة: كلٌّ بين 1 و10,000، وتاريخ النهاية بعد البداية',field='hours')
    i=c.execute('INSERT INTO training_courses(org,title,provider,start,end,hours,capacity) VALUES (?,?,?,?,?,?,?)',(u['org'],clean(d,'title'),clean(d,'provider'),a,b,h,n)).lastrowid;return event(c,u,'course.created',i)
def enroll(c,u,d):
    core.require(u,'admin','hr','employee');r=get(c,u,'training_courses',d['course']);eid=u['employee'] if u['role']=='employee' else d['employee']
    if u['role']=='employee' and d.get('employee',eid)!=eid:raise core.Error('لا يمكنك التسجيل لموظف آخر')
    workforce.employee(c,u,eid,True)
    if r['status']!='open' or r['end']<today():raise core.Error('التسجيل مغلق')
    if c.execute('SELECT 1 FROM training_enrollments WHERE org=? AND course=? AND employee=?',(u['org'],r['id'],eid)).fetchone():raise core.Error('سبق التسجيل')
    i=c.execute('INSERT INTO training_enrollments(org,course,employee,requested_by) VALUES (?,?,?,?)',(u['org'],r['id'],eid,u['id'])).lastrowid;return event(c,u,'enrolled',i)
def decide(c,u,d):
    staff(u);r=get(c,u,'training_enrollments',d['id']);course=get(c,u,'training_courses',r['course']);s=d['status']
    if r['status']!='pending' or s not in ('approved','rejected') or u['employee']==r['employee'] or r['requested_by']==u['id']:raise core.Error('يلزم مراجع مستقل لطلب معلق')
    if s=='approved':
        workforce.employee(c,u,r['employee'],True)
        if course['status']!='open' or course['end']<today():raise core.Error('الدورة مغلقة')
        n=c.execute("SELECT COUNT(*) FROM training_enrollments WHERE org=? AND course=? AND status IN ('approved','submitted','completed','returned')",(u['org'],course['id'])).fetchone()[0]
        if n>=course['capacity']:raise core.Error('اكتملت المقاعد')
    c.execute('UPDATE training_enrollments SET status=?,reviewed_by=? WHERE org=? AND id=?',(s,u['id'],u['org'],r['id']));return event(c,u,'enrollment.'+s,r['id'])
def submit(c,u,d):
    core.require(u,'employee');r=get(c,u,'training_enrollments',d['id']);course=get(c,u,'training_courses',r['course'])
    if r['employee']!=u['employee'] or r['status'] not in ('approved','returned') or course['status']=='cancelled' or today()<course['end']:raise core.Error('لا يمكن تقديم إثبات الإتمام')
    c.execute("UPDATE training_enrollments SET status='submitted',evidence=? WHERE org=? AND id=?",(clean(d,'evidence',2000),u['org'],r['id']));return event(c,u,'completion.submitted',r['id'])
def complete(c,u,d):
    staff(u);r=get(c,u,'training_enrollments',d['id']);s=d['status']
    if r['status']!='submitted' or u['employee']==r['employee'] or s not in ('completed','returned'):raise core.Error('يلزم إثبات إتمام ومراجع مستقل')
    cert=clean(d,'certificate',100) if s=='completed' else None
    c.execute('UPDATE training_enrollments SET status=?,certificate=?,completed_by=? WHERE org=? AND id=?',(s,cert,u['id'],u['org'],r['id']));return event(c,u,'completion.'+s,r['id'])
def close(c,u,d):
    staff(u);r=get(c,u,'training_courses',d['id']);s=d['status']
    if r['status']!='open' or s not in ('closed','cancelled'):raise core.Error('حالة الدورة: اختر إغلاق أو إلغاء لدورة مفتوحة',field='status')
    if c.execute("SELECT 1 FROM training_enrollments WHERE org=? AND course=? AND status NOT IN ('rejected','completed')",(u['org'],r['id'])).fetchone():raise core.Error('توجد تسجيلات لم تنتهِ')
    if s=='cancelled' and c.execute("SELECT 1 FROM training_enrollments WHERE org=? AND course=? AND status='completed'",(u['org'],r['id'])).fetchone():raise core.Error('لا يمكن إلغاء دورة مكتملة')
    c.execute('UPDATE training_courses SET status=? WHERE org=? AND id=?',(s,u['org'],r['id']));return event(c,u,'course.'+s,r['id'])
def plan(c,u,d):
    staff(u);e=workforce.employee(c,u,d['employee'],True);due=date(d,'due')
    if due<today():raise core.Error('تاريخ الاستحقاق سابق')
    i=c.execute('INSERT INTO development_plans(org,employee,title,goal,due,created_by) VALUES (?,?,?,?,?,?)',(u['org'],e['id'],clean(d,'title'),clean(d,'goal',2000),due,u['id'])).lastrowid;return event(c,u,'plan.created',i)
def plan_submit(c,u,d):
    core.require(u,'employee');r=get(c,u,'development_plans',d['id'])
    if r['employee']!=u['employee'] or r['status']!='open':raise core.Error('لا يمكن تحديث الخطة')
    c.execute("UPDATE development_plans SET status='submitted',evidence=? WHERE org=? AND id=?",(clean(d,'evidence',2000),u['org'],r['id']));return event(c,u,'plan.submitted',r['id'])
def plan_review(c,u,d):
    staff(u);r=get(c,u,'development_plans',d['id']);s=d['status']
    if r['status']!='submitted' or r['employee']==u['employee'] or s not in ('open','completed'):raise core.Error('يلزم مراجع مستقل')
    c.execute('UPDATE development_plans SET status=?,completed_by=? WHERE org=? AND id=?',(s,u['id'] if s=='completed' else None,u['org'],r['id']));return event(c,u,'plan.'+s,r['id'])
def snapshot(c,u):
    out={'training_courses':[],'training_enrollments':[],'development_plans':[],'training_actor':u['id']}
    if u['role']=='finance':return out
    args=(u['org'],); scope=''
    if u['role']=='employee':scope=' AND r.employee=?';args+=(u['employee'],)
    for t,key in [('training_enrollments','training_enrollments'),('development_plans','development_plans')]:out[key]=[dict(r) for r in c.execute(f'SELECT r.*,e.name FROM {t} r JOIN employees e ON e.org=r.org AND e.id=r.employee WHERE r.org=?'+scope+' ORDER BY r.id DESC',args)]
    ids={r['course'] for r in out['training_enrollments']};out['training_courses']=[dict(r) for r in c.execute('SELECT * FROM training_courses WHERE org=? ORDER BY id DESC',(u['org'],)) if u['role']!='employee' or r['status']=='open' or r['id'] in ids];return out

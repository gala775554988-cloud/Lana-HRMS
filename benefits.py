"""Administrative coverage and benefit registry; no medical diagnoses or payroll effects."""
import datetime as dt
import core, workforce
SCHEMA='''
CREATE TABLE IF NOT EXISTS insurance_policies(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),provider TEXT NOT NULL,reference TEXT NOT NULL,plan TEXT NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,UNIQUE(org,reference),UNIQUE(org,id),CHECK(start<=end));
CREATE TABLE IF NOT EXISTS insurance_dependents(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,name TEXT NOT NULL,relationship TEXT NOT NULL CHECK(relationship IN ('spouse','child','parent','other')),UNIQUE(org,employee,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS insurance_coverage(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,dependent INTEGER,policy INTEGER NOT NULL,member_ref TEXT NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,ended TEXT,UNIQUE(org,policy,member_ref),FOREIGN KEY(org,employee) REFERENCES employees(org,id),FOREIGN KEY(org,employee,dependent) REFERENCES insurance_dependents(org,employee,id),FOREIGN KEY(org,policy) REFERENCES insurance_policies(org,id),CHECK(start<=end),CHECK(ended IS NULL OR (ended>=start AND ended<=end)));
CREATE TABLE IF NOT EXISTS benefit_types(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),name TEXT NOT NULL,description TEXT NOT NULL,UNIQUE(org,name),UNIQUE(org,id));
CREATE TABLE IF NOT EXISTS benefit_assignments(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,benefit INTEGER NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,reference TEXT NOT NULL,ended TEXT,FOREIGN KEY(org,employee) REFERENCES employees(org,id),FOREIGN KEY(org,benefit) REFERENCES benefit_types(org,id),CHECK(start<=end),CHECK(ended IS NULL OR (ended>=start AND ended<=end)));
'''
def staff(u):core.require(u,'admin','hr')
def clean(d,k,n=150):
    v=d.get(k)
    label={'name':'الاسم','provider':'المزود','plan':'الخطة','title':'العنوان'}.get(k,k)
    if not isinstance(v,str) or not v.strip() or len(v.strip())>n:raise core.Error(f"{label}: حقل مطلوب بحد أقصى {n} حرفًا",field=k)
    return v.strip()
def dates(d):
    a=core.date_value(d.get('start'),'start','تاريخ البداية').isoformat();b=core.date_value(d.get('end'),'end','تاريخ النهاية').isoformat()
    if a>b:raise core.Error('تاريخ النهاية: يجب أن يكون بعد تاريخ البداية أو مساويًا له',field='end')
    return a,b
def get(c,u,t,i):
    r=c.execute(f'SELECT * FROM {t} WHERE org=? AND id=?',(u['org'],i)).fetchone()
    if not r:raise core.Error('السجل غير موجود')
    return r
def event(c,u,k,i):core.audit(c,u,'benefits.'+k,{'id':i});return i
def policy(c,u,d):
    staff(u);a,b=dates(d)
    i=c.execute('INSERT INTO insurance_policies(org,provider,reference,plan,start,end) VALUES (?,?,?,?,?,?)',(u['org'],clean(d,'provider'),clean(d,'reference'),clean(d,'plan'),a,b)).lastrowid;return event(c,u,'policy.created',i)
def dependent(c,u,d):
    staff(u);e=workforce.employee(c,u,d['employee'],True);rel=d['relationship']
    if rel not in ('spouse','child','parent','other'):raise core.Error('صلة القرابة: اختر زوج/زوجة أو ابن/ابنة أو والد/والدة أو أخرى',field='relationship')
    i=c.execute('INSERT INTO insurance_dependents(org,employee,name,relationship) VALUES (?,?,?,?)',(u['org'],e['id'],clean(d,'name'),rel)).lastrowid;return event(c,u,'dependent.created',i)
def coverage(c,u,d):
    staff(u);e=workforce.employee(c,u,d['employee'],True);p=get(c,u,'insurance_policies',d['policy']);a,b=dates(d);dep=d.get('dependent')
    if dep is not None and get(c,u,'insurance_dependents',dep)['employee']!=e['id']:raise core.Error('التابع لا يخص الموظف')
    if a<p['start'] or b>p['end']:raise core.Error('التغطية خارج مدة الوثيقة')
    if c.execute('SELECT 1 FROM insurance_coverage WHERE org=? AND employee=? AND dependent IS ? AND start<=? AND COALESCE(ended,end)>=?',(u['org'],e['id'],dep,b,a)).fetchone():raise core.Error('توجد تغطية متداخلة')
    i=c.execute('INSERT INTO insurance_coverage(org,employee,dependent,policy,member_ref,start,end) VALUES (?,?,?,?,?,?,?)',(u['org'],e['id'],dep,p['id'],clean(d,'member_ref'),a,b)).lastrowid;return event(c,u,'coverage.created',i)
def end_record(c,u,d):
    staff(u);kind=d['kind'];t={'coverage':'insurance_coverage','benefit':'benefit_assignments'}.get(kind)
    if not t:raise core.Error('النوع: اختر تغطية تأمينية أو مزية',field='kind')
    r=get(c,u,t,d['id']);end=core.date_value(d.get('end'),'end','تاريخ الإنهاء').isoformat()
    if r['ended'] is not None or not r['start']<=end<=r['end']:raise core.Error('تاريخ الإنهاء: يجب أن يكون ضمن فترة السجل ولم يُنهَ من قبل',field='end')
    c.execute(f'UPDATE {t} SET ended=? WHERE org=? AND id=?',(end,u['org'],r['id']));return event(c,u,kind+'.ended',r['id'])
def benefit(c,u,d):
    staff(u);i=c.execute('INSERT INTO benefit_types(org,name,description) VALUES (?,?,?)',(u['org'],clean(d,'name'),clean(d,'description',1000))).lastrowid;return event(c,u,'type.created',i)
def assign(c,u,d):
    staff(u);e=workforce.employee(c,u,d['employee'],True);t=get(c,u,'benefit_types',d['benefit']);a,b=dates(d)
    if c.execute('SELECT 1 FROM benefit_assignments WHERE org=? AND employee=? AND benefit=? AND start<=? AND COALESCE(ended,end)>=?',(u['org'],e['id'],t['id'],b,a)).fetchone():raise core.Error('توجد ميزة متداخلة')
    i=c.execute('INSERT INTO benefit_assignments(org,employee,benefit,start,end,reference) VALUES (?,?,?,?,?,?)',(u['org'],e['id'],t['id'],a,b,clean(d,'reference'))).lastrowid;return event(c,u,'assignment.created',i)
def snapshot(c,u):
    out={k:[] for k in ('insurance_policies','insurance_dependents','insurance_coverage','benefit_types','benefit_assignments')}
    if u['role']=='finance':return out
    args=(u['org'],);scope=''
    if u['role']=='employee':scope=' AND r.employee=?';args+=(u['employee'],)
    for t in ('insurance_dependents','insurance_coverage','benefit_assignments'):
        out[t]=[dict(r) for r in c.execute(f'SELECT r.*,e.name AS employee_name FROM {t} r JOIN employees e ON e.org=r.org AND e.id=r.employee WHERE r.org=?'+scope+' ORDER BY r.id DESC',args)]
    for t,ids in [('insurance_policies',{r['policy'] for r in out['insurance_coverage']}),('benefit_types',{r['benefit'] for r in out['benefit_assignments']})]:
        out[t]=[dict(r) for r in c.execute(f'SELECT * FROM {t} WHERE org=? ORDER BY id DESC',(u['org'],)) if u['role']!='employee' or r['id'] in ids]
    return out

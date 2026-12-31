"""Recruitment and onboarding; no external messages or signatures are sent."""
import datetime as dt
import core, structure, workforce
SCHEMA='''
CREATE TABLE IF NOT EXISTS vacancies(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,position INTEGER NOT NULL,title TEXT NOT NULL,slots INTEGER NOT NULL CHECK(slots>0),status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','closed')),UNIQUE(org,id),FOREIGN KEY(org,position) REFERENCES positions(org,id));
CREATE TABLE IF NOT EXISTS candidates(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,vacancy INTEGER NOT NULL,name TEXT NOT NULL,email TEXT NOT NULL,stage TEXT NOT NULL DEFAULT 'applied' CHECK(stage IN ('applied','screening','interview','offer','hired','rejected')),employee INTEGER,UNIQUE(org,id),UNIQUE(org,vacancy,email),UNIQUE(org,employee),FOREIGN KEY(org,vacancy) REFERENCES vacancies(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS interviews(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,candidate INTEGER NOT NULL,scheduled TEXT NOT NULL,interviewer INTEGER NOT NULL,result TEXT NOT NULL DEFAULT 'pending' CHECK(result IN ('pending','passed','failed','cancelled')),note TEXT NOT NULL DEFAULT '',UNIQUE(org,id),FOREIGN KEY(org,candidate) REFERENCES candidates(org,id),FOREIGN KEY(interviewer) REFERENCES users(id));
CREATE TABLE IF NOT EXISTS job_offers(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,candidate INTEGER NOT NULL,base INTEGER NOT NULL CHECK(base>0),allowance INTEGER NOT NULL CHECK(allowance>=0),start TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','issued','accepted','declined')),created_by INTEGER NOT NULL REFERENCES users(id),reference TEXT,UNIQUE(org,id),UNIQUE(org,candidate),FOREIGN KEY(org,candidate) REFERENCES candidates(org,id));
CREATE TABLE IF NOT EXISTS onboarding_tasks(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,title TEXT NOT NULL,done INTEGER NOT NULL DEFAULT 0 CHECK(done IN (0,1)),done_by INTEGER REFERENCES users(id),done_at TEXT,UNIQUE(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
'''

def text(d,k,limit=150):
    s=d.get(k)
    label={'title':'المسمى','name':'الاسم','email':'البريد الإلكتروني','reference':'المرجع'}.get(k,k)
    if not isinstance(s,str) or not s.strip() or len(s.strip())>limit:raise core.Error(f"{label}: حقل مطلوب بحد أقصى {limit} حرفًا",field=k)
    return s.strip()

def get(c,u,table,i):return structure.lookup(c,u,table,i)
def record(c,u,event,i):core.audit(c,u,'recruitment.'+event,{'id':i});return i

def vacancy(c,u,d):
    core.require(u,'admin','hr');p=get(c,u,'positions',d['position']);n=d['slots']
    if type(n) is not int or not 1<=n<=1000:raise core.Error('عدد الشواغر: بين 1 و1000',field='slots')
    i=c.execute('INSERT INTO vacancies(org,position,title,slots) VALUES (?,?,?,?)',(u['org'],p['id'],p['title'],n)).lastrowid;return record(c,u,'vacancy.created',i)

def candidate(c,u,d):
    core.require(u,'admin','hr');v=get(c,u,'vacancies',d['vacancy']);email=text(d,'email',254).lower()
    if v['status']!='open' or email.count('@')!=1 or not all(email.split('@')) or any(x.isspace() for x in email):raise core.Error('البريد الإلكتروني والشاغر: أدخل بريدًا صحيحًا لشاغر مفتوح',field='email')
    i=c.execute('INSERT INTO candidates(org,vacancy,name,email) VALUES (?,?,?,?)',(u['org'],v['id'],text(d,'name'),email)).lastrowid;return record(c,u,'candidate.created',i)

def stage(c,u,d):
    core.require(u,'admin','hr');r=get(c,u,'candidates',d['id']);target=d['stage'];allowed={'applied':{'screening','rejected'},'screening':{'interview','rejected'},'interview':{'rejected'}}
    if target not in allowed.get(r['stage'],set()):raise core.Error('مرحلة المرشح: الانتقال المطلوب غير متاح من المرحلة الحالية',field='stage')
    if target=='rejected':text(d,'note',500)
    c.execute('UPDATE candidates SET stage=? WHERE org=? AND id=?',(target,u['org'],r['id']));core.audit(c,u,'recruitment.candidate.stage',{'id':r['id'],'stage':target,'note':d.get('note','')});return r['id']

def interview(c,u,d):
    core.require(u,'admin','hr');r=get(c,u,'candidates',d['candidate']);interviewer=d.get('interviewer')
    try:when=dt.datetime.fromisoformat(str(d.get('scheduled') or ''))
    except ValueError:raise core.Error('موعد المقابلة: أدخل تاريخًا ووقتًا صحيحين',field='scheduled')
    if r['stage']!='interview':raise core.Error('المرشح: انقل المرشح إلى مرحلة المقابلة أولًا',field='candidate')
    if when.tzinfo is not None:raise core.Error('موعد المقابلة: أدخل الوقت المحلي دون منطقة زمنية',field='scheduled')
    if type(interviewer) is not int or not c.execute("SELECT 1 FROM users WHERE org=? AND id=? AND role IN ('admin','hr')",(u['org'],interviewer)).fetchone():raise core.Error('المقابِل: اختر مدير نظام أو موظف موارد بشرية نشطًا',field='interviewer')
    i=c.execute('INSERT INTO interviews(org,candidate,scheduled,interviewer) VALUES (?,?,?,?)',(u['org'],r['id'],when.isoformat(timespec='minutes'),interviewer)).lastrowid;return record(c,u,'interview.created',i)

def interview_result(c,u,d):
    core.require(u,'admin','hr');r=get(c,u,'interviews',d['id']);candidate_row=get(c,u,'candidates',r['candidate']);result=d['result'];note=text(d,'note',500)
    if r['result']!='pending' or candidate_row['stage']!='interview' or result not in ('passed','failed','cancelled') or (u['role']!='admin' and r['interviewer']!=u['id']):raise core.Error('نتيجة المقابلة: اختر ناجح أو غير ناجح أو ملغاة لمقابلة قائمة بمرحلة المقابلة',field='result')
    c.execute('UPDATE interviews SET result=?,note=? WHERE org=? AND id=?',(result,note,u['org'],r['id']));return record(c,u,'interview.result',r['id'])

def offer(c,u,d):
    core.require(u,'admin','hr');r=get(c,u,'candidates',d['candidate']);v=get(c,u,'vacancies',r['vacancy'])
    base=core.riyals_to_halalas(d['base_riyals'],'base','الراتب الأساسي') if 'base_riyals' in d else core.nonnegative(d.get('base'),field='base',label='الراتب الأساسي')
    allowance=core.riyals_to_halalas(d['allowance_riyals'],'allowance','البدلات') if 'allowance_riyals' in d else core.nonnegative(d.get('allowance'),field='allowance',label='البدلات')
    start=core.date_value(d.get('start'),'start','تاريخ المباشرة').isoformat()
    if v['status']!='open' or r['stage']!='interview' or not base or not c.execute("SELECT 1 FROM interviews WHERE org=? AND candidate=? AND result='passed'",(u['org'],r['id'])).fetchone() or c.execute("SELECT 1 FROM interviews WHERE org=? AND candidate=? AND result='pending'",(u['org'],r['id'])).fetchone():raise core.Error('المرشح والعرض: يلزم شاغر مفتوح واجتياز المقابلات وإغلاق المعلقة وراتب أساسي أكبر من صفر',field='candidate')
    i=c.execute('INSERT INTO job_offers(org,candidate,base,allowance,start,created_by) VALUES (?,?,?,?,?,?)',(u['org'],r['id'],base,allowance,start,u['id'])).lastrowid;c.execute("UPDATE candidates SET stage='offer' WHERE org=? AND id=?",(u['org'],r['id']));return record(c,u,'offer.created',i)

def offer_status(c,u,d):
    core.require(u,'admin','hr');r=get(c,u,'job_offers',d['id']);target=d['status'];reference=text(d,'reference',200)
    if target not in {'draft':{'issued'},'issued':{'accepted','declined'}}.get(r['status'],set()):raise core.Error('حالة العرض: الانتقال المطلوب غير متاح من الحالة الحالية',field='status')
    if target=='issued' and (u['role']!='admin' or u['id']==r['created_by']):raise core.Error('يتطلب إصدار العرض مدير نظام آخر')
    c.execute('UPDATE job_offers SET status=?,reference=? WHERE org=? AND id=?',(target,reference,u['org'],r['id']));
    if target=='declined':c.execute("UPDATE candidates SET stage='rejected' WHERE org=? AND id=?",(u['org'],r['candidate']))
    core.audit(c,u,'recruitment.offer.status',{'id':r['id'],'status':target,'reference':reference});return r['id']

def hire(c,u,d):
    core.require(u,'admin');o=get(c,u,'job_offers',d['id']);r=get(c,u,'candidates',o['candidate']);v=get(c,u,'vacancies',r['vacancy']);p=get(c,u,'positions',v['position']);dep=get(c,u,'departments',p['department']);number=str(d.get('number') or '').strip();manager=d.get('manager')
    if o['status']!='accepted' or r['stage']!='offer' or r['employee'] is not None or v['status']!='open':raise core.Error('لا يمكن تحويل المرشح إلى موظف')
    if manager is not None:workforce.employee(c,u,manager,True)
    c.execute('SAVEPOINT hire')
    try:
        # Future hires must not enter current payroll. Current core only supports active employees.
        if dt.date.fromisoformat(o['start'])>dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).date():raise core.Error('لا يمكن تفعيل الموظف قبل تاريخ المباشرة')
        e=core.add_employee(c,u,{'number':number,'name':r['name'],'department':dep['name'],'base':o['base'],'allowance':o['allowance']});structure.assign(c,u,{'employee':e,'position':p['id'],'manager':manager});c.execute("UPDATE candidates SET stage='hired',employee=? WHERE org=? AND id=?",(e,u['org'],r['id']));
        for title in ('استكمال الوثائق الشخصية','تسجيل عقد العمل','تجهيز الحساب والصلاحيات','تسليم العهد والتعريف بالعمل'):
            c.execute('INSERT INTO onboarding_tasks(org,employee,title) VALUES (?,?,?)',(u['org'],e,title))
        if c.execute("SELECT COUNT(*) FROM candidates WHERE org=? AND vacancy=? AND stage='hired'",(u['org'],v['id'])).fetchone()[0]>=v['slots']:c.execute("UPDATE vacancies SET status='closed' WHERE org=? AND id=?",(u['org'],v['id']))
        record(c,u,'hired',e)
    except Exception:
        c.execute('ROLLBACK TO hire');c.execute('RELEASE hire');raise
    c.execute('RELEASE hire');return e

def complete(c,u,d):
    core.require(u,'admin','hr');r=get(c,u,'onboarding_tasks',d['id'])
    if r['done']:raise core.Error('المهمة مكتملة')
    c.execute('UPDATE onboarding_tasks SET done=1,done_by=?,done_at=CURRENT_TIMESTAMP WHERE org=? AND id=?',(u['id'],u['org'],r['id']));return record(c,u,'onboarding.completed',r['id'])

def snapshot(c,u):
    keys=('vacancies','candidates','interviews','job_offers','onboarding_tasks','recruiters');out={k:[] for k in keys}
    if u['role'] not in ('admin','hr'):return out
    org=u['org']
    for table in keys[:-1]:out[table]=[dict(r) for r in c.execute(f'SELECT * FROM {table} WHERE org=? ORDER BY id DESC',(org,))]
    out['recruiters']=[dict(r) for r in c.execute("SELECT id,username FROM users WHERE org=? AND role IN ('admin','hr') ORDER BY id",(org,))];return out

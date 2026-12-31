"""Tenant leave policy; reviewed annual credits preserve existing accrued days."""
import datetime as dt
import core, workforce
SCHEMA='''
CREATE TABLE IF NOT EXISTS leave_policies(org INTEGER PRIMARY KEY REFERENCES organizations(id),annual_days INTEGER NOT NULL CHECK(annual_days BETWEEN 0 AND 365),carry_review_limit INTEGER NOT NULL CHECK(carry_review_limit BETWEEN 0 AND 3650),exclude_holidays INTEGER NOT NULL CHECK(exclude_holidays IN (0,1)),revision INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS leave_holidays(org INTEGER NOT NULL REFERENCES organizations(id),day TEXT NOT NULL,name TEXT NOT NULL,active INTEGER NOT NULL CHECK(active IN (0,1)),PRIMARY KEY(org,day));
CREATE TABLE IF NOT EXISTS leave_credits(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,year INTEGER NOT NULL,prior_balance INTEGER NOT NULL,credit INTEGER NOT NULL,policy_revision INTEGER NOT NULL,reason TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),created_by INTEGER NOT NULL REFERENCES users(id),reviewed_by INTEGER REFERENCES users(id),reviewed_at TEXT,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE UNIQUE INDEX IF NOT EXISTS leave_credit_once ON leave_credits(org,employee,year) WHERE status IN ('pending','approved');
'''
def current_year():return dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).year

def policy(c,u):
    r=c.execute('SELECT annual_days,carry_review_limit,exclude_holidays,revision FROM leave_policies WHERE org=?',(u['org'],)).fetchone()
    return dict(r) if r else dict(annual_days=0,carry_review_limit=3650,exclude_holidays=0,revision=0)

def save(c,u,d):
    core.require(u,'admin');p=policy(c,u)
    if type(d.get('revision')) is not int or d['revision']!=p['revision']:raise core.Error('تغيرت السياسة، أعد تحميل الصفحة')
    a=d.get('annual_days');limit=d.get('carry_review_limit');ex=d.get('exclude_holidays')
    if type(a) is not int or not 0<=a<=365 or type(limit) is not int or not 0<=limit<=3650 or type(ex) is not bool:raise core.Error('سياسة الإجازات: الاستحقاق السنوي 0–365 والحد الأقصى للترحيل 0–3650 يومًا',field='annual_days')
    c.execute('INSERT INTO leave_policies VALUES (?,?,?,?,1) ON CONFLICT(org) DO UPDATE SET annual_days=excluded.annual_days,carry_review_limit=excluded.carry_review_limit,exclude_holidays=excluded.exclude_holidays,revision=leave_policies.revision+1',(u['org'],a,limit,int(ex)))
    core.audit(c,u,'leave.policy.saved',{'revision':p['revision']+1});return u['org']

def holiday(c,u,d):
    core.require(u,'admin');day=core.date_value(d.get('day'),'day','التاريخ').isoformat();name=d.get('name');active=d.get('active',True)
    if not isinstance(name,str) or not 1<=len(name.strip())<=120 or type(active) is not bool:raise core.Error('اسم العطلة: حقل مطلوب بحد أقصى 120 حرفًا مع حالة تفعيل واضحة',field='name')
    c.execute('INSERT INTO leave_holidays VALUES (?,?,?,?) ON CONFLICT(org,day) DO UPDATE SET name=excluded.name,active=excluded.active',(u['org'],day,name.strip(),int(active)))
    core.audit(c,u,'leave.holiday.saved',{'day':day,'active':active});return day

def charge(c,u,start,end):
    days=(end-start).days+1
    if not 1<=days<=365:raise core.Error('مدة الإجازة: بين 1 و365 يومًا',field='days')
    if policy(c,u)['exclude_holidays']:
        days-=c.execute('SELECT COUNT(*) FROM leave_holidays WHERE org=? AND active=1 AND day BETWEEN ? AND ?',(u['org'],start.isoformat(),end.isoformat())).fetchone()[0]
    if days<1:raise core.Error('الفترة لا تتضمن أيام إجازة محتسبة')
    return days

def balance(c,u,eid):
    r=c.execute('SELECT days FROM balances WHERE org=? AND employee=?',(u['org'],eid)).fetchone()
    if not r:raise core.Error('رصيد الموظف غير متاح')
    return r[0]

def propose(c,u,d):
    core.require(u,'admin','hr');eid=d.get('employee');year=d.get('year');reason=d.get('reason')
    if type(eid) is not int or type(year) is not int or year!=current_year() or not isinstance(reason,str) or not 1<=len(reason.strip())<=500:raise core.Error('حدد الموظف والسنة الحالية وسبب الاستحقاق')
    workforce.employee(c,u,eid,True)
    if u['employee']==eid:raise core.Error('لا يمكن اقتراح استحقاق شخصي')
    p=policy(c,u);prior=balance(c,u,eid)
    if p['annual_days']<=0 or type(d.get('expected_balance')) is not int or d['expected_balance']!=prior or type(d.get('revision')) is not int or d['revision']!=p['revision']:raise core.Error('راجع الرصيد والسياسة قبل إنشاء الطلب')
    if c.execute("SELECT 1 FROM leave_credits WHERE org=? AND employee=? AND year=? AND status IN ('pending','approved')",(u['org'],eid,year)).fetchone():raise core.Error('السنة: يوجد استحقاق إجازة معلق أو معتمد لهذا الموظف في هذه السنة — اختر سنة أخرى',field='year')
    i=c.execute('INSERT INTO leave_credits(org,employee,year,prior_balance,credit,policy_revision,reason,created_by) VALUES (?,?,?,?,?,?,?,?)',(u['org'],eid,year,prior,p['annual_days'],p['revision'],reason.strip(),u['id'])).lastrowid
    core.audit(c,u,'leave.credit.proposed',{'id':i});return i

def decide(c,u,d):
    core.require(u,'admin','hr');status=d.get('status')
    if status not in ('approved','rejected') or type(d.get('id')) is not int:raise core.Error('القرار: اختر اعتماد أو رفض لطلب موجود',field='status')
    r=c.execute("SELECT * FROM leave_credits WHERE org=? AND id=? AND status='pending'",(u['org'],d['id'])).fetchone()
    if not r or r['created_by']==u['id'] or r['employee']==u['employee']:raise core.Error('تتطلب المراجعة مستخدمًا مستقلاً')
    if status=='approved':
        workforce.employee(c,u,r['employee'],True);p=policy(c,u)
        if r['year']!=current_year() or p['revision']!=r['policy_revision'] or balance(c,u,r['employee'])!=r['prior_balance']:raise core.Error('تغير الرصيد أو السياسة أو السنة؛ ارفض الطلب وأنشئ طلبًا جديدًا')
        c.execute('UPDATE balances SET days=days+? WHERE org=? AND employee=?',(r['credit'],u['org'],r['employee']))
    c.execute('UPDATE leave_credits SET status=?,reviewed_by=?,reviewed_at=CURRENT_TIMESTAMP WHERE org=? AND id=?',(status,u['id'],u['org'],r['id']))
    core.audit(c,u,'leave.credit.'+status,{'id':r['id'],'employee':r['employee'],'credit':r['credit'] if status=='approved' else 0,'preserved_balance':r['prior_balance']});return r['id']

def snapshot(c,u):
    if u['role'] not in ('admin','hr','employee'):return {}
    p=policy(c,u);own=u['role']=='employee';org=u['org'];args=(org,u['employee']) if own else (org,)
    holidays=[dict(r) for r in c.execute('SELECT day,name,active FROM leave_holidays WHERE org=?'+(' AND active=1' if own else '')+' ORDER BY day',(org,))]
    credits=[dict(r) for r in c.execute('SELECT t.*,e.name FROM leave_credits t JOIN employees e ON e.org=t.org AND e.id=t.employee WHERE t.org=?'+(' AND t.employee=?' if own else '')+(' AND t.status=\'approved\'' if own else '')+' ORDER BY t.id DESC',args)]
    for r in credits:r['can_review']=not own and r['status']=='pending' and r['created_by']!=u['id'] and r['employee']!=u['employee']
    result={'leave_policy':p,'leave_holidays':holidays,'leave_credits':credits,'leave_year':current_year()}
    if not own:result['leave_balances']=[dict(r) for r in c.execute('SELECT b.employee,b.days,e.name FROM balances b JOIN employees e ON e.org=b.org AND e.id=b.employee WHERE b.org=? AND e.active=1 ORDER BY e.name',(org,))]
    return result

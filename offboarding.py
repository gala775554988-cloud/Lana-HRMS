"""Offboarding case and non-posting settlement review, scoped to organization."""
import datetime as dt, calendar
from fractions import Fraction
import core, workforce, documents
SCHEMA='''
CREATE TABLE IF NOT EXISTS exits(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('resignation','contract_end','other')),last_day TEXT NOT NULL,reason TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','accepted','rejected','closed')),created_by INTEGER NOT NULL REFERENCES users(id),decided_by INTEGER REFERENCES users(id),decision_note TEXT,UNIQUE(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE UNIQUE INDEX IF NOT EXISTS exits_one_open ON exits(org,employee) WHERE status IN ('pending','accepted');
CREATE TABLE IF NOT EXISTS exit_clearance(org INTEGER NOT NULL,exit_id INTEGER NOT NULL,area TEXT NOT NULL CHECK(area IN ('assets','operations','hr','finance')),checked_by INTEGER NOT NULL REFERENCES users(id),note TEXT NOT NULL,checked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,exit_id,area),FOREIGN KEY(org,exit_id) REFERENCES exits(org,id));
CREATE TABLE IF NOT EXISTS exit_settlements(org INTEGER NOT NULL,exit_id INTEGER NOT NULL,service_start TEXT NOT NULL,wage INTEGER NOT NULL,mode TEXT NOT NULL,estimate INTEGER NOT NULL,eos INTEGER NOT NULL,unpaid INTEGER NOT NULL,leave_pay INTEGER NOT NULL,other_pay INTEGER NOT NULL,deductions INTEGER NOT NULL,net INTEGER NOT NULL,note TEXT NOT NULL,prepared_by INTEGER NOT NULL REFERENCES users(id),reviewed_by INTEGER REFERENCES users(id),PRIMARY KEY(org,exit_id),FOREIGN KEY(org,exit_id) REFERENCES exits(org,id));
'''
AREAS={'assets','operations','hr','finance'}
def get(c,u,i,status=None):
    r=c.execute('SELECT * FROM exits WHERE org=? AND id=?',(u['org'],i)).fetchone()
    if not r or (status and r['status']!=status) or (u['role']=='employee' and r['employee']!=u['employee']):raise core.Error('الحالة غير متاحة')
    return r

def create(c,u,d):
    core.require(u,'admin','hr','employee');e=workforce.employee(c,u,u['employee'] if u['role']=='employee' else d['employee'],True);k=d['kind'];last=core.date_value(d.get('last_day'),'last_day','آخر يوم عمل');reason=documents.text(d['reason'],500)
    if k not in ('resignation','contract_end','other') or (u['role']=='employee' and k!='resignation'):raise core.Error('نوع الطلب غير متاح')
    if c.execute("SELECT 1 FROM exits WHERE org=? AND employee=? AND status IN ('pending','accepted')",(u['org'],e['id'])).fetchone():raise core.Error('الموظف: يوجد طلب إنهاء خدمة مفتوح لهذا الموظف — أكمل الطلب القائم أو أغلقه أولًا',field='employee')
    i=c.execute('INSERT INTO exits(org,employee,kind,last_day,reason,created_by) VALUES (?,?,?,?,?,?)',(u['org'],e['id'],k,str(last),reason,u['id'])).lastrowid;core.audit(c,u,'exit.requested',{'id':i});return i

def decide(c,u,d):
    core.require(u,'admin','hr');r=get(c,u,d['id'],'pending');s=d['status'];note=documents.text(d['note'],500)
    if s not in ('accepted','rejected') or r['created_by']==u['id'] or r['employee']==u['employee']:raise core.Error('يلزم قرار مستقل')
    c.execute('UPDATE exits SET status=?,decided_by=?,decision_note=? WHERE org=? AND id=?',(s,u['id'],note,u['org'],r['id']));core.audit(c,u,'exit.'+s,{'id':r['id']});return r['id']

def independent(u,r):
    if r['employee']==u['employee']:raise core.Error('لا يمكن مراجعة حالتك الشخصية')

def assets_open(c,r):
    return c.execute('SELECT 1 FROM asset_loans WHERE org=? AND employee=? AND returned_at IS NULL',(r['org'],r['employee'])).fetchone()

def clearance(c,u,d):
    r=get(c,u,d['id'],'accepted');independent(u,r);area=d['area'];note=documents.text(d['note'],500)
    if area not in AREAS:raise core.Error('بند إخلاء الطرف: اختر بندًا صحيحًا من القائمة',field='area')
    core.require(u,'admin','finance') if area=='finance' else core.require(u,'admin','hr')
    if area=='assets' and assets_open(c,r):raise core.Error('توجد عهد غير مستلمة')
    c.execute('INSERT INTO exit_clearance(org,exit_id,area,checked_by,note) VALUES (?,?,?,?,?) ON CONFLICT(org,exit_id,area) DO UPDATE SET checked_by=excluded.checked_by,note=excluded.note,checked_at=CURRENT_TIMESTAMP',(u['org'],r['id'],area,u['id'],note));core.audit(c,u,'exit.clearance',{'id':r['id'],'area':area});return r['id']

def anniversary(start,n):
    y=start.year+n;return start.replace(year=y,day=min(start.day,calendar.monthrange(y,start.month)[1]))

def estimate(start,end,wage,mode):
    core.nonnegative(wage)
    if start>=end or end.year>=9999 or mode not in ('standard','resignation','manual'):raise core.Error('مدة الخدمة وطريقة الحساب: بداية الخدمة قبل آخر يوم، والطريقة نظامية أو استقالة أو يدوية',field='service_start')
    if mode=='manual':return 0
    n=end.year-start.year
    if anniversary(start,n)>end:n-=1
    a,b=anniversary(start,n),anniversary(start,n+1);years=Fraction(n)+Fraction((end-a).days,(b-a).days)
    gross=wage*(min(years,5)/2+max(years-5,0));factor=Fraction(1)
    if mode=='resignation':factor=0 if years<2 else Fraction(1,3) if years<=5 else Fraction(2,3) if years<10 else 1
    value=gross*factor;return int(value+Fraction(1,2))

def prepare(c,u,d):
    core.require(u,'admin','finance');r=get(c,u,d['id'],'accepted');independent(u,r)
    existing=c.execute('SELECT reviewed_by FROM exit_settlements WHERE org=? AND exit_id=?',(u['org'],r['id'])).fetchone()
    if existing and existing['reviewed_by']:raise core.Error('المسودة مراجعة بالفعل')
    start=core.date_value(d.get('service_start'),'service_start','تاريخ بداية الخدمة المستمرة');end=dt.date.fromisoformat(r['last_day']);mode=d.get('mode')
    wage=core.riyals_to_halalas(d['wage_riyals'],'wage','الأجر الأخير المؤهل') if 'wage_riyals' in d else core.nonnegative(d.get('wage'),field='wage',label='الأجر الأخير المؤهل')
    note=documents.text(d.get('note'),1000)
    if mode!='manual' and (r['kind']=='other' or (r['kind']=='resignation')!=(mode=='resignation')):raise core.Error('طريقة التقدير: اختر المراجعة اليدوية للحالات الاستثنائية',field='mode')
    est=estimate(start,end,wage,mode)
    labels={'eos':'المكافأة المدققة','unpaid':'الأجر المتبقي','leave_pay':'بدل الإجازة المدقق','other_pay':'مستحقات أخرى','deductions':'الخصومات المدققة'}
    eos,unpaid,leave_pay,other,deduct=[core.riyals_to_halalas(d[k+'_riyals'],k,labels[k]) if k+'_riyals' in d else core.nonnegative(d.get(k),field=k,label=labels[k]) for k in ('eos','unpaid','leave_pay','other_pay','deductions')]
    net=eos+unpaid+leave_pay+other-deduct
    if net<0:raise core.Error('الخصومات المدققة: صافي المخالصة سالب — راجع المبالغ أو اطلب مراجعة منفصلة',field='deductions')
    c.execute('INSERT INTO exit_settlements VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL) ON CONFLICT(org,exit_id) DO UPDATE SET service_start=excluded.service_start,wage=excluded.wage,mode=excluded.mode,estimate=excluded.estimate,eos=excluded.eos,unpaid=excluded.unpaid,leave_pay=excluded.leave_pay,other_pay=excluded.other_pay,deductions=excluded.deductions,net=excluded.net,note=excluded.note,prepared_by=excluded.prepared_by',(u['org'],r['id'],str(start),wage,mode,est,eos,unpaid,leave_pay,other,deduct,net,note,u['id']));core.audit(c,u,'exit.settlement_draft',{'id':r['id'],'rule':'SA-EOS-84-85-estimate-v1','source_reviewed':'2026-11-26','mode':mode,'estimate':est});return r['id']

def review(c,u,d):
    core.require(u,'admin','finance');r=get(c,u,d['id'],'accepted');independent(u,r);s=c.execute('SELECT * FROM exit_settlements WHERE org=? AND exit_id=?',(u['org'],r['id'])).fetchone()
    if not s or s['reviewed_by'] or s['prepared_by']==u['id']:raise core.Error('تتطلب المسودة مراجعة مستقلة')
    c.execute('UPDATE exit_settlements SET reviewed_by=? WHERE org=? AND exit_id=?',(u['id'],u['org'],r['id']));core.audit(c,u,'exit.settlement_reviewed',{'id':r['id']});return r['id']

def close(c,u,d):
    core.require(u,'admin','hr');r=get(c,u,d['id'],'accepted');independent(u,r)
    if dt.date.fromisoformat(r['last_day'])>documents.today():raise core.Error('لم يحل تاريخ انتهاء الخدمة')
    if assets_open(c,r) or {x[0] for x in c.execute('SELECT area FROM exit_clearance WHERE org=? AND exit_id=?',(u['org'],r['id']))}!=AREAS:raise core.Error('إخلاء الطرف غير مكتمل')
    if not c.execute('SELECT 1 FROM exit_settlements WHERE org=? AND exit_id=? AND reviewed_by IS NOT NULL',(u['org'],r['id'])).fetchone():raise core.Error('تجب مراجعة مسودة المخالصة')
    # Administrative case closure only; no payment, archive, or payroll mutation.
    c.execute("UPDATE exits SET status='closed' WHERE org=? AND id=?",(u['org'],r['id']));core.audit(c,u,'exit.closed_administrative',{'id':r['id']});return r['id']

def snapshot(c,u):
    own=u['role']=='employee';args=(u['org'],u['employee']) if own else (u['org'],);where=' AND x.employee=?' if own else ''
    cases=[dict(r) for r in c.execute('SELECT x.*,e.name FROM exits x JOIN employees e ON e.org=x.org AND e.id=x.employee WHERE x.org=?'+where+' ORDER BY x.id DESC',args)]
    checks=[dict(r) for r in c.execute('SELECT t.* FROM exit_clearance t JOIN exits x ON x.org=t.org AND x.id=t.exit_id WHERE x.org=?'+where,args)]
    settlements=[dict(r) for r in c.execute('SELECT t.* FROM exit_settlements t JOIN exits x ON x.org=t.org AND x.id=t.exit_id WHERE x.org=?'+where,args)] if u['role'] in ('admin','finance') else []
    return {'exit_cases':cases,'exit_checks':checks,'exit_settlements':settlements,'exit_actor':u['id'],'exit_employee':u['employee']}

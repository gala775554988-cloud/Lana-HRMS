"""Configurable non-annual leave quotas; no payroll effect. Policy snapshots are immutable."""
import datetime as dt, re
import core
SCHEMA='''
CREATE TABLE IF NOT EXISTS leave_types(org INTEGER NOT NULL REFERENCES organizations(id),code TEXT NOT NULL,name TEXT NOT NULL,year_limit INTEGER NOT NULL CHECK(year_limit BETWEEN 1 AND 366),minimum_service_days INTEGER NOT NULL CHECK(minimum_service_days BETWEEN 0 AND 36500),active INTEGER NOT NULL CHECK(active IN (0,1)),revision INTEGER NOT NULL,PRIMARY KEY(org,code));
CREATE TABLE IF NOT EXISTS leave_type_requests(request_id INTEGER PRIMARY KEY REFERENCES requests(id),org INTEGER NOT NULL,code TEXT NOT NULL,name TEXT NOT NULL,year INTEGER NOT NULL,year_limit INTEGER NOT NULL,minimum_service_days INTEGER NOT NULL,revision INTEGER NOT NULL,FOREIGN KEY(org,code) REFERENCES leave_types(org,code));
CREATE INDEX IF NOT EXISTS leave_type_usage ON leave_type_requests(org,code,year);
'''

def save(c,u,d):
    core.require(u,'admin'); code=d.get('code');name=d.get('name');limit=d.get('year_limit');minimum=d.get('minimum_service_days');active=d.get('active');revision=d.get('revision')
    if not isinstance(code,str) or not re.fullmatch('[a-z][a-z0-9_]{0,29}',code) or code=='annual':raise core.Error('رمز نوع الإجازة: إنجليزي يبدأ بحرف حتى 30 حرفًا وليس annual',field='code')
    if not isinstance(name,str) or not 1<=len(name.strip())<=100:raise core.Error('اسم نوع الإجازة: حقل مطلوب بحد أقصى 100 حرف',field='name')
    if type(limit) is not int or not 1<=limit<=366:raise core.Error('الحد السنوي: بين 1 و366 يومًا',field='year_limit')
    if type(minimum) is not int or not 0<=minimum<=36500:raise core.Error('أقل مدة خدمة: بين 0 و36500 يوم',field='minimum_service_days')
    if type(active) is not bool:raise core.Error('حالة نوع الإجازة: اختر مفعّل أو متوقف',field='active')
    if type(revision) is not int:raise core.Error('إصدار السياسة: حدّث الصفحة وحاول مجددًا',field='revision')
    old=c.execute('SELECT revision FROM leave_types WHERE org=? AND code=?',(u['org'],code)).fetchone()
    if revision!=(old[0] if old else 0):raise core.Error('تغيرت السياسة، أعد تحميل الصفحة')
    c.execute('INSERT INTO leave_types VALUES (?,?,?,?,?,?,1) ON CONFLICT(org,code) DO UPDATE SET name=excluded.name,year_limit=excluded.year_limit,minimum_service_days=excluded.minimum_service_days,active=excluded.active,revision=leave_types.revision+1',(u['org'],code,name.strip(),limit,minimum,int(active)))
    core.audit(c,u,'leave.type.saved',{'code':code,'revision':revision+1});return code

def service_days(c,u,eid,start):
    # Only contiguous recorded contracts covering the requested start count; gaps reset tenure.
    rows=c.execute('SELECT start,end FROM contracts WHERE org=? AND employee=? AND start<=? ORDER BY start DESC',(u['org'],eid,start.isoformat())).fetchall()
    if not rows:return 0
    first=rows[0]
    if first['end'] and first['end']<start.isoformat():return 0
    beginning=dt.date.fromisoformat(first['start'])
    for r in rows[1:]:
        if not r['end'] or (beginning-dt.date.fromisoformat(r['end'])).days!=1:break
        beginning=dt.date.fromisoformat(r['start'])
    return (start-beginning).days

def usage(c,org,eid,code,year):
    return c.execute("SELECT COALESCE(SUM(r.days),0) FROM leave_type_requests t JOIN requests r ON r.id=t.request_id AND r.org=t.org WHERE t.org=? AND r.employee=? AND t.code=? AND t.year=? AND r.status IN ('pending','approved')",(org,eid,code,year)).fetchone()[0]

def prepare(c,u,eid,code,start,end,days):
    if code=='annual':return None
    if not isinstance(code,str):raise core.Error('نوع الإجازة: اختر نوعًا صحيحًا من القائمة',field='type_code')
    p=c.execute('SELECT * FROM leave_types WHERE org=? AND code=? AND active=1',(u['org'],code)).fetchone()
    if not p:raise core.Error('نوع الإجازة: اختر نوعًا مفعّلًا متاحًا',field='type_code')
    if start.year!=end.year:raise core.Error('قسّم الإجازة غير السنوية عند نهاية السنة')
    if service_days(c,u,eid,start)<p['minimum_service_days']:raise core.Error('نوع الإجازة: مدة خدمتك الموثقة أقل من الحد المطلوب لهذا النوع',field='type_code')
    if usage(c,u['org'],eid,code,start.year)+days>p['year_limit']:raise core.Error('نوع الإجازة: تجاوزت حد هذا النوع لهذه السنة — قلّل الأيام أو اختر نوعًا آخر',field='type_code')
    return p

def record(c,u,rid,p,year):
    if p is not None:c.execute('INSERT INTO leave_type_requests VALUES (?,?,?,?,?,?,?,?)',(rid,u['org'],p['code'],p['name'],year,p['year_limit'],p['minimum_service_days'],p['revision']))

def snapshot(c,u):
    if u['role'] not in ('admin','hr','employee'):return {}
    own=u['role']=='employee';org=u['org'];types=[dict(r) for r in c.execute('SELECT * FROM leave_types WHERE org=?'+(' AND active=1' if own else '')+' ORDER BY name',(org,))]
    return {'leave_types':types}

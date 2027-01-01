"""Internal reminders. Run via a dedicated worker or an external scheduler."""
import datetime as dt, json, os
from contextlib import contextmanager
from pathlib import Path
from zoneinfo import ZoneInfo
import core, custom_routes, flexible, approvals

KINDS=('document_expiry','contract_expiry','task_overdue','flex_pending','approval_pending','insurance_expiry','benefit_expiry','inbox_pending','inbox_escalation')
SCHEMA='''
CREATE TABLE IF NOT EXISTS automation_rules(org INTEGER NOT NULL REFERENCES organizations(id),kind TEXT NOT NULL,enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),days INTEGER NOT NULL CHECK(days BETWEEN 0 AND 365),hour INTEGER NOT NULL CHECK(hour BETWEEN 0 AND 23),repeat TEXT NOT NULL CHECK(repeat IN ('once','daily')),PRIMARY KEY(org,kind));
CREATE TABLE IF NOT EXISTS automation_notices(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),recipient INTEGER NOT NULL REFERENCES users(id),kind TEXT NOT NULL,target INTEGER NOT NULL,event_key TEXT NOT NULL,message TEXT NOT NULL,read_at TEXT,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(org,recipient,kind,target,event_key));
CREATE TABLE IF NOT EXISTS automation_runs(org INTEGER PRIMARY KEY REFERENCES organizations(id),at TEXT NOT NULL,created INTEGER NOT NULL);
'''

@contextmanager
def worker_lock(path):
    """OS-released singleton lock on the same local volume as SQLite."""
    if str(path).startswith(('postgresql://','postgres://')):
        import psycopg
        with psycopg.connect(str(path),autocommit=True) as lock:
            if not lock.execute('SELECT pg_try_advisory_lock(%s)',(578104935421,)).fetchone()[0]:raise core.Error('عامل الأتمتة قيد التشغيل بالفعل')
            try:yield
            finally:lock.execute('SELECT pg_advisory_unlock(%s)',(578104935421,))
        return
    import fcntl
    fd=os.open(str(Path(path).resolve())+'.automation.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise core.Error('عامل الأتمتة قيد التشغيل بالفعل على هذه القاعدة')
        yield
    finally:os.close(fd)

def rules(c,org):
    saved={r['kind']:dict(r) for r in c.execute('SELECT * FROM automation_rules WHERE org=?',(org,))}
    return [saved.get(k,dict(kind=k,enabled=0,days=30 if k.endswith('expiry') else 0,hour=9,repeat='once')) for k in KINDS]

def configure(c,u,d):
    core.require(u,'admin');k=d.get('kind');days=d.get('days');hour=d.get('hour');enabled=d.get('enabled');repeat=d.get('repeat')
    if k not in KINDS:raise core.Error('نوع التذكير: اختر نوعًا صحيحًا من القائمة',field='kind')
    if type(days) is not int or not 0<=days<=365:raise core.Error('عدد الأيام قبل الحدث: بين 0 و365 يومًا',field='days')
    if k=='approval_pending' and days!=0:raise core.Error('عدد الأيام: تذكير الموافقات المعلقة فوري — اجعله 0',field='days')
    if type(hour) is not int or not 0<=hour<=23:raise core.Error('ساعة الإرسال: بين 0 و23',field='hour')
    if type(enabled) is not bool:raise core.Error('التفعيل: اختر مفعّل أو متوقف',field='enabled')
    if repeat not in ('once','daily'):raise core.Error('التكرار: اختر مرة واحدة أو يوميًا',field='repeat')
    c.execute('INSERT INTO automation_rules VALUES (?,?,?,?,?,?) ON CONFLICT(org,kind) DO UPDATE SET enabled=excluded.enabled,days=excluded.days,hour=excluded.hour,repeat=excluded.repeat',(u['org'],k,int(enabled),days,hour,repeat));core.audit(c,u,'automation.configured',{'kind':k});return k

def mark_read(c,u,d):
    if c.execute('UPDATE automation_notices SET read_at=COALESCE(read_at,CURRENT_TIMESTAMP) WHERE org=? AND recipient=? AND id=?',(u['org'],u['id'],d.get('id'))).rowcount!=1:raise core.Error('الإشعار غير متاح')
    return d['id']

def local_now():return dt.datetime.now(ZoneInfo('Asia/Riyadh'))

def run_org(c,org,now=None):
    now=now or local_now();today=now.date();users=[{**u,'org':org} for u in custom_routes.active_users(c,org)];created=0
    def send(rule,target,key,message,recipients):
        nonlocal created
        if rule['repeat']=='daily':key+=':'+today.isoformat()
        for uid in set(recipients):
            created+=c.execute('INSERT INTO automation_notices(org,recipient,kind,target,event_key,message) VALUES (?,?,?,?,?,?) ON CONFLICT(org,recipient,kind,target,event_key) DO NOTHING',(org,uid,rule['kind'],target,key,message)).rowcount
    for rule in rules(c,org):
        if not rule['enabled'] or now.hour<rule['hour']:continue
        k=rule['kind'];days=rule['days'];limit=str(today+dt.timedelta(days=days));cutoff=str(today-dt.timedelta(days=days))
        if k in ('document_expiry','contract_expiry'):
            table,field,extra=('documents','expires'," AND t.status='approved'") if k=='document_expiry' else ('contracts','end','')
            for r in c.execute(f'SELECT t.id,t.employee,t.{field} AS due FROM {table} t JOIN employees e ON e.org=t.org AND e.id=t.employee WHERE t.org=? AND e.active=1 AND t.{field} BETWEEN ? AND ?'+extra,(org,str(today),limit)):
                send(rule,r['id'],r['due'],('وثيقة' if k=='document_expiry' else 'عقد')+' يقترب من الانتهاء: '+r['due'],[u['id'] for u in users if u['employee']==r['employee'] or u['role'] in ('admin','hr')])
        elif k in ('insurance_expiry','benefit_expiry'):
            table='insurance_coverage' if k=='insurance_expiry' else 'benefit_assignments'
            for r in c.execute(f'SELECT r.id,r.employee,COALESCE(r.ended,r.end) AS end FROM {table} r JOIN employees e ON e.org=r.org AND e.id=r.employee WHERE r.org=? AND e.active=1 AND r.start<=? AND COALESCE(r.ended,r.end) BETWEEN ? AND ?',(org,str(today),str(today),limit)):
                send(rule,r['id'],r['end'],('تغطية تأمينية' if k=='insurance_expiry' else 'ميزة وظيفية')+' تقترب من الانتهاء: '+r['end'],[u['id'] for u in users if u['employee']==r['employee'] or u['role'] in ('admin','hr')])
        elif k=='task_overdue':
            for r in c.execute("SELECT t.* FROM work_tasks t JOIN employees e ON e.org=t.org AND e.id=t.assignee WHERE t.org=? AND e.active=1 AND t.due<? AND t.due<=? AND t.status IN ('open','progress','submitted')",(org,str(today),cutoff)):
                send(rule,r['id'],r['due'],'مهمة متأخرة رقم '+str(r['id']),[u['id'] for u in users if u['employee']==r['assignee'] or u['id']==r['issuer']])
        elif k=='flex_pending':
            for r in c.execute("SELECT r.*,COALESCE((SELECT MAX(d.at) FROM flex_decisions d WHERE d.org=r.org AND d.request_id=r.id),r.created_at) AS stage_at FROM flex_requests r JOIN employees e ON e.org=r.org AND e.id=r.employee WHERE r.org=? AND e.active=1 AND r.status='pending'",(org,)):
                stage_date=dt.datetime.fromisoformat(r['stage_at']).replace(tzinfo=dt.timezone.utc).astimezone(ZoneInfo('Asia/Riyadh')).date()
                if stage_date>today-dt.timedelta(days=days):continue
                route=json.loads(r['route']);send(rule,r['id'],str(r['stage']),'طلب مخصص ينتظر مراجعتك رقم '+str(r['id']),[u['id'] for u in users if flexible.allowed(c,u,r,route)])
        elif k in ('inbox_pending','inbox_escalation'):
            import inbox
            inbox.reminders(c,org,now,rule,send)
        else:
            for r in c.execute("SELECT a.* FROM approval_cases a JOIN employees e ON e.org=a.org AND e.id=a.employee WHERE a.org=? AND e.active=1 AND a.status='pending'",(org,)):
                route=custom_routes.case(c,r);stage=route[1] if route else r['stage'];send(rule,r['id'],str(stage),'طلب إجازة أو سلفة ينتظر مراجعتك رقم '+str(r['id']),[u['id'] for u in users if approvals.eligible(c,u,r)])
    c.execute('INSERT INTO automation_runs VALUES (?,?,?) ON CONFLICT(org) DO UPDATE SET at=excluded.at,created=excluded.created',(org,now.isoformat(),created));return created

def run_now(c,u,d):
    core.require(u,'admin');n=run_org(c,u['org']);core.audit(c,u,'automation.run',{'created':n});return n

def run_all(path):
    with core.connect(path) as c:
        core.set_context(c,system=True);c.execute('BEGIN IMMEDIATE')
        total=0
        import saas
        for r in c.execute('SELECT id FROM organizations').fetchall():
            core.set_context(c,org=r[0]);total+=run_org(c,r[0]);saas.lifecycle_org(c,r[0])
        return total

def snapshot(c,u):
    admin=u['role']=='admin';org=u['org'];last=c.execute('SELECT at,created FROM automation_runs WHERE org=?',(org,)).fetchone() if admin else None
    return {'automation_rules':rules(c,org) if admin else [],'automation_last_run':dict(last) if last else None,'automation_notices':[dict(r) for r in c.execute("SELECT id,kind,CASE WHEN kind='inbox_escalation' THEN NULL ELSE target END AS target,message,read_at,at FROM automation_notices WHERE org=? AND recipient=? ORDER BY id DESC LIMIT 500",(org,u['id']))]}

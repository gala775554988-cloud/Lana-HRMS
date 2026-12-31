"""Flexible day shifts and reviewed overtime; no automatic financial posting."""
import datetime as dt
import core, workforce, scheduling, payroll_extra, approvals
SCHEMA='''
CREATE TABLE IF NOT EXISTS shift_flex(org INTEGER NOT NULL,shift INTEGER NOT NULL,flex INTEGER NOT NULL CHECK(flex BETWEEN 0 AND 120),PRIMARY KEY(org,shift),FOREIGN KEY(org,shift) REFERENCES shifts(org,id));
CREATE TABLE IF NOT EXISTS overtime_requests(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,day TEXT NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,minutes INTEGER NOT NULL CHECK(minutes>0),reason TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),created_by INTEGER NOT NULL REFERENCES users(id),decided_by INTEGER REFERENCES users(id),adjustment INTEGER,FOREIGN KEY(org,employee) REFERENCES employees(org,id),FOREIGN KEY(org,adjustment) REFERENCES payroll_adjustments(org,id),UNIQUE(org,employee,day,start,end));
'''
def now():return dt.datetime.now(dt.timezone(dt.timedelta(hours=3)))
def configure(c,u,d):
    core.require(u,'admin','hr');f=d['flex'];s=c.execute('SELECT * FROM shifts WHERE org=? AND id=?',(u['org'],d['shift'])).fetchone()
    if not s or type(f) is not int or not 0<=f<=120 or scheduling.minutes(s['end'])+f>=1440:raise core.Error('هامش الدوام المرن: بين 0 و120 دقيقة ولا يتجاوز نهاية اليوم',field='flex_minutes')
    if c.execute('SELECT 1 FROM shift_days WHERE org=? AND shift=?',(u['org'],s['id'])).fetchone():raise core.Error('الفترة: لا يمكن تغيير سياسة فترة مستخدمة في جدولة قائمة — أنشئ فترة جديدة وعدّل سياستها',field='shift')
    c.execute('INSERT INTO shift_flex VALUES (?,?,?) ON CONFLICT(org,shift) DO UPDATE SET flex=excluded.flex',(u['org'],s['id'],f));core.audit(c,u,'shift.flex',{'id':s['id'],'flex':f});return s['id']
def batch(c,u,d):
    core.require(u,'admin','hr');a=core.date_value(d.get('start'),'start','من تاريخ');b=core.date_value(d.get('end'),'end','إلى تاريخ');days=d['weekdays']
    if not 0<=(b-a).days<=90 or not isinstance(days,list) or not days or any(type(x) is not int or not 0<=x<=6 for x in days):raise core.Error('نطاق الجدولة: حتى 90 يومًا مع اختيار يوم أسبوع واحد على الأقل',field='end')
    dates=[a+dt.timedelta(days=i) for i in range((b-a).days+1) if (a+dt.timedelta(days=i)).weekday() in days]
    if not dates:raise core.Error('لا توجد أيام مطابقة')
    with approvals.atomic(c):
        for day in dates:scheduling.assign(c,u,{'employee':d['employee'],'shift':d['shift'],'day':day.isoformat()})
    return len(dates)
def evidence(c,u,eid,day,start,end):
    a,b=map(scheduling.minutes,(start,end));t=now();date=core.date_value(day,'day','التاريخ')
    if not 0<=a<b or date>t.date() or (date==t.date() and b>t.hour*60+t.minute):raise core.Error('وقت الانصراف: الفترة يجب أن تكون منتهية — اختر وقت انصراف مضى بعد وقت الحضور',field='departure')
    r=c.execute('''SELECT s.start,s.end,COALESCE(f.flex,0) flex,a.arrival,a.departure FROM shift_days d JOIN shifts s ON s.org=d.org AND s.id=d.shift LEFT JOIN shift_flex f ON f.org=s.org AND f.shift=s.id JOIN attendance a ON a.org=d.org AND a.employee=d.employee AND a.day=d.day WHERE d.org=? AND d.employee=? AND d.day=?''',(u['org'],eid,day)).fetchone()
    if not r or not r['departure']:raise core.Error('يلزم دوام وحضور وانصراف موثق')
    arrival,departure=map(scheduling.minutes,(r['arrival'],r['departure']));shift_start,shift_end=map(scheduling.minutes,(r['start'],r['end']));effective_end=shift_end+min(r['flex'],max(0,arrival-shift_start))
    if a<max(arrival,effective_end) or b>departure:raise core.Error('الفترة خارج الحضور الموثق بعد نهاية الدوام')
    if c.execute("SELECT 1 FROM requests WHERE org=? AND employee=? AND status='approved' AND ? BETWEEN start AND end",(u['org'],eid,day)).fetchone():raise core.Error('يوجد تعارض مع إجازة معتمدة')
    return b-a

def submit(c,u,d):
    core.require(u,'admin','hr','employee');eid=u['employee'] if u['role']=='employee' else d['employee'];workforce.employee(c,u,eid,True);day=core.date_value(d.get('day'),'day','التاريخ').isoformat();start,end=(f'{m//60:02d}:{m%60:02d}' for m in map(scheduling.minutes,(d['start'],d['end'])));n=evidence(c,u,eid,day,start,end);reason=d['reason']
    if not isinstance(reason,str) or not 1<=len(reason.strip())<=500:raise core.Error('السبب مطلوب')
    if c.execute("SELECT 1 FROM overtime_requests WHERE org=? AND employee=? AND day=? AND status!='rejected' AND start<? AND end>?",(u['org'],eid,day,end,start)).fetchone():raise core.Error('طلب إضافي متداخل')
    i=c.execute('INSERT INTO overtime_requests(org,employee,day,start,end,minutes,reason,created_by) VALUES (?,?,?,?,?,?,?,?)',(u['org'],eid,day,start,end,n,reason.strip(),u['id'])).lastrowid;core.audit(c,u,'overtime.submitted',{'id':i});return i

def decide(c,u,d):
    core.require(u,'admin','hr');r=c.execute("SELECT * FROM overtime_requests WHERE org=? AND id=? AND status='pending'",(u['org'],d['id'])).fetchone();status=d['status']
    if not r or status not in ('approved','rejected') or r['created_by']==u['id'] or r['employee']==u['employee']:raise core.Error('يلزم مراجع مستقل')
    if status=='approved':
        workforce.employee(c,u,r['employee'],True);evidence(c,u,r['employee'],r['day'],r['start'],r['end'])
    c.execute('UPDATE overtime_requests SET status=?,decided_by=? WHERE id=? AND org=?',(status,u['id'],r['id'],u['org']));core.audit(c,u,'overtime.'+status,{'id':r['id']});return r['id']
def handoff(c,u,d):
    core.require(u,'admin','finance');r=c.execute("SELECT * FROM overtime_requests WHERE org=? AND id=? AND status='approved' AND adjustment IS NULL",(u['org'],d['id'])).fetchone()
    if not r or u['employee']==r['employee']:raise core.Error('لا يوجد طلب معتمد متاح للترحيل')
    evidence(c,u,r['employee'],r['day'],r['start'],r['end'])
    with approvals.atomic(c):
        i=payroll_extra.create(c,u,{'employee':r['employee'],'period':r['day'][:7],'kind':'overtime','reference':f'OT-{r["id"]}','note':'Reviewed overtime request','minutes':r['minutes'],'monthly_hours':d['monthly_hours']});c.execute('UPDATE overtime_requests SET adjustment=? WHERE org=? AND id=?',(i,u['org'],r['id']));core.audit(c,u,'overtime.handoff',{'id':r['id'],'adjustment':i})
    return i

def snapshot(c,u):
    own=u['role']=='employee';rows=c.execute('SELECT r.*,e.name FROM overtime_requests r JOIN employees e ON e.org=r.org AND e.id=r.employee WHERE r.org=?'+(' AND r.employee=?' if own else '')+(' AND r.status=\'approved\'' if u['role']=='finance' else '')+' ORDER BY r.id DESC',(u['org'],u['employee']) if own else (u['org'],));return {'overtime_requests':[dict(r) for r in rows]}

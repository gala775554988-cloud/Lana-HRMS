"""Date-specific schedules and non-financial attendance review."""
import datetime as dt
import core, workforce
SCHEMA='''
CREATE TABLE IF NOT EXISTS shifts(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),name TEXT NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,grace INTEGER NOT NULL CHECK(grace BETWEEN 0 AND 120),UNIQUE(org,name),UNIQUE(org,id));
CREATE TABLE IF NOT EXISTS shift_days(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,shift INTEGER NOT NULL,day TEXT NOT NULL,UNIQUE(org,employee,day),FOREIGN KEY(org,employee) REFERENCES employees(org,id),FOREIGN KEY(org,shift) REFERENCES shifts(org,id));
'''

def minutes(value,field=None,label='الوقت'):
    t=core.time_value(value,field=field,label=label)
    if t.tzinfo or t.second or t.microsecond: raise core.Error(f'{label}: حدد الوقت بالدقائق دون منطقة زمنية',field=field)
    return t.hour*60+t.minute

def create_shift(c,u,d):
    core.require(u,'admin','hr')
    name=str(d.get('name') or '').strip(); start=minutes(d.get('start'),'start','وقت بداية الدوام');end=minutes(d.get('end'),'end','وقت نهاية الدوام'); grace=core.nonnegative(d.get('grace',0),field='grace',label='دقائق السماح')
    if not name or len(name)>120: raise core.Error('اسم فترة الدوام: حقل مطلوب بحد أقصى 120 حرفًا',field='name')
    if start>=end: raise core.Error('وقت نهاية الدوام: يجب أن يكون بعد وقت البداية في اليوم نفسه (الدوام الليلي غير مدعوم بعد)',field='end')
    if grace>120 or grace>=end-start: raise core.Error('دقائق السماح: حتى 120 دقيقة وأقل من مدة الدوام',field='grace')
    fmt=lambda n:f'{n//60:02d}:{n%60:02d}'
    i=c.execute('INSERT INTO shifts(org,name,start,end,grace) VALUES (?,?,?,?,?)',(u['org'],name,fmt(start),fmt(end),grace)).lastrowid
    core.audit(c,u,'shift.created',{'id':i});return i

def assign(c,u,d):
    core.require(u,'admin','hr'); e=workforce.employee(c,u,d['employee'],True);day=core.date_value(d.get('day'),'day','تاريخ الدوام').isoformat()
    s=c.execute('SELECT id FROM shifts WHERE org=? AND id=?',(u['org'],d['shift'])).fetchone()
    if not s:raise core.Error('فترة الدوام: اختر فترة دوام موجودة',field='shift')
    if c.execute('SELECT 1 FROM shift_days WHERE org=? AND employee=? AND day=?',(u['org'],e['id'],day)).fetchone():raise core.Error('التاريخ: يوجد دوام محدد لهذا الموظف في هذا اليوم — اختر يومًا آخر',field='day')
    i=c.execute('INSERT INTO shift_days(org,employee,shift,day) VALUES (?,?,?,?)',(u['org'],e['id'],s['id'],day)).lastrowid
    core.audit(c,u,'shift.assigned',{'id':i});return i

def evaluate(row,today):
    late=early=None;status='scheduled'
    if row['on_leave']:status='leave_conflict' if row['arrival'] else 'leave'
    elif row['arrival']:
        delay=max(0,minutes(row['arrival'])-minutes(row['start']));flex=min(row['flex'],delay);delay-=flex;late=delay if delay>row['grace'] else 0
        if row['departure']:
            early=max(0,minutes(row['end'])+flex-minutes(row['departure']));status='exception' if late or early else 'complete'
        else:status='incomplete'
    elif row['day']<today:status='missing_review'
    return dict(row,status=status,late=late,early=early)

def snapshot(c,u):
    if u['role']=='finance':return {'shifts':[],'shift_days':[]}
    own=u['role']=='employee';args=(u['org'],u['employee']) if own else (u['org'],)
    rows=c.execute('''SELECT d.id,d.day,d.employee,e.name,s.name AS shift_name,s.start,s.end,s.grace,COALESCE(f.flex,0) AS flex,a.arrival,a.departure,EXISTS(SELECT 1 FROM requests r WHERE r.org=d.org AND r.employee=d.employee AND r.status='approved' AND d.day BETWEEN r.start AND r.end) AS on_leave FROM shift_days d JOIN employees e ON e.org=d.org AND e.id=d.employee JOIN shifts s ON s.org=d.org AND s.id=d.shift LEFT JOIN shift_flex f ON f.org=s.org AND f.shift=s.id LEFT JOIN attendance a ON a.org=d.org AND a.employee=d.employee AND a.day=d.day WHERE d.org=?'''+(' AND d.employee=?' if own else '')+' ORDER BY d.day DESC,d.id DESC',args)
    today=dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).date().isoformat()
    shifts=[] if own else [dict(r) for r in c.execute('SELECT s.*,COALESCE(f.flex,0) AS flex FROM shifts s LEFT JOIN shift_flex f ON f.org=s.org AND f.shift=s.id WHERE s.org=? ORDER BY s.name',(u['org'],))]
    return {'shifts':shifts,'shift_days':[evaluate(r,today) for r in rows]}

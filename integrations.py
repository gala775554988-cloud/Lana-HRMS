"""Offline attendance imports with explicit review; external connector readiness registry."""
import csv, datetime as dt, io, json
from zoneinfo import ZoneInfo
import core

PROVIDERS=('attendance','qiwa','mudad','muqeem','gosi')
SCHEMA='''
CREATE TABLE IF NOT EXISTS integration_plans(org INTEGER NOT NULL REFERENCES organizations(id),provider TEXT NOT NULL,reference TEXT NOT NULL,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,provider));
CREATE TABLE IF NOT EXISTS attendance_imports(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),actor INTEGER NOT NULL REFERENCES users(id),source TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','applied','cancelled')),created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,finished_at TEXT);
CREATE TABLE IF NOT EXISTS attendance_import_rows(batch INTEGER NOT NULL REFERENCES attendance_imports(id),line INTEGER NOT NULL,number TEXT NOT NULL,day TEXT NOT NULL,arrival TEXT NOT NULL,departure TEXT NOT NULL,employee INTEGER,status TEXT NOT NULL,reason TEXT NOT NULL,PRIMARY KEY(batch,line));
'''
HEADER=['employee_number','day','arrival','departure']

def configure(c,u,d):
    core.require(u,'admin');provider=d.get('provider');ref=d.get('reference','')
    if provider not in PROVIDERS or not isinstance(ref,str) or len(ref)>120:raise core.Error('مزود التكامل والمرجع: اختر مزودًا معروفًا ومرجعًا حتى 120 حرفًا',field='provider')
    c.execute('INSERT INTO integration_plans(org,provider,reference) VALUES (?,?,?) ON CONFLICT(org,provider) DO UPDATE SET reference=excluded.reference,updated_at=CURRENT_TIMESTAMP',(u['org'],provider,ref.strip()));core.audit(c,u,'integration.plan',{'provider':provider});return provider

def validate(c,org,number,day,arrival,departure):
    e=c.execute('SELECT id,active FROM employees WHERE org=? AND number=?',(org,number)).fetchone()
    if not e or not e['active']:return None,'invalid','رقم وظيفي غير موجود أو غير نشط'
    try:
        date=dt.date.fromisoformat(day);start=dt.time.fromisoformat(arrival);end=dt.time.fromisoformat(departure) if departure else None
        if date.isoformat()!=day or date>dt.datetime.now(ZoneInfo('Asia/Riyadh')).date() or start.isoformat(timespec='minutes')!=arrival or start.tzinfo or (end and (end.isoformat(timespec='minutes')!=departure or end.tzinfo or end<=start)):raise ValueError()
    except ValueError:return e['id'],'invalid','التاريخ أو الوقت بصيغة غير صحيحة؛ يلزم دوام في اليوم نفسه'
    old=c.execute('SELECT arrival,departure FROM attendance WHERE org=? AND employee=? AND day=?',(org,e['id'],day)).fetchone()
    if old:return e['id'],('duplicate' if old['arrival']==arrival and (old['departure'] or '')==departure else 'conflict'),'سجل موجود؛ لن يتم استبداله'
    return e['id'],'ready','جاهز للمراجعة'

def preview(c,u,d):
    core.require(u,'admin','hr');raw=d.get('csv');source=d.get('source','device')
    device=None
    if d.get('device') is not None:
        import work_sites,validation
        device=work_sites.device_row(c,u,validation.identifier(d,'device'),active=True)
    if source not in ('device','other') or not isinstance(raw,str) or len(raw.encode())>50000:raise core.Error('الملف والمصدر: اختر مصدرًا صحيحًا وملفًا حتى 50,000 بايت',field='file')
    try:
        reader=csv.reader(io.StringIO(raw.lstrip('\ufeff'),newline=''),strict=True)
        if next(reader,None)!=HEADER:raise core.Error('ملف الاستيراد: أعمدة الملف غير مطابقة للقالب — نزّل القالب وطابق أسماء الأعمدة وترتيبها',field='content')
        rows=[]
        for i,row in enumerate(reader,2):
            if not row:continue
            if len(rows)>=500 or len(row)!=4 or any(len(v)>100 for v in row):raise core.Error('حد الاستيراد 500 سجل وأربعة أعمدة')
            rows.append((i,*[v.strip() for v in row]))
    except csv.Error:raise core.Error('الملف: صيغة CSV غير صحيحة — راجع الأعمدة والفواصل',field='file')
    if not rows:raise core.Error('الملف فارغ')
    batch=c.execute('INSERT INTO attendance_imports(org,actor,source,device) VALUES (?,?,?,?)',(u['org'],u['id'],source,device['id'] if device else None)).lastrowid
    seen=set(); versions={}
    for _,num,day,arrival,departure in rows:versions.setdefault((num,day),set()).add((arrival,departure))
    for line,num,day,arrival,departure in rows:
        eid,status,reason=validate(c,u['org'],num,day,arrival,departure);key=(num,day)
        if len(versions[key])>1:status,reason='conflict','أوقات متعارضة لنفس الموظف واليوم داخل الملف'
        elif key in seen:status,reason='duplicate','تكرار الرقم الوظيفي واليوم داخل الملف'
        seen.add(key)
        c.execute('INSERT INTO attendance_import_rows VALUES (?,?,?,?,?,?,?,?,?)',(batch,line,num,day,arrival,departure,eid,status,reason))
    core.audit(c,u,'attendance.import.preview',{'id':batch,'rows':len(rows)});return batch

def batch_pending(c,u,d):
    core.require(u,'admin','hr');b=c.execute("SELECT * FROM attendance_imports WHERE org=? AND id=? AND status='pending'",(u['org'],d.get('id'))).fetchone()
    if not b:raise core.Error('دفعة غير متاحة أو سبق إغلاقها')
    return b

def apply(c,u,d):
    b=batch_pending(c,u,d);count=0
    for r in c.execute("SELECT * FROM attendance_import_rows WHERE batch=? AND status='ready' ORDER BY line",(b['id'],)).fetchall():
        eid,status,reason=validate(c,u['org'],r['number'],r['day'],r['arrival'],r['departure'])
        if eid!=r['employee']:status,reason='invalid','تغير الربط الوظيفي منذ المعاينة'
        if status=='ready':
            device=c.execute('SELECT * FROM attendance_devices WHERE org=? AND id=?',(u['org'],b['device'])).fetchone() if b['device'] else None
            c.execute('INSERT INTO attendance(org,employee,day,arrival,departure,source,site) VALUES (?,?,?,?,?,?,?)',(u['org'],eid,r['day'],r['arrival'],r['departure'] or None,'device:'+device['code'] if device else 'import:'+b['source'],device['site'] if device else None));count+=1;status,reason='applied','تم الاستيراد'
        c.execute('UPDATE attendance_import_rows SET status=?,reason=? WHERE batch=? AND line=?',(status,reason,b['id'],r['line']))
    c.execute("UPDATE attendance_imports SET status='applied',finished_at=CURRENT_TIMESTAMP WHERE id=? AND org=?",(b['id'],u['org']))
    if b['device']:
        c.execute('UPDATE attendance_devices SET last_sync_at=CURRENT_TIMESTAMP,last_sync_rows=? WHERE org=? AND id=?',(count,u['org'],b['device']))
    core.audit(c,u,'attendance.import.apply',{'id':b['id'],'applied':count,'device':b['device']});return count

def cancel(c,u,d):
    b=batch_pending(c,u,d);c.execute("UPDATE attendance_imports SET status='cancelled',finished_at=CURRENT_TIMESTAMP WHERE id=? AND org=?",(b['id'],u['org']));core.audit(c,u,'attendance.import.cancel',{'id':b['id']});return b['id']

def snapshot(c,u):
    if u['role'] not in ('admin','hr'):return {'integration_plans':[],'attendance_imports':[]}
    plans={r['provider']:dict(r) for r in c.execute('SELECT provider,reference,updated_at FROM integration_plans WHERE org=?',(u['org'],))} if u['role']=='admin' else {}
    batches=[]
    for b in c.execute('SELECT * FROM attendance_imports WHERE org=? ORDER BY id DESC LIMIT 20',(u['org'],)):
        rows=[dict(r) for r in c.execute('SELECT line,number,day,arrival,departure,status,reason FROM attendance_import_rows WHERE batch=? ORDER BY line',(b['id'],))];counts={k:sum(r['status']==k for r in rows) for k in ('ready','invalid','duplicate','conflict','applied')};batches.append({**dict(b),'rows':rows,'counts':counts})
    return {'integration_plans':[{'provider':k,'reference':plans.get(k,{}).get('reference',''),'connection':'not_connected'} for k in PROVIDERS] if u['role']=='admin' else [],'attendance_imports':batches}

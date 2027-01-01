"""Task assignments and scoped, time-limited substitution."""
import datetime as dt
import core, workforce
SCHEMA='''
CREATE TABLE IF NOT EXISTS work_tasks(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,assignee INTEGER NOT NULL,issuer INTEGER NOT NULL REFERENCES users(id),title TEXT NOT NULL,description TEXT NOT NULL,due TEXT NOT NULL,priority TEXT NOT NULL CHECK(priority IN ('normal','high','urgent')),status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','progress','submitted','closed','cancelled')),submitted_by INTEGER REFERENCES users(id),submitted_employee INTEGER,UNIQUE(org,id),FOREIGN KEY(org,assignee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS task_delegations(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,principal INTEGER NOT NULL,substitute INTEGER NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,reason TEXT NOT NULL,created_by INTEGER NOT NULL REFERENCES users(id),revoked_at TEXT,UNIQUE(org,id),FOREIGN KEY(org,principal) REFERENCES employees(org,id),FOREIGN KEY(org,substitute) REFERENCES employees(org,id),CHECK(principal<>substitute AND start<=end));
CREATE TABLE IF NOT EXISTS task_history(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,task INTEGER NOT NULL,actor INTEGER NOT NULL REFERENCES users(id),delegation INTEGER,event TEXT NOT NULL,note TEXT NOT NULL,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,FOREIGN KEY(org,task) REFERENCES work_tasks(org,id),FOREIGN KEY(org,delegation) REFERENCES task_delegations(org,id));
'''
def today():return dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).date().isoformat()
def date(v,field='due',label='تاريخ الاستحقاق'):return core.date_value(v,field,label).isoformat()
def clean(v,maxlen=500,optional=False):
    if not isinstance(v,str) or len(v.strip())>maxlen or (not optional and not v.strip()):raise core.Error(f'النص: حقل مطلوب بحد أقصى {maxlen} حرفًا')
    return v.strip()
def active(c,u):return (u['employee'] is None and u['role']!='employee') or bool(c.execute('SELECT 1 FROM employees WHERE org=? AND id=? AND active=1',(u['org'],u['employee'])).fetchone())
def manager(c,u,e):return u['employee'] is not None and bool(c.execute('SELECT 1 FROM org_assignments WHERE org=? AND employee=? AND manager=?',(u['org'],e,u['employee'])).fetchone())
def staff(u):return u['role'] in ('admin','hr')
def get(c,u,i):
    r=c.execute('SELECT * FROM work_tasks WHERE org=? AND id=?',(u['org'],i)).fetchone()
    if not r:raise core.Error('المهمة غير متاحة')
    return r
def delegate_for(c,u,p):
    if not active(c,u) or not u['employee']:return None
    r=c.execute('SELECT d.id FROM task_delegations d JOIN employees e ON e.org=d.org AND e.id=d.principal AND e.active=1 WHERE d.org=? AND d.principal=? AND d.substitute=? AND d.revoked_at IS NULL AND d.start<=? AND d.end>=?', (u['org'],p,u['employee'],today(),today())).fetchone()
    return r['id'] if r else None
def worker(c,u,r):return active(c,u) and (u['employee']==r['assignee'] or delegate_for(c,u,r['assignee']) is not None)
def reviewer(c,u,r):return active(c,u) and u['employee']!=r['assignee'] and not worker(c,u,r) and u['id']!=r['submitted_by'] and (u['employee'] is None or u['employee']!=r['submitted_employee']) and (staff(u) or u['id']==r['issuer'])
def history(c,u,i,event,note='',delegation=None):
    hid=c.execute('INSERT INTO task_history(org,task,actor,delegation,event,note) VALUES (?,?,?,?,?,?)',(u['org'],i,u['id'],delegation,event,note)).lastrowid;core.audit(c,u,'task.'+event,{'id':i,'delegation':delegation});return hid
def notify_assignee(c,u,r,event,hid):
    messages={'created':'كُلّفت بمهمة جديدة: ','progress':'أُعيدت إليك مهمة لاستكمالها: ','closed':'أُغلقت مهمتك بعد المراجعة: '}
    if event not in messages:return
    c.execute("INSERT OR IGNORE INTO automation_notices(org,recipient,kind,target,event_key,message) SELECT org,id,'task',?,?,? FROM users WHERE org=? AND employee=? AND id!=?",
              (r['id'],f'{event}-{hid}',messages[event]+r['title'],u['org'],r['assignee'],u['id']))
def create(c,u,d):
    if not isinstance(d,dict):raise core.Error('المهمة: المكلف غيرك، وتاريخ الاستحقاق اليوم أو بعده، والأولوية عادية أو عالية أو عاجلة',field='assignee')
    unknown=set(d)-{'assignee','title','description','due','priority'}
    if unknown:raise core.Error('حقول مهمة غير معروفة: '+', '.join(sorted(str(k) for k in unknown)))
    if type(d.get('assignee')) is not int:raise core.Error('اختر موظفًا واحدًا للتكليف')
    e=workforce.employee(c,u,d['assignee'],True);priority=d.get('priority','normal');due=date(d['due'])
    if not active(c,u) or not (staff(u) or manager(c,u,e['id'])):raise core.Error('لا تملك صلاحية التكليف')
    if e['id']==u['employee'] or due<today() or priority not in ('normal','high','urgent'):raise core.Error('المهمة: المكلف غيرك، وتاريخ الاستحقاق اليوم أو بعده، والأولوية عادية أو عالية أو عاجلة',field='assignee')
    title=clean(d['title'],150)
    i=c.execute('INSERT INTO work_tasks(org,assignee,issuer,title,description,due,priority) VALUES (?,?,?,?,?,?,?)',(u['org'],e['id'],u['id'],title,clean(d.get('description',''),2000,True),due,priority)).lastrowid
    hid=history(c,u,i,'created');notify_assignee(c,u,{'id':i,'assignee':e['id'],'title':title},'created',hid);return i
def transition(c,u,d):
    r=get(c,u,d['id']);target=d['status'];old=r['status'];note=clean(d.get('note',''),500,True);delegation=None
    if (old,target) in (('open','progress'),('open','submitted'),('progress','submitted')) and worker(c,u,r):
        delegation=delegate_for(c,u,r['assignee']) if u['employee']!=r['assignee'] else None
        if target=='submitted' and not note:raise core.Error('أضف نتيجة التنفيذ')
    elif (old,target) in (('submitted','closed'),('submitted','progress'),('open','cancelled'),('progress','cancelled')) and reviewer(c,u,r):
        if not note:raise core.Error('أضف سبب القرار')
    else:raise core.Error('الإجراء غير متاح')
    c.execute('UPDATE work_tasks SET status=?,submitted_by=?,submitted_employee=? WHERE org=? AND id=?',(target,u['id'] if target=='submitted' else r['submitted_by'],u['employee'] if target=='submitted' else r['submitted_employee'],u['org'],r['id']))
    hid=history(c,u,r['id'],target,note,delegation)
    if (old,target) in (('submitted','progress'),('submitted','closed')):notify_assignee(c,u,r,target,hid)
    return r['id']
def grant(c,u,d):
    core.require(u,'admin','hr')
    if not active(c,u):raise core.Error('الحساب غير نشط')
    p=workforce.employee(c,u,d['principal'],True)['id'];s=workforce.employee(c,u,d['substitute'],True)['id'];start=date(d['start']);end=date(d['end']);reason=clean(d['reason'])
    if p==s or end<start or end<today() or (dt.date.fromisoformat(end)-dt.date.fromisoformat(start)).days>365:raise core.Error('التفويض: البديل غيرك، والنهاية بعد البداية وبحد أقصى 365 يومًا',field='end')
    if not c.execute('SELECT 1 FROM users WHERE org=? AND employee=?',(u['org'],s)).fetchone():raise core.Error('يجب وجود حساب للنائب')
    if c.execute('SELECT 1 FROM task_delegations WHERE org=? AND revoked_at IS NULL AND start<=? AND end>=? AND (principal=? OR principal=? OR substitute=?)',(u['org'],end,start,p,s,p)).fetchone():raise core.Error('تفويض متداخل أو متسلسل')
    i=c.execute('INSERT INTO task_delegations(org,principal,substitute,start,end,reason,created_by) VALUES (?,?,?,?,?,?,?)',(u['org'],p,s,start,end,reason,u['id'])).lastrowid;core.audit(c,u,'task.delegation.created',{'id':i});return i
def revoke(c,u,d):
    core.require(u,'admin','hr')
    if not active(c,u):raise core.Error('الحساب غير نشط')
    reason=clean(d['reason'])
    if c.execute('UPDATE task_delegations SET revoked_at=CURRENT_TIMESTAMP WHERE org=? AND id=? AND revoked_at IS NULL',(u['org'],d['id'])).rowcount!=1:raise core.Error('التفويض غير متاح')
    core.audit(c,u,'task.delegation.revoked',{'id':d['id'],'reason':reason});return d['id']
def snapshot(c,u):
    out={'work_tasks':[],'task_delegations':[],'task_candidates':[]}
    if not active(c,u):return out
    for r in c.execute('SELECT t.*,e.name AS assignee_name FROM work_tasks t JOIN employees e ON e.org=t.org AND e.id=t.assignee WHERE t.org=? ORDER BY t.id DESC',(u['org'],)):
        w=worker(c,u,r);v=reviewer(c,u,r)
        if not (staff(u) or w or u['id']==r['issuer']):continue
        x=dict(r);x['can_work']=w;x['can_review']=v;x['overdue']=r['due']<today() and r['status'] in ('open','progress');x['history']=[dict(h) for h in c.execute('SELECT h.event,h.note,h.at,h.delegation,u.username AS actor_name FROM task_history h JOIN users u ON u.id=h.actor WHERE h.org=? AND h.task=? ORDER BY h.id',(u['org'],r['id']))];out['work_tasks'].append(x)
    for r in c.execute('SELECT d.*,p.name AS principal_name,s.name AS substitute_name FROM task_delegations d JOIN employees p ON p.org=d.org AND p.id=d.principal JOIN employees s ON s.org=d.org AND s.id=d.substitute WHERE d.org=? ORDER BY d.id DESC',(u['org'],)):
        if staff(u) or u['employee'] in (r['principal'],r['substitute']):out['task_delegations'].append({**dict(r),'status':'revoked' if r['revoked_at'] else 'scheduled' if today()<r['start'] else 'expired' if today()>r['end'] else 'active'})
    if staff(u):
        out['task_candidates']=[dict(r) for r in c.execute('SELECT id,name FROM employees WHERE org=? AND active=1'+(' AND id!=?' if u['employee'] is not None else '')+' ORDER BY name',(u['org'],u['employee']) if u['employee'] is not None else (u['org'],))]
    elif u['employee'] is not None:
        out['task_candidates']=[dict(r) for r in c.execute('SELECT e.id,e.name FROM employees e JOIN org_assignments a ON a.org=e.org AND a.employee=e.id WHERE e.org=? AND e.active=1 AND a.manager=? AND e.id!=? ORDER BY e.name',(u['org'],u['employee'],u['employee']))]
    return out

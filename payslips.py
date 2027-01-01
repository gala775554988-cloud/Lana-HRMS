"""Explicit publication of reviewed payroll statements, not proof of payment."""
import core, grades, approvals, access, portal, json, structure
SCHEMA='''
CREATE TABLE IF NOT EXISTS payslip_publications(org INTEGER NOT NULL,run INTEGER NOT NULL,employee INTEGER NOT NULL,body TEXT NOT NULL,publisher INTEGER NOT NULL REFERENCES users(id),published_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,run,employee),FOREIGN KEY(org,run) REFERENCES payroll(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS salary_certificates(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,purpose TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','issued','rejected')),requester INTEGER NOT NULL REFERENCES users(id),reviewer INTEGER REFERENCES users(id),body TEXT,decision_note TEXT NOT NULL DEFAULT '',at TEXT DEFAULT CURRENT_TIMESTAMP,FOREIGN KEY(org,employee) REFERENCES employees(org,id));
'''
def publish(c,u,d):
    grades.require(c,u,'admin','finance');run=d['run']
    with approvals.atomic(c):
        r=c.execute("SELECT p.*,o.name AS organization FROM payroll p JOIN organizations o ON o.id=p.org WHERE p.org=? AND p.id=?",(u['org'],run)).fetchone()
        if not r or r['status']!='approved' or r['reviewed_by'] is None:raise core.Error('يتطلب نشر الكشوف الاعتماد النهائي للمسير أولًا (حالة «معتمد»)')
        if r['created_by']==u['id']:raise core.Error('يتطلب نشر الكشوف ناشرًا غير معد المسير')
        if c.execute('SELECT 1 FROM payslip_publications WHERE org=? AND run=?',(u['org'],run)).fetchone():raise core.Error('تم نشر الكشوف سابقًا')
        lines=c.execute('SELECT l.*,e.name,e.number FROM payroll_lines l JOIN employees e ON e.org=l.org AND e.id=l.employee WHERE l.org=? AND l.run=?',(u['org'],run)).fetchall()
        if not lines:raise core.Error('لا توجد كشوف')
        for l in lines:
            if l['net']<0:raise core.Error('صافي الراتب: سالب لهذا الموظف — صحح بنود المسير قبل النشر',field='run')
            body={k:l[k] for k in ('employee','name','number','base','allowance','deduction','net')};body.update(period=r['period'],organization=r['organization'])
            c.execute('INSERT INTO payslip_publications(org,run,employee,body,publisher) VALUES (?,?,?,?,?)',(u['org'],run,l['employee'],json.dumps(body,ensure_ascii=False),u['id']))
            c.execute("INSERT OR IGNORE INTO automation_notices(org,recipient,kind,target,event_key,message) SELECT org,id,'payslip',?,?,'كشف راتب معتمد نهائيًا متاح في حسابك؛ ليس إثبات صرف' FROM users WHERE org=? AND employee=? AND role='employee'",(run,str(run),u['org'],l['employee']))
        core.audit(c,u,'payslip.publish',{'run':run,'count':len(lines)})
    return run

def request(c,u,d):
    e=portal.identity(c,u);purpose=structure.clean(d,'purpose');i=c.execute('INSERT INTO salary_certificates(org,employee,purpose,requester) VALUES (?,?,?,?)',(u['org'],e['id'],purpose,u['id'])).lastrowid;core.audit(c,u,'salary_certificate.request',{'id':i});return i

def decide(c,u,d):
    grades.require(c,u,'admin','finance');status=d['status']
    if status not in ('issued','rejected'):raise core.Error('القرار: اختر إصدار أو رفض',field='status')
    note=d.get('note','')
    if not isinstance(note,str) or len(note.strip())>500:raise core.Error('ملاحظة القرار: الحد الأقصى 500 حرف',field='note')
    note=note.strip()
    if status=='rejected' and not note:raise core.Error('سبب الرفض إلزامي: حدد سبب رفض تعريف الراتب في حقل note')
    with approvals.atomic(c):
        r=c.execute("SELECT s.*,e.name,e.number,e.base,e.allowance,e.active,o.name AS organization FROM salary_certificates s JOIN employees e ON e.org=s.org AND e.id=s.employee JOIN organizations o ON o.id=s.org WHERE s.org=? AND s.id=? AND s.status='pending'",(u['org'],d['id'])).fetchone()
        if not r or r['requester']==u['id'] or not r['active']:raise core.Error('الطلب غير متاح')
        body=json.dumps({k:r[k] for k in ('name','number','base','allowance','organization')},ensure_ascii=False) if status=='issued' else None
        c.execute('UPDATE salary_certificates SET status=?,reviewer=?,body=?,decision_note=? WHERE org=? AND id=?',(status,u['id'],body,note,u['org'],r['id']))
        message='تم رفض طلب تعريف الراتب: '+note if status=='rejected' else 'تم إصدار تعريف الراتب'
        c.execute("INSERT OR IGNORE INTO automation_notices(org,recipient,kind,target,event_key,message) VALUES (?,?,'salary_certificate',?,?,?)",(u['org'],r['requester'],r['id'],status,message))
        core.audit(c,u,'salary_certificate.decide',{'id':r['id'],'status':status,'note':note})
    return r['id']

def snapshot(c,u):
    result={'payslips':[],'salary_certificates':[],'published_runs':[]}
    if access.profile(c,u):return result
    org=u['org'];role=u['role']
    if role=='employee':
        try:e=portal.identity(c,u)
        except core.Error:return result
        where=' AND employee=?';args=(org,e['id'])
    elif role in ('admin','finance'):where='';args=(org,)
    else:return result
    result['payslips']=[dict(json.loads(r['body']),run=r['run'],published_at=r['published_at']) for r in c.execute('SELECT * FROM payslip_publications WHERE org=?'+where+' ORDER BY run DESC',args)]
    result['salary_certificates']=[dict(id=r['id'],employee=r['employee'],purpose=r['purpose'],status=r['status'],at=r['at'],decision_note=r['decision_note'],body=json.loads(r['body']) if r['body'] else None) for r in c.execute('SELECT * FROM salary_certificates WHERE org=?'+where+' ORDER BY id DESC',args)]
    if role in ('admin','finance'):result['published_runs']=list({r['run'] for r in result['payslips']})
    return result

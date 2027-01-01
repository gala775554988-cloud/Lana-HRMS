"""Reviewed monthly insurance amounts; no statutory rate inference or filing."""
import core, payroll_extra, workforce, loans, access
SCHEMA='''
CREATE TABLE IF NOT EXISTS insurance_monthly(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,period TEXT NOT NULL,employee_amount INTEGER NOT NULL CHECK(employee_amount>=0),employer_amount INTEGER NOT NULL CHECK(employer_amount>=0),reference TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),created_by INTEGER NOT NULL REFERENCES users(id),decided_by INTEGER REFERENCES users(id),adjustment INTEGER REFERENCES payroll_adjustments(id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE UNIQUE INDEX IF NOT EXISTS insurance_monthly_live ON insurance_monthly(org,employee,period) WHERE status!='rejected';
CREATE TABLE IF NOT EXISTS insurance_run_cost(org INTEGER NOT NULL,run INTEGER NOT NULL,employee INTEGER NOT NULL,record INTEGER NOT NULL UNIQUE REFERENCES insurance_monthly(id),employee_amount INTEGER NOT NULL,employer_amount INTEGER NOT NULL,PRIMARY KEY(run,employee),FOREIGN KEY(org,run) REFERENCES payroll(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
'''
def authorized(c,u):
    core.require(u,'admin','finance')
    access.guard(c,u,'/api/insurance/submit',{})
def submit(c,u,d):
    authorized(c,u);p=loans.period(d['period']);payroll_extra.unlocked(c,u,p);e=d['employee'];workforce.employee(c,u,e,True)
    if u['employee']==e:raise core.Error('الموظف: لا يمكن إدخال اشتراكك الشخصي بنفسك',field='employee')
    a=core.riyals_to_halalas(d['employee_amount_riyals'],'employee_amount','حصة الموظف') if 'employee_amount_riyals' in d else core.nonnegative(d.get('employee_amount'),field='employee_amount',label='حصة الموظف')
    b=core.riyals_to_halalas(d['employer_amount_riyals'],'employer_amount','حصة المنشأة') if 'employer_amount_riyals' in d else core.nonnegative(d.get('employer_amount'),field='employer_amount',label='حصة المنشأة')
    ref=d.get('reference')
    if not isinstance(ref,str) or not 1<=len(ref.strip())<=100:raise core.Error('مرجع الاشتراك: حقل مطلوب بحد أقصى 100 حرف',field='reference')
    if c.execute("SELECT 1 FROM insurance_monthly WHERE org=? AND employee=? AND period=? AND status!='rejected'",(u['org'],e,p)).fetchone():raise core.Error('اشتراك مسجل للفترة')
    if c.execute("SELECT 1 FROM payroll_adjustments WHERE org=? AND employee=? AND period=? AND kind='insurance' AND status!='rejected'",(u['org'],e,p)).fetchone():raise core.Error('يوجد استقطاع تأمينات سابق')
    i=c.execute('INSERT INTO insurance_monthly(org,employee,period,employee_amount,employer_amount,reference,created_by) VALUES (?,?,?,?,?,?,?)',(u['org'],e,p,a,b,ref.strip(),u['id'])).lastrowid
    core.audit(c,u,'insurance.submitted',{'id':i});return i
def decide(c,u,d):
    authorized(c,u);status=d['status'];r=c.execute("SELECT * FROM insurance_monthly WHERE org=? AND id=? AND status='pending'",(u['org'],d['id'])).fetchone()
    if status not in ('approved','rejected') or not r or r['created_by']==u['id'] or r['employee']==u['employee']:raise core.Error('القرار: اختر اعتماد أو رفض من مراجع مستقل عن المنشئ والموظف',field='status')
    payroll_extra.unlocked(c,u,r['period']);adj=None
    if status=='approved':
        workforce.employee(c,u,r['employee'],True)
        if c.execute("SELECT 1 FROM payroll_adjustments WHERE org=? AND employee=? AND period=? AND kind='insurance' AND status!='rejected'",(u['org'],r['employee'],r['period'])).fetchone():raise core.Error('يوجد استقطاع تأمينات سابق')
        if r['employee_amount']:
            adj=c.execute("INSERT INTO payroll_adjustments(org,employee,period,kind,amount,reference,note,status,created_by,decided_by) VALUES (?,?,?,'insurance',?,?,?,'approved',?,?)",(u['org'],r['employee'],r['period'],r['employee_amount'],'social-insurance:'+str(r['id']),'اشتراك شهري مراجع',r['created_by'],u['id'])).lastrowid
    c.execute('UPDATE insurance_monthly SET status=?,decided_by=?,adjustment=? WHERE org=? AND id=?',(status,u['id'],adj,u['org'],r['id']));core.audit(c,u,'insurance.'+status,{'id':r['id']});return r['id']
def freeze(c,u,run,p):
    rows=c.execute("SELECT * FROM insurance_monthly WHERE org=? AND period=? AND status!='rejected'",(u['org'],p)).fetchall()
    for r in rows:
        if r['status']!='approved':raise core.Error('اشتراكات تأمينات غير مراجعة')
        if not c.execute('SELECT 1 FROM payroll_lines WHERE org=? AND run=? AND employee=?',(u['org'],run,r['employee'])).fetchone():raise core.Error('موظف التأمينات خارج المسير')
        if r['adjustment'] and not c.execute('SELECT 1 FROM payroll_adjustment_lines WHERE org=? AND run=? AND adjustment=?',(u['org'],run,r['adjustment'])).fetchone():raise core.Error('استقطاع التأمينات غير مطابق')
        c.execute('INSERT INTO insurance_run_cost VALUES (?,?,?,?,?,?)',(u['org'],run,r['employee'],r['id'],r['employee_amount'],r['employer_amount']))
def snapshot(c,u):
    out={'insurance_monthly':[],'insurance_run_costs':[]}
    if u['role'] not in ('admin','finance'):return out
    out['insurance_monthly']=[dict(r) for r in c.execute('SELECT i.*,e.name FROM insurance_monthly i JOIN employees e ON e.org=i.org AND e.id=i.employee WHERE i.org=? ORDER BY i.id DESC',(u['org'],))]
    out['insurance_run_costs']=[dict(r) for r in c.execute('SELECT p.period,SUM(i.employee_amount) employee_amount,SUM(i.employer_amount) employer_amount FROM insurance_run_cost i JOIN payroll p ON p.org=i.org AND p.id=i.run WHERE i.org=? GROUP BY p.period',(u['org'],))]
    return out

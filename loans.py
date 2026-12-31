"""Loan workflow and proposed payroll deductions. No bank transfers or final posting."""
import re
from decimal import Decimal, InvalidOperation
import core, workforce

SCHEMA = '''
CREATE TABLE IF NOT EXISTS loans(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,principal INTEGER NOT NULL CHECK(principal>0),months INTEGER NOT NULL CHECK(months BETWEEN 1 AND 60),first_period TEXT NOT NULL,reason TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','disbursed')),created_by INTEGER NOT NULL REFERENCES users(id),decided_by INTEGER REFERENCES users(id),decided_at TEXT,disbursement_ref TEXT,disbursed_at TEXT,decision_note TEXT NOT NULL DEFAULT '',UNIQUE(org,id),UNIQUE(org,disbursement_ref),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS loan_installments(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,loan INTEGER NOT NULL,period TEXT NOT NULL,amount INTEGER NOT NULL CHECK(amount>0),UNIQUE(org,id),UNIQUE(org,loan,period),FOREIGN KEY(org,loan) REFERENCES loans(org,id));
CREATE TABLE IF NOT EXISTS loan_payroll_proposals(org INTEGER NOT NULL,run INTEGER NOT NULL,installment INTEGER NOT NULL,PRIMARY KEY(org,installment),FOREIGN KEY(org,run) REFERENCES payroll(org,id),FOREIGN KEY(org,installment) REFERENCES loan_installments(org,id));
'''

def period(value):
    # Accepts the browser month value ('2026-12') and the displayed
    # text some browsers/locales send back ('December 2026'); every
    # rejection names first_period so it renders under the field.
    import validation
    return validation.month_value(value,field='first_period',
                                  name='شهر أول قسط')

def principal_halalas(d):
    """UI amount is in riyals (principal_riyals); stored halalas.
    Legacy principal (halalas) stays accepted for API compatibility."""
    if 'principal_riyals' in d and d.get('principal_riyals') not in (None,''):
        raw=d.get('principal_riyals')
        if isinstance(raw,bool):
            raise core.Error('مبلغ السلفة: أدخل مبلغًا صحيحًا بالريال (مثال 5000)',field='principal')
        try:
            amount=Decimal(core.normalize_digits(str(raw)).strip().replace(',',''))
        except InvalidOperation:
            raise core.Error('مبلغ السلفة: أدخل مبلغًا صحيحًا بالريال (مثال 5000)',field='principal')
        if not amount.is_finite() or amount<=0:
            raise core.Error('مبلغ السلفة: يجب أن يكون أكبر من صفر ريال',field='principal')
        if amount>100_000_000:
            raise core.Error('مبلغ السلفة: الحد الأقصى 100,000,000 ريال',field='principal')
        halalas=(amount*100).quantize(Decimal('1'))
        if amount*100!=halalas:
            raise core.Error('مبلغ السلفة: بدقة هللة واحدة كحد أقصى (خانتان عشريتان)',field='principal')
        return int(halalas)
    if 'principal_riyals' in d:
        raise core.Error('مبلغ السلفة: حقل مطلوب — أدخل المبلغ بالريال',field='principal')
    principal=core.nonnegative(d.get('principal'),field='principal',label='مبلغ السلفة')
    if principal==0:
        raise core.Error('مبلغ السلفة: يجب أن يكون أكبر من صفر',field='principal')
    return principal

def schedule(principal,months,first):
    core.nonnegative(principal,field='principal',label='مبلغ السلفة')
    if type(months) is not int or not 1<=months<=60:
        raise core.Error('عدد الأقساط الشهرية: بين 1 و60 قسطًا',field='months')
    if principal<months:
        raise core.Error(f'مبلغ السلفة: {principal/100:,.2f} ريال لا يكفي لـ{months} أقساط (الحد الأدنى هللة واحدة لكل قسط) — زد المبلغ أو قلّل الأقساط',field='principal')
    y,m=map(int,period(first).split('-'));q,r=divmod(principal,months)
    if y*12+m-1+months-1>=10000*12:
        raise core.Error('شهر أول قسط: آخر قسط يتجاوز سنة 9999 — اختر شهرًا أبكر أو أقساطًا أقل',field='first_period')
    return [(f'{(y*12+m-1+i)//12:04d}-{(m-1+i)%12+1:02d}',q+(i<r)) for i in range(months)]

def request(c,u,d):
    import approvals
    with approvals.atomic(c):
        i=_request(c,u,d);approvals.create(c,u,'loan',i,u['employee'] if u['role']=='employee' else d['employee']);return i

def _request(c,u,d):
    core.require(u,'admin','finance','employee');eid=u['employee'] if u['role']=='employee' else d.get('employee')
    if type(eid) is not int:raise core.Error('الموظف: اختر موظفًا من القائمة',field='employee')
    workforce.employee(c,u,eid,True)
    principal=principal_halalas(d)
    months=core.integer_value(d.get('months'),field='months',label='عدد الأقساط الشهرية')
    if not 1<=months<=60:raise core.Error('عدد الأقساط الشهرية: بين 1 و60 قسطًا',field='months')
    first=period(core.normalize_digits(d.get('first_period')) if isinstance(d.get('first_period'),str) else d.get('first_period'));schedule(principal,months,first)
    reason=str(d.get('reason') or '').strip()
    if not reason:raise core.Error('سبب السلفة: حقل مطلوب — اكتب سبب طلب السلفة',field='reason')
    if len(reason)>500:raise core.Error('سبب السلفة: الحد الأقصى 500 حرف',field='reason')
    if c.execute("SELECT 1 FROM loans WHERE org=? AND employee=? AND principal=? AND months=? AND first_period=? AND reason=? AND status='pending'",(u['org'],eid,principal,months,first,reason)).fetchone():
        raise core.Error('سبب السلفة: يوجد طلب سلفة متماثل قيد المراجعة بالفعل؛ لم يُنشأ طلب مكرر',field='reason')
    i=c.execute('INSERT INTO loans(org,employee,principal,months,first_period,reason,created_by) VALUES (?,?,?,?,?,?,?)',(u['org'],eid,principal,months,first,reason,u['id'])).lastrowid
    core.audit(c,u,'loan.requested',{'id':i});return i

def decide(c,u,d):
    import approvals
    approvals.guard(c,u,'loan',d['id']);return _decide_loan(c,u,d)

def _decide_loan(c,u,d):
    core.require(u,'admin','finance');status=d['status']
    if status not in ('approved','rejected'):raise core.Error('القرار: اختر اعتماد أو رفض',field='status')
    note=d.get('note','')
    if not isinstance(note,str) or len(note.strip())>500:raise core.Error('ملاحظة القرار: الحد الأقصى 500 حرف',field='note')
    note=note.strip()
    if status=='rejected' and not note:raise core.Error('سبب الرفض: حقل مطلوب عند الرفض — اكتب سبب رفض طلب السلفة',field='note')
    l=c.execute("SELECT * FROM loans WHERE org=? AND id=? AND status='pending'",(u['org'],d['id'])).fetchone()
    if not l or l['created_by']==u['id'] or l['employee']==u['employee']:raise core.Error('يتطلب القرار مستخدمًا مستقلًا وطلبًا معلقًا')
    if status=='approved':workforce.employee(c,u,l['employee'],True)
    c.execute('UPDATE loans SET status=?,decided_by=?,decided_at=CURRENT_TIMESTAMP,decision_note=? WHERE org=? AND id=?',(status,u['id'],note,u['org'],l['id']));core.audit(c,u,'loan.'+status,{'id':l['id'],'note':note});return l['id']

def disburse(c,u,d):
    core.require(u,'admin','finance');ref=str(d['reference']).strip()
    if not ref or len(ref)>120:raise core.Error('مرجع الصرف الخارجي: حقل مطلوب بحد أقصى 120 حرفًا',field='reference')
    l=c.execute("SELECT * FROM loans WHERE org=? AND id=? AND status='approved'",(u['org'],d['id'])).fetchone()
    if not l or l['employee']==u['employee']:raise core.Error('السلفة غير معتمدة أو الصلاحية غير متاحة')
    workforce.employee(c,u,l['employee'],True)
    if c.execute('SELECT 1 FROM payroll WHERE org=? AND period>=?',(u['org'],l['first_period'])).fetchone():raise core.Error('شهر أول قسط يتداخل مع مسير موجود؛ لا يمكن تسجيل الصرف')
    c.execute("UPDATE loans SET status='disbursed',disbursement_ref=?,disbursed_at=CURRENT_TIMESTAMP WHERE org=? AND id=?",(ref,u['org'],l['id']))
    c.executemany('INSERT INTO loan_installments(org,loan,period,amount) VALUES (?,?,?,?)',[(u['org'],l['id'],p,a) for p,a in schedule(l['principal'],l['months'],l['first_period'])]);core.audit(c,u,'loan.disbursement_recorded',{'id':l['id'],'reference':ref});return l['id']

def propose(c,u,run,p):
    # Only matching month, only for employees in this payroll. No settlement is posted.
    rows=c.execute('''SELECT i.id,i.amount,l.employee FROM loan_installments i JOIN loans l ON l.org=i.org AND l.id=i.loan JOIN payroll_lines pl ON pl.org=l.org AND pl.employee=l.employee AND pl.run=? WHERE i.org=? AND i.period=? AND l.status='disbursed' ''',(run,u['org'],p)).fetchall()
    totals={}
    for r in rows:totals[r['employee']]=totals.get(r['employee'],0)+r['amount']
    for eid,total in totals.items():
        line=c.execute('SELECT net FROM payroll_lines WHERE org=? AND run=? AND employee=?',(u['org'],run,eid)).fetchone()
        if total>line['net']:raise core.Error('الأقساط تتجاوز صافي الراتب الأولي؛ يلزم تدخل المالية')
    for r in rows:c.execute('INSERT INTO loan_payroll_proposals VALUES (?,?,?)',(u['org'],run,r['id']))
    for eid,total in totals.items():c.execute('UPDATE payroll_lines SET deduction=deduction+?,net=net-? WHERE org=? AND run=? AND employee=?',(total,total,u['org'],run,eid))

def snapshot(c,u):
    empty={'loans':[],'loan_installments':[],'financial_accounts':[],'payroll_details':[]}
    if u['role']=='hr':return empty
    own=u['role']=='employee';scope=' AND l.employee=?' if own else '';args=(u['org'],u['employee']) if own else (u['org'],)
    cols='l.id,l.employee,l.principal,l.months,l.first_period,l.reason,l.status,l.disbursed_at,l.decision_note'+('' if own else ',l.disbursement_ref,l.created_by,l.decided_at')
    loans=[dict(r) for r in c.execute('SELECT '+cols+',e.name FROM loans l JOIN employees e ON e.org=l.org AND e.id=l.employee WHERE l.org=?'+scope+' ORDER BY l.id DESC',args)]
    installments=[dict(r) for r in c.execute('''SELECT i.id,i.loan,i.period,i.amount,l.employee,e.name,p.run AS proposed_run FROM loan_installments i JOIN loans l ON l.org=i.org AND l.id=i.loan JOIN employees e ON e.org=l.org AND e.id=l.employee LEFT JOIN loan_payroll_proposals p ON p.org=i.org AND p.installment=i.id WHERE l.org=?'''+scope+' ORDER BY i.period,i.id',args)]
    have={i['loan'] for i in installments}
    for l in loans:
        if l['id'] in have or l['status']=='rejected':continue
        for period,amount in schedule(l['principal'],l['months'],l['first_period']):
            installments.append({'id':None,'loan':l['id'],'period':period,'amount':amount,
                                 'employee':l['employee'],'name':l['name'],'proposed_run':None,
                                 'proposed_schedule':True})
    installments.sort(key=lambda i:(i['period'],i['loan']))
    accounts={}
    for l in loans:
        if l['status']!='disbursed':continue
        a=accounts.setdefault(l['employee'],{'employee':l['employee'],'name':l['name'],'disbursed':0,'confirmed_repaid':0,'outstanding':0,'proposed':0})
        a['disbursed']+=l['principal'];a['outstanding']+=l['principal']
    for i in installments:
        if i['proposed_run'] is not None:accounts[i['employee']]['proposed']+=i['amount']
    details=[] if own else [dict(r) for r in c.execute('SELECT pl.*,e.name,p.period FROM payroll_lines pl JOIN employees e ON e.org=pl.org AND e.id=pl.employee JOIN payroll p ON p.org=pl.org AND p.id=pl.run WHERE pl.org=? ORDER BY p.period DESC,e.name',(u['org'],))]
    return {'loans':loans,'loan_installments':installments,'financial_accounts':list(accounts.values()),'payroll_details':details}

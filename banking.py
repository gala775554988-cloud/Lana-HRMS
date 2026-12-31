"""Encrypted bank account proposals and internal payment preparation; no bank submission."""
import os,re
import core, approvals, grades, access, portal
SCHEMA='''
CREATE TABLE IF NOT EXISTS bank_accounts(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,iban_cipher TEXT NOT NULL,last4 TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','superseded')),creator INTEGER NOT NULL REFERENCES users(id),reviewer INTEGER REFERENCES users(id),at TEXT DEFAULT CURRENT_TIMESTAMP,UNIQUE(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE UNIQUE INDEX IF NOT EXISTS bank_one_pending ON bank_accounts(org,employee) WHERE status='pending';
CREATE UNIQUE INDEX IF NOT EXISTS bank_one_active ON bank_accounts(org,employee) WHERE status='approved';
CREATE TABLE IF NOT EXISTS payment_preparations(org INTEGER NOT NULL,run INTEGER NOT NULL,creator INTEGER NOT NULL REFERENCES users(id),at TEXT DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,run),FOREIGN KEY(org,run) REFERENCES payroll(org,id));
CREATE TABLE IF NOT EXISTS payment_preparation_lines(org INTEGER NOT NULL,run INTEGER NOT NULL,employee INTEGER NOT NULL,account INTEGER NOT NULL,amount INTEGER NOT NULL CHECK(amount>0),PRIMARY KEY(org,run,employee),FOREIGN KEY(org,run) REFERENCES payment_preparations(org,run),FOREIGN KEY(org,employee) REFERENCES employees(org,id),FOREIGN KEY(org,account) REFERENCES bank_accounts(org,id));
'''
def normalize(value):
    if not isinstance(value,str) or len(value)>80:raise core.Error('الآيبان: حقل مطلوب — أدخل الآيبان كاملًا',field='iban')
    v=value.replace(' ','').upper()
    if not re.fullmatch(r'SA[0-9]{22}',v) or int(v[4:]+ '2810'+v[2:4])%97!=1:raise core.Error('الآيبان: يجب أن يكون سعوديًا بصيغة SA متبوعة بـ22 رقمًا وأن يجتاز التحقق',field='iban')
    return v

def cipher():
    from cryptography.fernet import Fernet
    try:return Fernet(os.environ['MADAR_BANK_KEY'].encode())
    except (KeyError,ValueError):raise core.Error('مفتاح حماية الحسابات البنكية غير مهيأ')

def submit(c,u,d):
    if u['role']=='employee':eid=portal.identity(c,u)['id']
    else:grades.require(c,u,'admin','finance');eid=d.get('employee')
    if access.profile(c,u):raise core.Error('صلاحية غير متاحة')
    v=normalize(d.get('iban'))
    import data_crypto,base64
    encrypted='a256:'+base64.b64encode(data_crypto.seal(v.encode(),f'bank/{u["org"]}/{eid}',required=True)).decode() if data_crypto.configured() else cipher().encrypt(v.encode()).decode()
    with approvals.atomic(c):
        if not c.execute('SELECT 1 FROM employees WHERE org=? AND id=? AND active=1',(u['org'],eid)).fetchone():raise core.Error('موظف غير متاح')
        if c.execute("SELECT 1 FROM bank_accounts WHERE org=? AND employee=? AND status='pending'",(u['org'],eid)).fetchone():raise core.Error('يوجد طلب قيد المراجعة')
        i=c.execute('INSERT INTO bank_accounts(org,employee,iban_cipher,last4,creator) VALUES (?,?,?,?,?)',(u['org'],eid,encrypted,v[-4:],u['id'])).lastrowid
        core.audit(c,u,'bank.submit',{'id':i})
    return i

def decide(c,u,d):
    grades.require(c,u,'admin','finance');status=d.get('status')
    if status not in ('approved','rejected'):raise core.Error('القرار: اختر اعتماد أو رفض',field='status')
    with approvals.atomic(c):
        r=c.execute("SELECT b.* FROM bank_accounts b JOIN employees e ON e.org=b.org AND e.id=b.employee WHERE b.org=? AND b.id=? AND b.status='pending' AND e.active=1",(u['org'],d.get('id'))).fetchone()
        if not r or r['creator']==u['id'] or u['employee']==r['employee']:raise core.Error('مراجعة مستقلة مطلوبة')
        if status=='approved':c.execute("UPDATE bank_accounts SET status='superseded' WHERE org=? AND employee=? AND status='approved'",(u['org'],r['employee']))
        c.execute('UPDATE bank_accounts SET status=?,reviewer=? WHERE id=?',(status,u['id'],r['id']))
        core.audit(c,u,'bank.decide',{'id':r['id'],'status':status})
    return r['id']

def prepare(c,u,d):
    grades.require(c,u,'admin','finance');run=d.get('run')
    with approvals.atomic(c):
        r=c.execute("SELECT * FROM payroll WHERE org=? AND id=?",(u['org'],run)).fetchone()
        if not r or r['status']!='approved' or r['reviewed_by'] is None:raise core.Error('يتطلب تجهيز الدفع الاعتماد النهائي للمسير أولًا (حالة «معتمد»)')
        if r['created_by']==u['id']:raise core.Error('يتطلب تجهيز الدفع معدًّا مستقلًا عن منشئ المسير')
        if c.execute('SELECT 1 FROM payment_preparations WHERE org=? AND run=?',(u['org'],run)).fetchone():raise core.Error('تم تجهيز المسير سابقًا')
        lines=c.execute("SELECT l.employee,l.net,b.id AS account FROM payroll_lines l LEFT JOIN bank_accounts b ON b.org=l.org AND b.employee=l.employee AND b.status='approved' WHERE l.org=? AND l.run=? AND l.net>0",(u['org'],run)).fetchall()
        if not lines or any(x['account'] is None for x in lines):raise core.Error('توجد حسابات بنكية غير معتمدة أو لا توجد مبالغ موجبة')
        c.execute('INSERT INTO payment_preparations(org,run,creator) VALUES (?,?,?)',(u['org'],run,u['id']))
        c.executemany('INSERT INTO payment_preparation_lines VALUES (?,?,?,?,?)',[(u['org'],run,x['employee'],x['account'],x['net']) for x in lines]);core.audit(c,u,'bank.prepare',{'run':run,'count':len(lines)})
    return run

def snapshot(c,u):
    out={'bank_accounts':[],'payment_preparations':[]}
    if access.profile(c,u):return out
    if u['role']=='employee':
        try:e=portal.identity(c,u)
        except core.Error:return out
        where=' AND b.employee=?';args=(u['org'],e['id'])
    elif u['role'] in ('admin','finance'):where='';args=(u['org'],)
    else:return out
    out['bank_accounts']=[dict(r) for r in c.execute('SELECT b.id,b.employee,e.name,b.last4,b.status,b.at,b.creator FROM bank_accounts b JOIN employees e ON e.org=b.org AND e.id=b.employee WHERE b.org=?'+where+' ORDER BY b.id DESC',args)]
    if u['role']!='employee':out['payment_preparations']=[dict(r) for r in c.execute('SELECT p.run,p.at,r.period,COUNT(l.employee) AS count,SUM(l.amount) AS total FROM payment_preparations p JOIN payroll r ON r.org=p.org AND r.id=p.run JOIN payment_preparation_lines l ON l.org=p.org AND l.run=p.run WHERE p.org=? GROUP BY p.run,p.at,r.period',(u['org'],))]
    return out

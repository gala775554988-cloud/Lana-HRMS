"""Independent HR foundation; all monetary amounts are integer halalas."""
import sqlite3, secrets, hashlib, hmac, datetime as dt, json, re, threading, time
from contextlib import contextmanager
SCHEMA='''
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS organizations(id INTEGER PRIMARY KEY,name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS employees(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),number TEXT NOT NULL,name TEXT NOT NULL,department TEXT NOT NULL,base INTEGER NOT NULL CHECK(base>=0),allowance INTEGER NOT NULL DEFAULT 0 CHECK(allowance>=0),active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),UNIQUE(org,number),UNIQUE(org,id));
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),username TEXT NOT NULL UNIQUE,password TEXT NOT NULL,role TEXT NOT NULL CHECK(role IN ('admin','hr','finance','employee')),employee INTEGER,FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),csrf TEXT NOT NULL,expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS balances(org INTEGER NOT NULL,employee INTEGER NOT NULL,days INTEGER NOT NULL CHECK(days>=0),PRIMARY KEY(org,employee),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,days INTEGER NOT NULL CHECK(days>0),status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),note TEXT NOT NULL DEFAULT '',decision_note TEXT NOT NULL DEFAULT '',FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS payroll(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),period TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','reviewed','approved')),created_by INTEGER NOT NULL REFERENCES users(id),reviewed_by INTEGER REFERENCES users(id),UNIQUE(org,period),UNIQUE(org,id));
CREATE TABLE IF NOT EXISTS payroll_lines(org INTEGER NOT NULL,run INTEGER NOT NULL,employee INTEGER NOT NULL,base INTEGER NOT NULL,allowance INTEGER NOT NULL,deduction INTEGER NOT NULL DEFAULT 0,net INTEGER NOT NULL,PRIMARY KEY(run,employee),FOREIGN KEY(org,run) REFERENCES payroll(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,actor INTEGER NOT NULL,event TEXT NOT NULL,details TEXT NOT NULL,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
'''
class Error(Exception):
    """Arabic user error; field names the form field it belongs to."""
    def __init__(self,message,field=None):
        super().__init__(message);self.field=field

_DIGITS=str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹','01234567890123456789')
def normalize_digits(value):
    return value.translate(_DIGITS) if isinstance(value,str) else value
def integer_value(value,field=None,label='القيمة الرقمية'):
    if isinstance(value,str):
        text=normalize_digits(value).strip().replace(',','').replace('٬','')
        if re.fullmatch(r'-?\d+',text):value=int(text)
    if type(value) is not int:
        raise Error(f'{label}: أدخل رقمًا صحيحًا',field=field)
    return value

class Connection(sqlite3.Connection):
    def __exit__(self,*args):
        try:return super().__exit__(*args)
        finally:self.close()

def set_context(c,org=None,user=None,system=False):
    # PostgreSQL RLS context; SQLite development backend is a no-op.
    setter=getattr(c,'set_context',None)
    if setter:setter(org=org,user=user,system=system)

# --- Process-local cache for slow-changing, org-scoped reference data ---
# Identity/brand, dictionaries. Strict isolation: the key carries a
# fingerprint of the database itself (file path, or a hash of the
# PostgreSQL URL -- the URL itself is never stored or printed) plus the
# org id, so two tenants, and two different databases in one process,
# can never share an entry. Short TTL bounds staleness for writes that
# happen in modules without an invalidation hook; writers that do have
# a hook call cache_invalidate. In-memory SQLite is never cached (its
# identity cannot be fingerprinted safely across connection reuse).
_CACHE={}
_CACHE_LOCK=threading.Lock()
CACHE_TTL=30.0

def _db_key(c):
    stamped=getattr(c,'_madar_db_key',None)
    if stamped:return stamped
    url=getattr(c,'url',None)
    if url:return 'pg:'+hashlib.sha256(str(url).encode()).hexdigest()
    try:
        for _seq,name,file in c.execute('PRAGMA database_list'):
            if name=='main':return 'sqlite:'+file if file else None
    except Exception:
        return None
    return None

def cache_get(c,kind,org):
    key=_db_key(c)
    if key is None:return None
    with _CACHE_LOCK:
        entry=_CACHE.get((key,kind,org))
        if entry and entry[0]>time.monotonic():
            value=entry[1]
            return dict(value) if isinstance(value,dict) else list(value) if isinstance(value,list) else value
        _CACHE.pop((key,kind,org),None)
    return None

def cache_put(c,kind,org,value,ttl=CACHE_TTL):
    key=_db_key(c)
    if key is None:return value
    stored=dict(value) if isinstance(value,dict) else list(value) if isinstance(value,list) else value
    with _CACHE_LOCK:
        if len(_CACHE)>512:_CACHE.clear()
        _CACHE[(key,kind,org)]=(time.monotonic()+ttl,stored)
    return value

def cache_invalidate(c,kind=None,org=None):
    key=_db_key(c)
    if key is None:return
    with _CACHE_LOCK:
        for entry in [k for k in _CACHE if k[0]==key and (kind is None or k[1]==kind) and (org is None or k[2]==org)]:
            del _CACHE[entry]

def connect(path):
    if str(path).startswith(('postgresql://','postgres://')):
        import postgres
        c=postgres.connect(path)
        c._madar_db_key='pg:'+hashlib.sha256(str(path).encode()).hexdigest()
        return c
    c=sqlite3.connect(path,timeout=10,factory=Connection); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON')
    if str(path) not in (':memory:',''):c._madar_db_key='sqlite:'+str(path)
    return c

def initialize(path):
    if str(path).startswith(('postgresql://','postgres://')):
        import postgres
        return postgres.initialize(path)
    import workforce, assets, scheduling, loans, structure, approvals, custom_routes, recruitment, performance, documents, offboarding, tasks, reports, portal, flexible, automation, integrations, payroll_extra, expenses, discipline, training, benefits, access, security, mfa, organizations, leave_policy, leave_types, worktime, attendance_requests, inbox, escalation, personnel_changes, grades, planning, costing, accounting, financial_close, payslips, banking, social_insurance
    import migrations, employer_costs, enterprise_security, backup_jobs, sso, integration_hub, privacy, ui_workspace, saas
    import work_sites, hospitals, payroll_final, notify_channels, statutory_exports, employee_details, permissions, activation, problem_reports, idempotency
    with connect(path) as c:
        c.execute('PRAGMA journal_mode=WAL')
        cols=[r[1] for r in c.execute('PRAGMA table_info(security_sessions)')] if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='security_sessions'").fetchone() else []
        c.executescript(SCHEMA+workforce.SCHEMA+assets.SCHEMA+scheduling.SCHEMA+loans.SCHEMA+structure.SCHEMA+approvals.SCHEMA+custom_routes.SCHEMA+recruitment.SCHEMA+performance.SCHEMA+documents.SCHEMA+offboarding.SCHEMA+tasks.SCHEMA+reports.SCHEMA+portal.SCHEMA+flexible.SCHEMA+automation.SCHEMA+integrations.SCHEMA+payroll_extra.SCHEMA+expenses.SCHEMA+discipline.SCHEMA+training.SCHEMA+benefits.SCHEMA+access.SCHEMA+security.SCHEMA+mfa.SCHEMA+organizations.SCHEMA+leave_policy.SCHEMA+leave_types.SCHEMA+worktime.SCHEMA+attendance_requests.SCHEMA+inbox.SCHEMA+escalation.SCHEMA+personnel_changes.SCHEMA+grades.SCHEMA+planning.SCHEMA+costing.SCHEMA+accounting.SCHEMA+financial_close.SCHEMA+payslips.SCHEMA+banking.SCHEMA+social_insurance.SCHEMA+employer_costs.SCHEMA+enterprise_security.SCHEMA+backup_jobs.SCHEMA+sso.SCHEMA+integration_hub.SCHEMA+privacy.SCHEMA+ui_workspace.SCHEMA+saas.SCHEMA+work_sites.SCHEMA+hospitals.SCHEMA+payroll_final.SCHEMA+notify_channels.SCHEMA+statutory_exports.SCHEMA+employee_details.SCHEMA+permissions.SCHEMA+activation.SCHEMA+problem_reports.SCHEMA+idempotency.SCHEMA+migrations.SCHEMA)
        ucols=[r[1] for r in c.execute('PRAGMA table_info(users)')]
        if ucols and 'must_change_password' not in ucols:
            c.execute('ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0')
        if ucols and 'system_role' not in ucols:
            c.execute('ALTER TABLE users ADD COLUMN system_role TEXT')
        for table in ('requests','loans','salary_certificates'):
            existing=[r[1] for r in c.execute(f'PRAGMA table_info({table})')]
            if existing and 'decision_note' not in existing:
                c.execute(f"ALTER TABLE {table} ADD COLUMN decision_note TEXT NOT NULL DEFAULT ''")
        dcols=[r[1] for r in c.execute('PRAGMA table_info(documents)')]
        if dcols and 'mime' not in dcols:
            # Employee documents gained image types; pre-existing rows
            # were PDF-only, which is exactly the column default.
            c.execute("ALTER TABLE documents ADD COLUMN mime TEXT NOT NULL DEFAULT 'application/pdf'")
        for table,column in (('attendance','site'),('attendance_imports','device')):
            existing=[r[1] for r in c.execute(f'PRAGMA table_info({table})')]
            if existing and column not in existing:
                c.execute(f'ALTER TABLE {table} ADD COLUMN {column} INTEGER')
        if cols and 'last_seen' not in cols:
            c.execute('ALTER TABLE security_sessions ADD COLUMN last_seen INTEGER NOT NULL DEFAULT 0')
            c.execute('UPDATE security_sessions SET last_seen=created WHERE last_seen=0')

def password_hash(password):
    if not isinstance(password,str) or not 12<=len(password)<=1024:raise Error('كلمة المرور من 12 إلى 1024 حرفًا')
    from argon2 import PasswordHasher
    return PasswordHasher(time_cost=3,memory_cost=65536,parallelism=1).hash(password)

def activation_code_hash(code):
    # Narrow exception: 6-character per-account activation code, always
    # paired with must_change_password=1 and login rate limiting.
    if not isinstance(code,str) or not re.fullmatch(r'[A-Z2-9]{6}',code):raise Error('رمز التفعيل: 6 أحرف/أرقام كما وصلك تمامًا',field='code')
    from argon2 import PasswordHasher
    return PasswordHasher(time_cost=3,memory_cost=65536,parallelism=1).hash(code)

def temporary_password_hash(password):
    # Narrow exception: first-login temporary password = 10-digit identity,
    # always paired with must_change_password=1 and the forced-change gate.
    if not isinstance(password,str) or not re.fullmatch(r'[0-9]{10}',password):raise Error('كلمة المرور المؤقتة: 10 أرقام كما وصلك تمامًا',field='password')
    from argon2 import PasswordHasher
    return PasswordHasher(time_cost=3,memory_cost=65536,parallelism=1).hash(password)

def verify(password,encoded):
    if not isinstance(password,str) or not isinstance(encoded,str):return False
    if encoded.startswith('$argon2id$'):
        from argon2 import PasswordHasher
        from argon2.exceptions import VerificationError,InvalidHashError
        try:return PasswordHasher().verify(encoded,password)
        except (VerificationError,InvalidHashError):return False
    try:
        salt,digest=encoded.split(':');return hmac.compare_digest(digest,hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex())
    except (ValueError,TypeError):return False


def bootstrap(path,username,password):
    initialize(path)
    with connect(path) as c:
        set_context(c,system=True)
        c.execute('BEGIN IMMEDIATE')
        if c.execute('SELECT 1 FROM users LIMIT 1').fetchone():raise Error('تم إعداد النظام مسبقًا')
        org=c.execute('INSERT INTO organizations(name) VALUES (?)',('منشأة تجريبية',)).lastrowid
        c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(org,username,password_hash(password),'admin'))

def audit(c,u,event,details):
    import enterprise_security
    enterprise_security.record(c,u,event,details)
def require(u,*roles):
    if u['role'] in roles:return
    # HR manager (base hr) also holds full payroll/finance authority.
    try:explicit=u['system_role']
    except (KeyError,IndexError,TypeError):explicit=None
    if explicit=='hr_manager' and 'finance' in roles:return
    raise Error('الصلاحية: دورك الحالي لا يسمح بهذا الإجراء')

def employees(c,u):
    if u['role']=='employee':return [dict(r) for r in c.execute('SELECT id,number,name,department,active FROM employees WHERE org=? AND id=?',(u['org'],u['employee']))]
    cols='id,number,name,department,active,base,allowance' if u['role'] in ('admin','finance') or ('system_role' in u.keys() and u['system_role']=='hr_manager') else 'id,number,name,department,active'
    return [dict(r) for r in c.execute(f'SELECT {cols} FROM employees WHERE org=? ORDER BY id',(u['org'],))]

def date_value(value,field=None,label='التاريخ'):
    import validation
    return validation.date_value(value,field=field,name=label)
def time_value(value,field=None,label='الوقت'):
    import validation
    return validation.time_value(value,field=field,name=label)
def riyals_to_halalas(value,field=None,label='المبلغ',maximum=100_000_000):
    """UI amounts are riyals; storage is halalas. Named field errors."""
    from decimal import Decimal, InvalidOperation
    if value is None or (isinstance(value,str) and not value.strip()):
        raise Error(f'{label}: حقل مطلوب — أدخل المبلغ بالريال',field=field)
    if isinstance(value,bool):
        raise Error(f'{label}: أدخل مبلغًا صحيحًا بالريال',field=field)
    try:
        amount=Decimal(normalize_digits(str(value)).strip().replace(',',''))
    except InvalidOperation:
        raise Error(f'{label}: أدخل مبلغًا صحيحًا بالريال',field=field)
    if not amount.is_finite() or amount<0:
        raise Error(f'{label}: لا يقبل مبلغًا سالبًا',field=field)
    if amount>maximum:
        raise Error(f'{label}: الحد الأقصى {maximum:,} ريال',field=field)
    halalas=(amount*100).quantize(Decimal('1'))
    if amount*100!=halalas:
        raise Error(f'{label}: بدقة هللة واحدة كحد أقصى (خانتان عشريتان)',field=field)
    return int(halalas)
def nonnegative(v,field=None,label='القيمة الرقمية'):
    v=integer_value(v,field=field,label=label)
    if v<0:raise Error(f'{label}: لا يقبل رقمًا سالبًا',field=field)
    if v>10000000000:raise Error(f'{label}: الحد الأقصى 10,000,000,000',field=field)
    return v

def add_employee(c,u,d):
    import validation
    require(u,'admin');d=validation.payload(d)
    import saas;saas.check_limit(c,u,'employees')
    number=str(d.get('number') or '').strip()
    if not number:
        rows=c.execute('SELECT number FROM employees WHERE org=?',(u['org'],)).fetchall()
        seq=max([int(m.group(1)) for r in rows if (m:=__import__('re').search(r'(\d+)$',str(r[0])))]+[0])+1
        number=f'{seq:04d}'
    fields=[number]+[validation.text(d,k,limit=150) for k in ('name','department')]
    e=c.execute('INSERT INTO employees(org,number,name,department,base,allowance) VALUES (?,?,?,?,?,?)',(u['org'],*fields,nonnegative(d.get('base'),field='base',label='الراتب الأساسي'),nonnegative(d.get('allowance',0),field='allowance',label='البدلات'))).lastrowid
    import organizations
    c.execute('INSERT INTO balances VALUES (?,?,?)',(u['org'],e,validation.integer(d,'balance',maximum=365,required=False,default=organizations.settings(c,u)['opening_balance'])));audit(c,u,'employee.created',{'id':e});return e

def add_user(c,u,d):
    import validation
    require(u,'admin');d=validation.payload(d)
    import saas;saas.check_limit(c,u,'users')
    import role_scope
    role=validation.choice(d,'role',role_scope.SYSTEM_ROLES)
    employee=validation.identifier(d,'employee',required=False)
    if role in ('employee','supervisor','manager') and not employee:raise Error('الموظف: هذا الدور يتطلب ربط الحساب بموظف — اختر الموظف',field='employee')
    if employee is not None and not c.execute('SELECT 1 FROM employees WHERE org=? AND id=? AND active=1',(u['org'],employee)).fetchone():raise Error('الموظف المرتبط غير نشط أو خارج المنشأة')
    name=validation.text(d,'username',limit=100)
    identity=''
    if employee is not None:
        import activation;identity=activation.identity_of(c,u['org'],employee)
    if identity:name=identity
    i=c.execute('INSERT INTO users(org,username,password,role,employee,must_change_password,system_role) VALUES (?,?,?,?,?,1,?)',(u['org'],name,password_hash(validation.password(d)),role_scope.BASE_ROLE[role],employee,role if role!='employee' else None)).lastrowid;audit(c,u,'user.created',{'id':i,'role':role})
    if identity:
        import activation;activation.issue(c,u,c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone())
    return i

def leave(c,u,d):
    import approvals
    with approvals.atomic(c):
        i=_create_leave(c,u,d);approvals.create(c,u,'leave',i,u['employee'] if u['role']=='employee' else d['employee']);return i

def _create_leave(c,u,d):
    import validation
    require(u,'admin','hr','employee');d=validation.payload(d)
    eid=u['employee'] if u['role']=='employee' else validation.identifier(d,'employee')
    start=validation.date(d,'start');end=validation.date(d,'end')
    import leave_policy
    days=leave_policy.charge(c,u,start,end)
    if not c.execute('SELECT 1 FROM employees WHERE org=? AND id=? AND active=1',(u['org'],eid)).fetchone():raise Error('الموظف غير موجود')
    if c.execute("SELECT 1 FROM requests WHERE org=? AND employee=? AND status!='rejected' AND start<=? AND end>=?",(u['org'],eid,end.isoformat(),start.isoformat())).fetchone():raise Error('تواريخ الإجازة: يوجد طلب إجازة متداخل مع هذه التواريخ — غيّر تاريخي البداية والنهاية',field='start')
    import leave_types
    p=leave_types.prepare(c,u,eid,d.get('type_code','annual'),start,end,days)
    i=c.execute('INSERT INTO requests(org,employee,start,end,days,note) VALUES (?,?,?,?,?,?)',(u['org'],eid,start.isoformat(),end.isoformat(),days,validation.text(d,'note',limit=500,required=False))).lastrowid;leave_types.record(c,u,i,p,start.year);audit(c,u,'leave.created',{'id':i});return i

def decide(c,u,d):
    import approvals
    approvals.guard(c,u,'leave',d['id']);return _decide_leave(c,u,d)

def _decide_leave(c,u,d):
    import validation
    require(u,'admin','hr');d=validation.payload(d)
    status=validation.choice(d,'status',('approved','rejected'));rid=validation.identifier(d)
    note=validation.text(d,'note',limit=500,required=False)
    if status=='rejected' and not note:raise Error('سبب الرفض إلزامي: حدد سبب رفض طلب الإجازة في حقل note')
    r=c.execute("SELECT * FROM requests WHERE org=? AND id=? AND status='pending'",(u['org'],rid)).fetchone()
    if not r:raise Error('الطلب غير متاح')
    if u['employee']==r['employee']:raise Error('لا يمكن اعتماد طلبك الشخصي')
    if status=='approved' and not c.execute('SELECT 1 FROM leave_type_requests WHERE org=? AND request_id=?',(u['org'],r['id'])).fetchone() and c.execute('UPDATE balances SET days=days-? WHERE org=? AND employee=? AND days>=?',(r['days'],u['org'],r['employee'],r['days'])).rowcount!=1:raise Error('الرصيد غير كافٍ')
    c.execute('UPDATE requests SET status=?,decision_note=? WHERE org=? AND id=?',(status,note,u['org'],r['id']));audit(c,u,'leave.'+status,{'id':r['id'],'note':note});return r['id']

def draft(c,u,d):
    import validation
    require(u,'finance','admin');p=validation.period(validation.payload(d))
    if c.execute('SELECT 1 FROM payroll WHERE org=? AND period=?',(u['org'],p)).fetchone():
        raise Error('شهر المسير: يوجد مسير لهذا الشهر بالفعل؛ افتحه من قائمة «المسيرات وحالتها» وتابع خطوته التالية بدل إنشاء مسير جديد',field='period')
    if not c.execute('SELECT 1 FROM employees WHERE org=? AND active=1',(u['org'],)).fetchone():
        raise Error('لا يوجد موظفون نشطون لإنشاء مسير لهم؛ أضف موظفًا نشطًا أولًا',field='period')
    import loans, payroll_extra, personnel_changes, costing, social_insurance, employer_costs, payroll_final
    c.execute('SAVEPOINT payroll_draft')
    try:
        personnel_changes.payroll_guard(c,u,p)
        i=c.execute('INSERT INTO payroll(org,period,created_by) VALUES (?,?,?)',(u['org'],p,u['id'])).lastrowid
        c.execute('INSERT INTO payroll_lines(org,run,employee,base,allowance,net) SELECT org,?,id,base,allowance,base+allowance FROM employees WHERE org=? AND active=1',(i,u['org']))
        personnel_changes.historical_salary(c,u,i,p)
        # Fixed pay (base + fixed allowances) before one-off adjustments;
        # the absence daily rate must not include bonuses/overtime (W3).
        fixed={r['employee']:(r['base'],r['allowance']) for r in c.execute(
            'SELECT employee,base,allowance FROM payroll_lines WHERE org=? AND run=?',
            (u['org'],i))}
        payroll_extra.apply(c,u,i,p)
        loans.propose(c,u,i,p)
        payroll_final.apply_absence(c,u,i,p,fixed=fixed)
        social_insurance.freeze(c,u,i,p)
        costing.freeze(c,u,i,p)
        employer_costs.freeze(c,u,i)
        audit(c,u,'payroll.draft',{'id':i})
    except Exception:
        c.execute('ROLLBACK TO payroll_draft');c.execute('RELEASE payroll_draft');raise
    c.execute('RELEASE payroll_draft');return i

def review(c,u,d):
    # This foundation does not authorize payment or statutory payroll finalization.
    import validation
    require(u,'finance','admin');rid=validation.identifier(validation.payload(d))
    r=c.execute("SELECT * FROM payroll WHERE org=? AND id=? AND status='draft'",(u['org'],rid)).fetchone()
    if not r or r['created_by']==u['id']:raise Error('تتطلب المراجعة مستخدمًا آخر')
    c.execute("UPDATE payroll SET status='reviewed',reviewed_by=? WHERE org=? AND id=?",(u['id'],u['org'],rid));audit(c,u,'payroll.reviewed',{'id':rid});return rid

STATE_SECTIONS=('people','time','payroll','work','talent','ops','admin')

def _core_snapshot(c,u):
    org=u['org'];own=' AND r.employee=?' if u['role']=='employee' else '';args=(org,u['employee']) if own else (org,)
    # Bounded state payload (scale review): latest 5000 leave requests
    # (same ceiling as dataset export) and latest 120 payroll periods.
    # Shape/order unchanged; older history stays reachable through the
    # paginated dataset API, which queries SQL directly. The employee
    # directory is deliberately uncapped: it is the picker contract at
    # the 1600-employee scale and list APIs paginate separately.
    req=[dict(r) for r in c.execute("SELECT r.id,r.org,r.employee,r.start,r.end,r.days,r.status,r.note,r.decision_note,e.name,COALESCE(t.code,'annual') AS type_code,COALESCE(t.name,'سنوية') AS type_name FROM requests r JOIN employees e ON e.id=r.employee AND e.org=r.org LEFT JOIN leave_type_requests t ON t.org=r.org AND t.request_id=r.id WHERE r.org=?"+own+' ORDER BY r.id DESC LIMIT 5000',args)] if u['role']!='finance' else []
    payroll=[dict(r) for r in c.execute('SELECT p.id,p.period,p.status,COUNT(l.employee) AS employees,COALESCE(SUM(l.net),0) AS net FROM payroll p LEFT JOIN payroll_lines l ON l.run=p.id AND l.org=p.org WHERE p.org=? GROUP BY p.id ORDER BY p.period DESC LIMIT 120',(org,))] if u['role'] in ('admin','finance') else []
    return {'role':u['role'],'employees':employees(c,u),'requests':req,'payroll':payroll}

def _section_producers(c,u):
    import workforce, assets, scheduling, loans, structure, approvals, recruitment, performance, documents, offboarding, tasks, reports, portal, flexible, automation, integrations, payroll_extra, expenses, discipline, training, benefits, access, security, leave_policy, leave_types, worktime, attendance_requests, inbox, escalation, personnel_changes, grades, planning, costing, accounting, financial_close, payslips, banking, social_insurance, employer_costs, work_sites, payroll_final, notify_channels, statutory_exports, problem_reports
    return {
      'people':lambda:{'residency_alerts':__import__('employee_details').residency_alerts(c,u),**_core_snapshot(c,u),**workforce.snapshot(c,u),**structure.snapshot(c,u),**personnel_changes.snapshot(c,u),**grades.snapshot(c,u),**work_sites.snapshot(c,u),**__import__('hospitals').snapshot(c,u)},
      'time':lambda:{'routed_requests':approvals.routed_requests(c,u),**scheduling.snapshot(c,u),**worktime.snapshot(c,u),**attendance_requests.snapshot(c,u),**leave_policy.snapshot(c,u),**leave_types.snapshot(c,u)},
      'payroll':lambda:{'routed_requests':approvals.routed_requests(c,u),**loans.snapshot(c,u),**payroll_extra.snapshot(c,u),**payslips.snapshot(c,u),**banking.snapshot(c,u),**social_insurance.snapshot(c,u),**employer_costs.snapshot(c,u),**costing.snapshot(c,u),**accounting.snapshot(c,u),**financial_close.snapshot(c,u),**payroll_final.snapshot(c,u),**statutory_exports.snapshot(c,u)},
      'work':lambda:{'residency_alerts':__import__('employee_details').residency_alerts(c,u),**approvals.snapshot(c,u),**flexible.snapshot(c,u),**tasks.snapshot(c,u),**inbox.snapshot(c,u),**automation.snapshot(c,u),**escalation.snapshot(c,u),**portal.snapshot(c,u)},
      'talent':lambda:{**recruitment.snapshot(c,u),**performance.snapshot(c,u),**training.snapshot(c,u),**discipline.snapshot(c,u),**benefits.snapshot(c,u),**offboarding.snapshot(c,u),**planning.snapshot(c,u)},
      'ops':lambda:{**assets.snapshot(c,u),**documents.snapshot(c,u),**expenses.snapshot(c,u),**integrations.snapshot(c,u),**reports.preferences(c,u),**notify_channels.snapshot(c,u)},
      'admin':lambda:{**access.admin_snapshot(c,u),**security.snapshot(c,u),**problem_reports.snapshot(c,u),**__import__('saas').snapshot(c,u)},
    }

def _producer_user(c,u,section=None,_persona=None,_grants=None):
    # Supervisor/manager producers must see team rows; run them widened
    # and let role_scope.filter_state cut everything outside the subtree.
    # persona/grants are computed once per snapshot by the caller:
    # recomputing them per section multiplied bootstrap queries.
    import role_scope
    persona=_persona if _persona is not None else role_scope.persona(c,u)
    if persona=='hr_manager' and section=='payroll':
        proxy=dict(u);proxy['role']='finance';return proxy
    if persona in ('supervisor','manager'):
        proxy=dict(u);proxy['role']='hr';return proxy
    if _grants is None:
        import permissions
        _grants=permissions.grants_for(c,u)
    grants=_grants
    if grants and u['role']=='employee':
        proxy=dict(u)
        proxy['role']='finance' if any(
            p.startswith('payroll') or p=='adjustments.manage'
            for p in grants) else 'hr'
        return proxy
    return u

def _scoped_state(c,u,data,_persona=None,_grants=None):
    import role_scope
    data=role_scope.filter_state(c,u,data,_persona=_persona,_grants=_grants)
    if 'role' in data:data['role']=u['role']
    return data

def _persona_grants(c,u):
    import permissions, role_scope
    return role_scope.persona(c,u),permissions.grants_for(c,u)

def snapshot_section(c,u,section):
    """One role-scoped state section; only its producers run (RC56 split)."""
    if section not in STATE_SECTIONS:raise Error('قسم البيانات: قسم غير معروف — حدّث الصفحة')
    import access, role_scope
    p=access.profile(c,u)
    if p:
        # Restricted profiles already receive a minimal projection.
        return restricted_section(c,u,p,section)
    persona,grants=_persona_grants(c,u)
    if section not in role_scope.allowed_sections(c,u,_persona=persona,_grants=grants):
        raise access.Denied('قسم البيانات خارج نطاق دورك')
    return _scoped_state(c,u,_section_producers(c,_producer_user(c,u,section,persona,grants))[section](),persona,grants)

def restricted_section(c,u,p,section):
    import access
    full=access.restricted_snapshot(c,u,p)
    if section=='people':return full
    return {'role':full['role'],'restricted_access':full['restricted_access']}

def snapshot(c,u):
    # Backwards-compatible full state; new clients use /api/state/<section>.
    import access
    p=access.profile(c,u)
    if p:return access.restricted_snapshot(c,u,p)
    import role_scope
    persona,grants=_persona_grants(c,u)
    allowed=role_scope.allowed_sections(c,u,_persona=persona,_grants=grants)
    result={}
    for section in STATE_SECTIONS:
        if section in allowed:
            result.update(_section_producers(
                c,_producer_user(c,u,section,persona,grants))[section]())
    return _scoped_state(c,u,result,persona,grants)

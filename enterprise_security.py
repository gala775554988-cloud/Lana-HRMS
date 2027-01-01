"""Tenant-bound sensitive fields and verifiable, keyed audit chains."""
import base64, hashlib, hmac, json, os
import core, workforce, data_crypto
SCHEMA='''
CREATE TABLE IF NOT EXISTS account_controls(user_id INTEGER PRIMARY KEY REFERENCES users(id),org INTEGER NOT NULL REFERENCES organizations(id),disabled INTEGER NOT NULL CHECK(disabled IN (0,1)),changed_by INTEGER NOT NULL REFERENCES users(id),reason TEXT NOT NULL,changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS private_employee_fields(org INTEGER NOT NULL,employee INTEGER NOT NULL,kind TEXT NOT NULL,cipher BLOB NOT NULL,updated_by INTEGER NOT NULL REFERENCES users(id),PRIMARY KEY(org,employee,kind),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS audit_proofs(audit_id INTEGER PRIMARY KEY REFERENCES audit(id),org INTEGER NOT NULL REFERENCES organizations(id),key_id TEXT NOT NULL,previous TEXT NOT NULL,digest TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS audit_proofs_org_id ON audit_proofs(org,audit_id);
'''
FIELDS=('national_id','residency_id','passport','nationality')
def audit_keys():
    try:
        keys={k:base64.b64decode(v,validate=True) for k,v in json.loads(os.environ['MADAR_AUDIT_KEYS']).items()};active=os.environ['MADAR_AUDIT_ACTIVE_KEY']
        if active not in keys or any(len(v)<32 for v in keys.values()):raise ValueError()
        return active,keys
    except (KeyError,ValueError,TypeError):raise core.Error('مفاتيح تدقيق العمليات: إعداد خادم غير مكتمل — راجع مسؤول النظام')
def payload(row,previous):return json.dumps([row[k] for k in ('id','org','actor','event','details','at')]+[previous],ensure_ascii=False,separators=(',',':')).encode()
def record(c,u,event,details):
    enabled=bool(os.environ.get('MADAR_AUDIT_KEYS'))
    if enabled and hasattr(c,'raw'):c.raw.execute('SELECT pg_advisory_xact_lock(%s,%s)',(42853,int(u['org'])))
    i=c.execute('INSERT INTO audit(org,actor,event,details) VALUES (?,?,?,?)',(u['org'],u['id'],event,json.dumps(details,ensure_ascii=False))).lastrowid
    if not enabled:
        if os.environ.get('MADAR_ENV')=='production':audit_keys()
        return
    active,keys=audit_keys();row=c.execute('SELECT * FROM audit WHERE id=?',(i,)).fetchone()
    prior=c.execute('SELECT digest FROM audit_proofs WHERE org=? ORDER BY audit_id DESC LIMIT 1',(u['org'],)).fetchone();previous=prior[0] if prior else '0'*64
    digest=hmac.new(keys[active],payload(row,previous),hashlib.sha256).hexdigest()
    c.execute('INSERT INTO audit_proofs VALUES (?,?,?,?,?)',(i,u['org'],active,previous,digest))
def verify_audit(c,org):
    total=c.execute('SELECT count(*) FROM audit WHERE org=?',(org,)).fetchone()[0]
    if not os.environ.get('MADAR_AUDIT_KEYS'):return {'enabled':False,'valid':False,'verified':0,'unsealed':total}
    _,keys=audit_keys();previous='0'*64;count=0;valid=True;last=0
    unsealed=c.execute('SELECT count(*) FROM audit a LEFT JOIN audit_proofs p ON p.org=a.org AND p.audit_id=a.id WHERE a.org=? AND p.audit_id IS NULL',(org,)).fetchone()[0]
    proof_count=c.execute('SELECT count(*) FROM audit_proofs WHERE org=?',(org,)).fetchone()[0]
    while valid:
        rows=c.execute('SELECT a.*,p.key_id AS proof_key,p.previous AS proof_previous,p.digest AS proof_digest FROM audit a LEFT JOIN audit_proofs p ON p.org=a.org AND p.audit_id=a.id WHERE a.org=? AND a.id>? ORDER BY a.id LIMIT 500',(org,last)).fetchall()
        if not rows:break
        for row in rows:
            key=keys.get(row['proof_key']);digest=row['proof_digest']
            if not key or row['proof_previous']!=previous or not isinstance(digest,str) or not hmac.compare_digest(digest,hmac.new(key,payload(row,previous),hashlib.sha256).hexdigest()):valid=False;break
            previous=digest;count+=1;last=row['id']
    return {'enabled':True,'valid':valid and count==total==proof_count,'verified':count,'unsealed':unsealed,'head':previous}
def private_set(c,u,d):
    core.require(u,'admin','hr');e=workforce.employee(c,u,d['employee'],True);kind=d.get('kind');value=d.get('value')
    if kind not in FIELDS or not isinstance(value,str) or not 1<=len(value.strip())<=120:raise core.Error('الحقل الحساس وقيمته: اختر حقلًا معروفًا وقيمة من 1 إلى 120 حرفًا',field='kind')
    blob=data_crypto.seal(value.strip().encode(),f'private/{u["org"]}/{e["id"]}/{kind}',required=True)
    c.execute('INSERT INTO private_employee_fields VALUES (?,?,?,?,?) ON CONFLICT(org,employee,kind) DO UPDATE SET cipher=excluded.cipher,updated_by=excluded.updated_by',(u['org'],e['id'],kind,blob,u['id']))
    core.audit(c,u,'private_field.updated',{'employee':e['id'],'kind':kind});return e['id']
def private_read(c,u,d):
    core.require(u,'admin','hr','employee');eid=u['employee'] if u['role']=='employee' else d['employee'];workforce.employee(c,u,eid)
    kind=d.get('kind')
    if kind not in FIELDS:raise core.Error('الحقل الحساس: اختر حقلًا معروفًا من القائمة',field='kind')
    row=c.execute('SELECT cipher FROM private_employee_fields WHERE org=? AND employee=? AND kind=?',(u['org'],eid,kind)).fetchone()
    if not row:raise core.Error('لا توجد قيمة محفوظة')
    value=data_crypto.open_envelope(row[0],f'private/{u["org"]}/{eid}/{kind}',required=True).decode()
    core.audit(c,u,'private_field.accessed',{'employee':eid,'kind':kind});return {'kind':kind,'value':value}

def account_status(c,u,d):
    import mfa
    core.require(u,'admin');mfa.password(u,d)
    if not mfa.verify_factor(c,u,d.get('code')):raise core.Error('رمز المصادقة: أدخل الرمز الحالي من تطبيق المصادقة',field='code')
    target=d.get('user');disabled=d.get('disabled');reason=d.get('reason')
    if type(target) is not int or target==u['id'] or type(disabled) is not bool or not isinstance(reason,str) or not 1<=len(reason.strip())<=300:raise core.Error('اختر حسابًا آخر وسببًا صالحًا')
    if not c.execute('SELECT 1 FROM users WHERE org=? AND id=?',(u['org'],target)).fetchone():raise core.Error('الحساب غير متاح')
    c.execute('INSERT INTO account_controls(user_id,org,disabled,changed_by,reason) VALUES (?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET disabled=excluded.disabled,changed_by=excluded.changed_by,reason=excluded.reason,changed_at=CURRENT_TIMESTAMP',(target,u['org'],int(disabled),u['id'],reason.strip()))
    if disabled:c.execute('DELETE FROM sessions WHERE user_id=?',(target,))
    core.audit(c,u,'security.account_disabled' if disabled else 'security.account_enabled',{'user':target});return target

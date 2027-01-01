"""TOTP (mandatory for every role, owner request 2026-12-23) with encrypted secrets, replay protection and single-use recovery codes."""
import base64, hashlib, hmac, os, re, secrets, struct, time
from urllib.parse import quote
import core
SCHEMA='''
CREATE TABLE IF NOT EXISTS mfa_accounts(user_id INTEGER PRIMARY KEY REFERENCES users(id),secret TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 0,last_step INTEGER NOT NULL DEFAULT -1,pending_until INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS mfa_recovery(user_id INTEGER NOT NULL REFERENCES users(id),digest TEXT NOT NULL,PRIMARY KEY(user_id,digest));
'''

def cipher():
    try:
        from cryptography.fernet import Fernet
        return Fernet(os.environ['MADAR_MFA_KEY'].encode())
    except (ImportError,KeyError,ValueError):raise core.Error('مفتاح حماية المصادقة غير مهيأ على الخادم')

def get(c,u):return c.execute('SELECT * FROM mfa_accounts WHERE user_id=?',(u['id'],)).fetchone()
ALL_ROLES=frozenset({'employee','supervisor','manager','hr','hr_manager',
                     'finance','payroll','admin'})
SENSITIVE_ROLES=ALL_ROLES  # legacy alias; MFA is now mandatory for all
def required(c,u):
    # Every role must enrol (employee .. admin, no exceptions); the server
    # restricts such sessions to the enrolment endpoints until MFA is
    # enabled, so existing users are never locked out: password login
    # still works, data access waits for enrolment.
    if os.environ.get('MADAR_MFA_ENFORCEMENT','on')=='off':return False
    r=get(c,u);return not (r and r['enabled'])
def status(c,u):
    import security
    r=get(c,u);return {'enabled':bool(r and r['enabled']),'required':required(c,u),'must_change_password':bool(u['must_change_password']) if 'must_change_password' in u.keys() else False,'recovery_remaining':c.execute('SELECT count(*) FROM mfa_recovery WHERE user_id=?',(u['id'],)).fetchone()[0],'sessions':security.own_sessions(c,u)}
def password(u,d):
    p=d.get('password')
    if not isinstance(p,str) or len(p)>1024 or not core.verify(p,u['password']):raise core.Error('كلمة المرور الحالية: غير صحيحة',field='password')
def totp(secret,step):
    b=hmac.new(base64.b32decode(secret),struct.pack('>Q',step),hashlib.sha1).digest();i=b[-1]&15;return str((int.from_bytes(b[i:i+4],'big')&0x7fffffff)%1000000).zfill(6)
_DIGITS=str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹','01234567890123456789')
def normalize_code(code):
    """Accept codes as users actually type them: Arabic-Indic digits,
    spaces/dashes from authenticator grouping, surrounding whitespace."""
    if not isinstance(code,str):return ''
    return re.sub(r'[\s\-]+','',code.translate(_DIGITS)).strip()
def match(r,code,now):
    code=normalize_code(code)
    if not re.fullmatch('[0-9]{6}',code):return None
    from cryptography.fernet import InvalidToken
    try:secret=cipher().decrypt(r['secret'].encode()).decode()
    except InvalidToken:raise core.Error('تعذر فك مفتاح المصادقة؛ راجع مسؤول النظام')
    step=now//30
    for n in (step,step-1,step+1):
        if n>=0 and n>r['last_step'] and hmac.compare_digest(totp(secret,n),code):return n
    return None

def digest(code):return hashlib.sha256(code.encode()).hexdigest()
def verify_factor(c,u,code,now=None):
    r=get(c,u)
    if not r or not r['enabled']:return True
    if not isinstance(code,str) or len(code)>80:return False
    n=match(r,code,int(time.time()) if now is None else now)
    if n is not None:
        c.execute('UPDATE mfa_accounts SET last_step=? WHERE user_id=?',(n,u['id']));return True
    return c.execute('DELETE FROM mfa_recovery WHERE user_id=? AND digest=?',(u['id'],digest(normalize_code(code).lower()))).rowcount==1

def start(c,u,d):
    password(u,d);r=get(c,u)
    if r and r['enabled']:raise core.Error('المصادقة مفعلة بالفعل')
    secret=base64.b32encode(secrets.token_bytes(20)).decode();enc=cipher().encrypt(secret.encode()).decode()
    c.execute('INSERT INTO mfa_accounts VALUES (?,?,0,-1,?) ON CONFLICT(user_id) DO UPDATE SET secret=excluded.secret,last_step=-1,pending_until=excluded.pending_until',(u['id'],enc,int(time.time())+600))
    uri='otpauth://totp/'+quote('لانا HR:'+u['username'],safe='')+'?secret='+secret+'&issuer='+quote('لانا HR',safe='')+'&algorithm=SHA1&digits=6&period=30'
    try:
        import segno
        qr=segno.make(uri,error='m').svg_data_uri(scale=6,border=2)
    except Exception:
        qr=''
    return {'secret':secret,'uri':uri,'qr':qr}

def revoke_others(c,u):
    if 'session_id' in u.keys():c.execute('DELETE FROM sessions WHERE user_id=? AND token NOT IN (SELECT token FROM security_sessions WHERE public_id=?)',(u['id'],u['session_id']))
    else:c.execute('DELETE FROM sessions WHERE user_id=?',(u['id'],))
def issue_codes(c,u):
    c.execute('DELETE FROM mfa_recovery WHERE user_id=?',(u['id'],));codes=[secrets.token_hex(16) for _ in range(8)]
    c.executemany('INSERT INTO mfa_recovery VALUES (?,?)',[(u['id'],digest(x)) for x in codes]);return codes

def confirm(c,u,d):
    password(u,d);r=get(c,u);now=int(time.time())
    if not r or r['enabled'] or r['pending_until']<=now:raise core.Error('ابدأ إعداد المصادقة مجددًا')
    n=match(r,d.get('code'),now)
    if n is None:raise core.Error('رمز المصادقة: أدخل الرمز الحالي من تطبيق المصادقة',field='code')
    c.execute('UPDATE mfa_accounts SET enabled=1,last_step=?,pending_until=0 WHERE user_id=?',(n,u['id']));codes=issue_codes(c,u);revoke_others(c,u);core.audit(c,u,'security.mfa_enabled',{});return {'codes':codes}

def change_password(c,u,d):
    password(u,d);p=d.get('new_password')
    if not isinstance(p,str) or not 12<=len(p)<=1024:raise core.Error('كلمة المرور الجديدة من 12 إلى 1024 حرفًا')
    if core.verify(p,u['password']):raise core.Error('كلمة المرور الجديدة يجب أن تختلف عن الحالية')
    if not verify_factor(c,u,d.get('code')):raise core.Error('رمز المصادقة: أدخل الرمز الحالي من تطبيق المصادقة',field='code')
    forced=bool(u['must_change_password']) if 'must_change_password' in u.keys() else False
    c.execute('UPDATE users SET password=?,must_change_password=0 WHERE id=?',(core.password_hash(p),u['id']));revoke_others(c,u)
    import activation;activation.mark_used(c,u)
    core.audit(c,u,'security.password_changed',{'forced':forced});return True

def regenerate(c,u,d):
    password(u,d);r=get(c,u)
    if not r or not r['enabled'] or not verify_factor(c,u,d.get('code')):raise core.Error('رمز المصادقة: أدخل الرمز الحالي من تطبيق المصادقة',field='code')
    codes=issue_codes(c,u);revoke_others(c,u);core.audit(c,u,'security.recovery_rotated',{});return {'codes':codes}

def disable(c,u,d):
    if os.environ.get('MADAR_MFA_ENFORCEMENT','on')!='off':raise core.Error('المصادقة الثنائية إلزامية للجميع ولا يمكن تعطيلها')
    password(u,d);r=get(c,u)
    if not r or not r['enabled'] or not verify_factor(c,u,d.get('code')):raise core.Error('رمز المصادقة: أدخل الرمز الحالي من تطبيق المصادقة',field='code')
    c.execute('DELETE FROM mfa_recovery WHERE user_id=?',(u['id'],));c.execute('DELETE FROM mfa_accounts WHERE user_id=?',(u['id'],));revoke_others(c,u);core.audit(c,u,'security.mfa_disabled',{});return True

def operator_reset(c,username,p):
    if not isinstance(p,str) or not 12<=len(p)<=1024:raise core.Error('كلمة المرور: من 12 إلى 1024 حرفًا',field='password')
    u=c.execute('SELECT * FROM users WHERE username=?',(username,)).fetchone()
    if not u:raise core.Error('الحساب غير موجود')
    c.execute('UPDATE users SET password=?,must_change_password=1 WHERE id=?',(core.password_hash(p),u['id']));c.execute('DELETE FROM sessions WHERE user_id=?',(u['id'],));core.audit(c,u,'security.operator_password_reset',{'source':'local_cli'})

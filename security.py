"""Session administration, throttling and organization-scoped audit visibility."""
import hashlib, secrets, time, ipaddress, re, os
import core
SCHEMA='''
CREATE TABLE IF NOT EXISTS security_sessions(token TEXT PRIMARY KEY REFERENCES sessions(token) ON DELETE CASCADE, public_id TEXT NOT NULL UNIQUE, created INTEGER NOT NULL, last_seen INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS login_limits(bucket TEXT PRIMARY KEY, failures INTEGER NOT NULL, until INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS login_limits_until ON login_limits(until);
CREATE INDEX IF NOT EXISTS audit_org_id ON audit(org,id);
INSERT OR IGNORE INTO security_sessions SELECT token,lower(hex(randomblob(16))),max(0,expires-2592000),max(0,expires-2592000) FROM sessions;
'''
WINDOW=900
# «تذكّرني» افتراضيًا: جلسة مستمرة 30 يومًا تتجدد مع الاستخدام،
# وتُقفل إذا لم يُفتح النظام 7 أيام. الدخول الجديد يطلب MFA كما هو،
# والإجراءات الحساسة ما زالت تطلب إعادة تأكيد كلمة السر/الرمز.
ABSOLUTE_SECONDS=30*86400
# Hard ceiling from session creation: sliding renewal never extends a
# session past 90 days, after which a fresh login + MFA is required.
MAX_SESSION_SECONDS=90*86400
IDLE_SECONDS=7*86400
def idle_seconds():
    try:value=int(os.environ.get('MADAR_SESSION_IDLE_SECONDS',str(IDLE_SECONDS)))
    except ValueError:raise core.Error('مهلة خمول الجلسة: إعداد خادم غير صحيح — راجع مسؤول النظام')
    if not 300<=value<=IDLE_SECONDS:raise core.Error('مهلة خمول الجلسة بين 300 و604800 ثانية')
    return value
def idle_expired(last_seen,now):
    return now-int(last_seen or 0)>idle_seconds()

def buckets(username,ip):
    return [('ip:'+hashlib.sha256(ip.encode()).hexdigest(),30),('pair:'+hashlib.sha256((ip+'\0'+username).encode()).hexdigest(),5),('account:'+hashlib.sha256(username.encode()).hexdigest(),10)]

def proxy_networks(value):
    result=tuple(ipaddress.ip_network(x.strip(),strict=False) for x in value.split(',') if x.strip())
    if any(x.prefixlen==0 for x in result):raise ValueError('Trust specific proxy addresses, never all addresses')
    return result

def client_ip(peer,forwarded=None,trusted=()):
    origin=ipaddress.ip_address(peer)
    def is_trusted(value):return any(value in network for network in trusted)
    if not is_trusted(origin) or not isinstance(forwarded,str) or len(forwarded)>2048:return str(origin)
    values=forwarded.split(',')
    if not 1<=len(values)<=16:return str(origin)
    try:
        if any(not x.strip() or '%' in x for x in values):return str(origin)
        chain=[ipaddress.ip_address(x.strip()) for x in values]
    except ValueError:return str(origin)
    # Ignore an attacker-supplied prefix before the nearest untrusted hop.
    for address in reversed(chain):
        if not is_trusted(address):return str(address)
    return str(origin)

def blocked(c,username,ip,now):
    c.execute('DELETE FROM login_limits WHERE until<=?',(now,))
    return any(c.execute('SELECT 1 FROM login_limits WHERE bucket=? AND failures>=? AND until>?',(key,limit,now)).fetchone() for key,limit in buckets(username,ip))

def failed(c,username,ip,now,u=None):
    for key,_ in buckets(username,ip):
        c.execute('INSERT INTO login_limits VALUES (?,1,?) ON CONFLICT(bucket) DO UPDATE SET failures=login_limits.failures+1',(key,now+WINDOW))
    if u:core.audit(c,u,'security.login_failed',{})

def opened(c,u,token,csrf,now,username,ip):
    c.execute('DELETE FROM login_limits WHERE bucket=?',(buckets(username,ip)[1][0],))
    c.execute('DELETE FROM login_limits WHERE bucket=?',(buckets(username,ip)[2][0],))
    c.execute('DELETE FROM sessions WHERE expires<=?',(now,))
    c.execute('INSERT INTO sessions VALUES (?,?,?,?)',(token,u['id'],csrf,now+ABSOLUTE_SECONDS))
    c.execute('INSERT INTO security_sessions VALUES (?,?,?,?)',(token,secrets.token_hex(16),now,now))
    core.audit(c,u,'security.login',{})

def rotate(c,u,now,operation):
    current=c.execute('SELECT s.*,m.created,m.last_seen FROM sessions s JOIN security_sessions m ON m.token=s.token WHERE m.public_id=? AND s.user_id=? AND s.expires>?',(u['session_id'],u['id'],now)).fetchone()
    if not current:raise core.Error('انتهت الجلسة؛ سجل الدخول مجددًا')
    token=secrets.token_urlsafe(32);hashed=hashlib.sha256(token.encode()).hexdigest()
    c.execute('DELETE FROM sessions WHERE token=?',(current['token'],))
    c.execute('INSERT INTO sessions VALUES (?,?,?,?)',(hashed,u['id'],secrets.token_urlsafe(24),current['expires']))
    c.execute('INSERT INTO security_sessions VALUES (?,?,?,?)',(hashed,secrets.token_hex(16),current['created'],current['last_seen']))
    core.audit(c,u,'security.session_rotated',{'operation':operation})
    return token,current['expires']-now

def touch(c,token,last_seen,now,created=None):
    # Throttled activity update + sliding renewal: using the system extends
    # the 30-day persistent session; 7 idle days still lock it. Sensitive
    # account actions call user(touch=False) so they never extend the
    # window, and rotation preserves last_seen.
    if now-int(last_seen or 0)>=60:
        c.execute('UPDATE security_sessions SET last_seen=? WHERE token=?',(now,token))
        target=now+ABSOLUTE_SECONDS
        if created:
            target=min(target,int(created)+MAX_SESSION_SECONDS)
        c.execute('UPDATE sessions SET expires=? WHERE token=? AND expires<?',(target,token,target))

def own_sessions(c,u):
    rows=[dict(r) for r in c.execute('SELECT m.public_id AS id,m.created,s.expires FROM sessions s JOIN security_sessions m ON m.token=s.token JOIN users a ON a.id=s.user_id WHERE a.id=? AND a.org=? AND s.expires>? ORDER BY (m.public_id=?) DESC,m.created DESC,m.public_id LIMIT 200',(u['id'],u['org'],int(time.time()),u['session_id'] if 'session_id' in u.keys() else ''))]
    for row in rows:row['current']='session_id' in u.keys() and row['id']==u['session_id']
    return rows

def revoke_own(c,u,d):
    import mfa
    mfa.password(u,d)
    if not mfa.verify_factor(c,u,d.get('code')):raise core.Error('رمز المصادقة: أدخل الرمز الحالي من تطبيق المصادقة',field='code')
    if d.get('all_others') is True and d.get('id') is None:
        c.execute('DELETE FROM sessions WHERE user_id=? AND token NOT IN (SELECT token FROM security_sessions WHERE public_id=?)',(u['id'],u['session_id']))
        core.audit(c,u,'security.own_sessions_revoked',{'all_others':True});return True
    i=d.get('id')
    if d.get('all_others') not in (None,False) or not isinstance(i,str) or not re.fullmatch('[0-9a-f]{32}',i) or i==u['session_id']:raise core.Error('اختر جلسة أخرى صالحة؛ استخدم تسجيل الخروج للجلسة الحالية')
    r=c.execute('SELECT s.token FROM sessions s JOIN security_sessions m ON m.token=s.token JOIN users a ON a.id=s.user_id WHERE m.public_id=? AND a.id=? AND a.org=? AND s.expires>?',(i,u['id'],u['org'],int(time.time()))).fetchone()
    if not r:raise core.Error('الجلسة غير متاحة')
    c.execute('DELETE FROM sessions WHERE token=?',(r['token'],));core.audit(c,u,'security.own_sessions_revoked',{'all_others':False});return True

def revoke(c,u,d):
    core.require(u,'admin')
    r=c.execute('SELECT s.token,s.user_id FROM sessions s JOIN security_sessions m ON m.token=s.token JOIN users a ON a.id=s.user_id WHERE m.public_id=? AND a.org=? AND s.expires>?',(d['id'],u['org'],int(time.time()))).fetchone()
    if not r:raise core.Error('الجلسة غير متاحة')
    if 'session_id' in u.keys() and u['session_id']==d['id']:raise core.Error('استخدم تسجيل الخروج للجلسة الحالية')
    c.execute('DELETE FROM sessions WHERE token=?',(r['token'],));core.audit(c,u,'security.session_revoked',{'user':r['user_id']});return d['id']

def snapshot(c,u):
    if u['role']!='admin':return {}
    sessions=[dict(r) for r in c.execute('SELECT m.public_id AS id,a.username,a.role,m.created,s.expires FROM sessions s JOIN security_sessions m ON m.token=s.token JOIN users a ON a.id=s.user_id WHERE a.org=? AND s.expires>? ORDER BY m.created DESC LIMIT 200',(u['org'],int(time.time())))]
    for r in sessions:r['current']='session_id' in u.keys() and r['id']==u['session_id']
    audit=[dict(r) for r in c.execute('SELECT l.id,l.actor,coalesce(a.username,\'—\') AS username,l.event,l.at FROM audit l LEFT JOIN users a ON a.id=l.actor AND a.org=l.org WHERE l.org=? ORDER BY l.id DESC LIMIT 200',(u['org'],))]
    return {'security_sessions':sessions,'security_audit':audit}

# Equalize the two supported password formats during login: unknown users also
# incur one Argon2id and one scrypt verification. Hashes are public dummy material,
# never a default credential or an account that can authenticate.
_login_dummy=None
_login_dummy_lock=__import__('threading').Lock()
def verify_login(password,encoded):
    global _login_dummy
    if _login_dummy is None:
        with _login_dummy_lock:
            if _login_dummy is None:_login_dummy=core.password_hash(secrets.token_urlsafe(32))
    argon=isinstance(encoded,str) and encoded.startswith('$argon2id$')
    argon_valid=core.verify(password,encoded if argon else _login_dummy)
    legacy_valid=core.verify(password,encoded if encoded and not argon else '0'*32+':'+('0'*128))
    return bool(encoded) and (argon_valid if argon else legacy_valid)

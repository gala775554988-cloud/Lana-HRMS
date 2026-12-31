"""OIDC authorization-code + PKCE, nonce and browser-bound one-use state.
Pre-provisioned issuer/subject links only. No automatic user/role creation.
"""
import base64, hashlib, hmac, json, os, re, secrets, time, urllib.parse, urllib.request
import jwt
import core, data_crypto, security, mfa, egress_guard
SCHEMA='''
CREATE TABLE IF NOT EXISTS sso_identities(org INTEGER NOT NULL REFERENCES organizations(id),provider TEXT NOT NULL,subject TEXT NOT NULL,user_id INTEGER NOT NULL REFERENCES users(id),PRIMARY KEY(org,provider,subject));
CREATE TABLE IF NOT EXISTS sso_flows(state_hash TEXT PRIMARY KEY,provider TEXT NOT NULL,secret BLOB NOT NULL,expires INTEGER NOT NULL);
'''
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ValueError('OIDC redirects are not accepted')
def config():
    if os.environ.get('MADAR_DEMO_MODE')=='1':return {}
    raw=json.loads(os.environ.get('MADAR_OIDC_PROVIDERS','{}'))
    if not isinstance(raw,dict):raise core.Error('إعدادات الدخول الموحد: إعداد خادم غير مكتمل — راجع مسؤول النظام')
    for name,p in raw.items():
        if not re.fullmatch('[A-Za-z0-9_-]{1,40}',name):raise core.Error('اسم موفر الدخول الموحد: إعداد خادم غير صحيح — راجع مسؤول النظام')
        for field in ('issuer','redirect_uri'):
            u=urllib.parse.urlsplit(p[field])
            if u.scheme!='https' or not u.hostname or u.username or u.password or u.fragment or u.query:raise core.Error('الدخول الموحد يتطلب HTTPS وإعدادات ثابتة')
        if type(p['org']) is not int:raise core.Error('منشأة موفر الدخول الموحد: إعداد خادم غير صحيح — راجع مسؤول النظام')
    return raw
def request_json(url,*,data=None,host=None):
    u=urllib.parse.urlsplit(url)
    if u.scheme!='https' or not u.hostname or u.username or u.password or (host and u.netloc!=host):raise core.Error('وجهة موفر الدخول غير مسموحة')
    req=urllib.request.Request(url,data=data,headers={'Accept':'application/json',**({'Content-Type':'application/x-www-form-urlencoded'} if data else {})})
    try:response=egress_guard.open_https(req,timeout=5,redirect_handler=NoRedirect())
    except egress_guard.EgressError:raise core.Error('وجهة موفر الدخول غير مسموحة')
    with response as r:
        b=r.read(262145)
        if len(b)>262144:raise core.Error('استجابة الموفر تتجاوز الحد')
        return json.loads(b)
def discovery(p):
    info=request_json(p['issuer'].rstrip('/')+'/.well-known/openid-configuration')
    if info['issuer']!=p['issuer']:raise core.Error('جهة إصدار الهوية لا تطابق الإعدادات')
    host=urllib.parse.urlsplit(p['issuer']).netloc
    for field in ('authorization_endpoint','token_endpoint','jwks_uri'):
        u=urllib.parse.urlsplit(info[field])
        if u.scheme!='https' or u.netloc!=host or u.fragment or u.username:raise core.Error('نقاط الدخول خارج جهة الهوية المحددة')
    return info

def prepare_start(path,provider,ip):
    p=config().get(provider)
    if not p:raise core.Error('موفر الدخول غير مهيأ')
    now=int(time.time());bucket='sso:'+provider+':'+ip
    with core.connect(path) as c:
        core.set_context(c,system=True);c.execute('BEGIN IMMEDIATE')
        if security.blocked(c,bucket,ip,now):raise core.Error('محاولات كثيرة، حاول لاحقًا')
        security.failed(c,bucket,ip,now)
    return discovery(p) # No database connection/transaction held during network I/O.

def start(c,provider,ip,*,prepared_info=None):
    p=config().get(provider)
    if not p:raise core.Error('موفر الدخول غير مهيأ')
    now=int(time.time())
    if prepared_info is None:
        bucket='sso:'+provider+':'+ip
        if security.blocked(c,bucket,ip,now):raise core.Error('محاولات كثيرة، حاول لاحقًا')
        security.failed(c,bucket,ip,now)
    info=prepared_info or discovery(p);state=secrets.token_urlsafe(32);nonce=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(48)
    hashed=hashlib.sha256(state.encode()).hexdigest();blob=data_crypto.seal(json.dumps({'nonce':nonce,'verifier':verifier}).encode(),'sso/'+hashed,required=True)
    c.execute('DELETE FROM sso_flows WHERE expires<=?',(now,));c.execute('INSERT INTO sso_flows VALUES (?,?,?,?)',(hashed,provider,blob,now+600))
    query=urllib.parse.urlencode({'client_id':p['client_id'],'redirect_uri':p['redirect_uri'],'response_type':'code','scope':'openid profile','state':state,'nonce':nonce,'code_challenge':base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('='),'code_challenge_method':'S256'})
    return info['authorization_endpoint']+'?'+query,state

def validate_token(token,jwks,p,nonce,now=None):
    if not isinstance(token,str) or len(token)>16384:raise core.Error('رمز الهوية من موفر الدخول: مرفوض — حاول تسجيل الدخول مجددًا')
    head=jwt.get_unverified_header(token)
    if head.get('crit') or head.get('jku') or head.get('x5u'):raise core.Error('ترويسة هوية غير مدعومة')
    if head.get('alg')!='RS256' or not isinstance(head.get('kid'),str):raise core.Error('خوارزمية توقيع الهوية غير مسموحة')
    matches=[k for k in jwks.get('keys',[]) if k.get('kid')==head['kid'] and k.get('kty')=='RSA' and k.get('use','sig')=='sig' and k.get('alg','RS256')=='RS256' and 'verify' in k.get('key_ops',['verify'])]
    if len(matches)!=1:raise core.Error('مفتاح توقيع الهوية غير متاح')
    key=jwt.PyJWK.from_dict(matches[0]).key
    if key.key_size<2048:raise core.Error('مفتاح توقيع الهوية ضعيف')
    claims=jwt.decode(token,key,algorithms=['RS256'],issuer=p['issuer'],audience=p['client_id'],leeway=30,options={'require':['iss','sub','aud','exp','iat','nonce']})
    if not isinstance(claims['sub'],str) or not 1<=len(claims['sub'])<=255 or not isinstance(claims['nonce'],str) or not hmac.compare_digest(claims['nonce'],nonce):raise core.Error('مطابقة الهوية أو nonce غير صحيحة')
    if type(claims['exp']) is not int or type(claims['iat']) is not int or not 0<claims['exp']-claims['iat']<=3600:raise core.Error('صلاحية رمز الهوية غير مسموحة')
    if isinstance(claims['aud'],list) and len(claims['aud'])>1 and claims.get('azp')!=p['client_id']:raise core.Error('عميل الهوية المخول غير مطابق')
    if 'amr' in claims and (not isinstance(claims['amr'],list) or any(not isinstance(x,str) for x in claims['amr'])):raise core.Error('إثبات المصادقة من موفر الدخول: مرفوض — حاول مجددًا')
    if p.get('require_mfa',True) and 'mfa' not in claims.get('amr',[]):raise core.Error('يتطلب الدخول الموحد إثبات المصادقة المتعددة من الموفر')
    return claims

def exchange(flow,code):
    hashed=flow['state_hash']
    p=config()[flow['provider']];secret=json.loads(data_crypto.open_envelope(flow['secret'],'sso/'+hashed,required=True));info=discovery(p)
    form={'grant_type':'authorization_code','code':code,'redirect_uri':p['redirect_uri'],'client_id':p['client_id'],'code_verifier':secret['verifier']}
    if p.get('client_secret_env'):form['client_secret']=os.environ[p['client_secret_env']]
    token=request_json(info['token_endpoint'],data=urllib.parse.urlencode(form).encode(),host=urllib.parse.urlsplit(p['issuer']).netloc)
    claims=validate_token(token['id_token'],request_json(info['jwks_uri'],host=urllib.parse.urlsplit(p['issuer']).netloc),p,secret['nonce'])
    return claims

def prepare_complete(path,state,browser_state,code):
    if not isinstance(state,str) or not browser_state or not hmac.compare_digest(state,browser_state) or len(state)>128 or not isinstance(code,str) or not 1<=len(code)<=4096:raise core.Error('جلسة الدخول الموحد: انتهت أو تغيرت — ابدأ تسجيل الدخول مجددًا')
    hashed=hashlib.sha256(state.encode()).hexdigest()
    with core.connect(path) as c:
        core.set_context(c,system=True)
        row=c.execute('SELECT * FROM sso_flows WHERE state_hash=? AND expires>?',(hashed,int(time.time()))).fetchone()
        if not row:raise core.Error('جلسة الدخول منتهية أو مستخدمة')
        flow=dict(row)
    return {'state_hash':hashed,'provider':flow['provider'],'secret_digest':hashlib.sha256(bytes(flow['secret'])).hexdigest(),'claims':exchange(flow,code)}

def complete(c,state,browser_state,code,ip,*,prepared=None):
    if not isinstance(state,str) or not browser_state or not hmac.compare_digest(state,browser_state) or len(state)>128 or not isinstance(code,str) or not 1<=len(code)<=4096:raise core.Error('جلسة الدخول الموحد: انتهت أو تغيرت — ابدأ تسجيل الدخول مجددًا')
    hashed=hashlib.sha256(state.encode()).hexdigest();flow=c.execute('SELECT * FROM sso_flows WHERE state_hash=? AND expires>?',(hashed,int(time.time()))).fetchone()
    if not flow:raise core.Error('جلسة الدخول منتهية أو مستخدمة')
    if prepared is not None:
        if prepared['state_hash']!=hashed or prepared['provider']!=flow['provider'] or prepared['secret_digest']!=hashlib.sha256(bytes(flow['secret'])).hexdigest():raise core.Error('تغيرت جلسة الدخول')
        claims=prepared['claims']
    else:claims=exchange(flow,code)
    if claims['exp']<int(time.time())-30:raise core.Error('انتهى رمز الهوية')
    if c.execute('DELETE FROM sso_flows WHERE state_hash=?',(hashed,)).rowcount!=1:raise core.Error('جلسة مستخدمة')
    p=config()[flow['provider']]
    u=c.execute('SELECT u.* FROM users u JOIN sso_identities i ON i.user_id=u.id AND i.org=u.org WHERE i.org=? AND i.provider=? AND i.subject=?',(p['org'],flow['provider'],claims['sub'])).fetchone()
    if not u or c.execute('SELECT 1 FROM account_controls WHERE org=? AND user_id=? AND disabled=1',(u['org'],u['id'])).fetchone() or ((u['employee'] is not None or u['role']=='employee') and not c.execute('SELECT 1 FROM employees WHERE org=? AND id=? AND active=1',(u['org'],u['employee'])).fetchone()):raise core.Error('الهوية غير مرتبطة بحساب نشط')
    core.set_context(c,org=u['org'],user=u['id'])
    factor=mfa.get(c,u)
    if factor and factor['enabled'] and 'mfa' not in claims.get('amr',[]):raise core.Error('المصادقة المتعددة مطلوبة')
    token=secrets.token_urlsafe(32);security.opened(c,u,hashlib.sha256(token.encode()).hexdigest(),secrets.token_urlsafe(24),int(time.time()),u['username'],ip)
    core.audit(c,u,'security.sso_login',{'provider':flow['provider']});return token

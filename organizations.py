"""Tenant provisioning is an operator-only operation; tenant admins manage only their own settings."""
import re
import core
SCHEMA='''
CREATE TABLE IF NOT EXISTS organization_settings(
 org INTEGER PRIMARY KEY REFERENCES organizations(id),
 legal_name TEXT NOT NULL DEFAULT '', registration TEXT NOT NULL DEFAULT '',
 city TEXT NOT NULL DEFAULT '', display_name TEXT NOT NULL DEFAULT '',
 opening_balance INTEGER NOT NULL DEFAULT 0 CHECK(opening_balance BETWEEN 0 AND 365),
 revision INTEGER NOT NULL DEFAULT 0 CHECK(revision>=0));
'''

def text(d,key,limit,required=False):
    v=d.get(key,'')
    if not isinstance(v,str) or len(v.strip())>limit or (required and not v.strip()):raise core.Error(f'بيانات المنشأة: حقل مطلوب بحد أقصى {limit} حرفًا')
    return v.strip()

def provision(path,name,username,password):
    name=text({'name':name},'name',150,True);username=text({'username':username},'username',100,True)
    if not isinstance(password,str) or not 12<=len(password)<=1024:raise core.Error('كلمة المرور: من 12 إلى 1024 حرفًا',field='password')
    digest=core.password_hash(password)
    core.initialize(path)
    with core.connect(path) as c:
        core.set_context(c,system=True);c.execute('BEGIN IMMEDIATE')
        if c.execute('SELECT 1 FROM users WHERE username=?',(username,)).fetchone():raise core.Error('اسم المستخدم مستخدم مسبقًا')
        org=c.execute('INSERT INTO organizations(name) VALUES (?)',(name,)).lastrowid
        uid=c.execute("INSERT INTO users(org,username,password,role) VALUES (?,?,?,'admin')",(org,username,digest)).lastrowid
        core.audit(c,{'org':org,'id':uid},'organization.provisioned',{})
        return org

def settings(c,u):
    row=c.execute('SELECT legal_name,registration,city,display_name,opening_balance,revision FROM organization_settings WHERE org=?',(u['org'],)).fetchone()
    return dict(row) if row else dict(legal_name='',registration='',city='',display_name='',opening_balance=0,revision=0)

def save(c,u,d):
    core.require(u,'admin')
    current=settings(c,u)
    if type(d.get('revision')) is not int or d['revision']!=current['revision']:raise core.Error('تغيرت الإعدادات، أعد تحميل الصفحة')
    legal=text(d,'legal_name',150);reg=text(d,'registration',30);city=text(d,'city',100);display=text(d,'display_name',80)
    if reg and not re.fullmatch(r'[0-9A-Za-z\-]+',reg):raise core.Error('رقم التسجيل: أرقام وأحرف إنجليزية وشرطات فقط',field='registration')
    bal=d.get('opening_balance')
    if type(bal) is not int or not 0<=bal<=365:raise core.Error('رصيد الإجازة الافتتاحي: بين 0 و365 يومًا',field='opening_balance')
    c.execute('INSERT INTO organization_settings(org,legal_name,registration,city,display_name,opening_balance,revision) VALUES (?,?,?,?,?,?,1) ON CONFLICT(org) DO UPDATE SET legal_name=excluded.legal_name,registration=excluded.registration,city=excluded.city,display_name=excluded.display_name,opening_balance=excluded.opening_balance,revision=organization_settings.revision+1',(u['org'],legal,reg,city,display,bal))
    core.audit(c,u,'organization.settings.saved',{'revision':current['revision']+1});return u['org']

def identity(c,u):
    name=c.execute('SELECT name FROM organizations WHERE id=?',(u['org'],)).fetchone()[0];s=settings(c,u)
    result={'workspace_name':s['display_name'] or name}
    if u['role']=='admin':result['organization_settings']=s
    return result

"""RC55 workspace settings and scoped read models. No client-supplied SQL/tenant IDs."""
import base64
import binascii
import datetime as dt
import hashlib
import json
import re
import struct
import zlib
import core
import text_search

SCHEMA = '''
CREATE UNIQUE INDEX IF NOT EXISTS users_org_identity ON users(org,id);
CREATE TABLE IF NOT EXISTS ui_user_preferences(user_id INTEGER PRIMARY KEY,org INTEGER NOT NULL,settings TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 1,FOREIGN KEY(org,user_id) REFERENCES users(org,id));
CREATE TABLE IF NOT EXISTS ui_company_brand(org INTEGER PRIMARY KEY REFERENCES organizations(id),display_name TEXT NOT NULL,short_name TEXT NOT NULL,primary_color TEXT NOT NULL,secondary_color TEXT NOT NULL,logo BLOB,public_slug TEXT UNIQUE,public_enabled INTEGER NOT NULL DEFAULT 0 CHECK(public_enabled IN(0,1)),default_language TEXT NOT NULL DEFAULT 'ar',date_style TEXT NOT NULL DEFAULT 'iso',number_style TEXT NOT NULL DEFAULT 'latn',letterhead TEXT NOT NULL DEFAULT '',support_text TEXT NOT NULL DEFAULT '',revision INTEGER NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS audit_actor_event ON audit(org,actor,event,at);
'''
DEFAULTS = {'locale':'ar','density':'comfortable','sidebar_collapsed':False,'number_style':'latn','date_style':'iso','dashboard':'default','widget_order':['people','residency','requests','tasks','payroll','activity','attendance','leave','services'],'grids':{},'welcome_seen':False}
BRAND_DEFAULT = {'display_name':'لانا HR','short_name':'لانا','primary_color':'#c2510a','secondary_color':'#16283c','public_enabled':False,'public_slug':'','default_language':'ar','date_style':'iso','number_style':'latn','letterhead':'','support_text':'','revision':0,'has_logo':False}


def _text(value, maximum, *, empty=True):
    if not isinstance(value,str) or len(value)>maximum or (not empty and not value.strip()) or any(ord(x)<32 and x not in '\n\t' for x in value):
        raise core.Error(f'النص: بحد أقصى {maximum} حرفًا ودون رموز تحكم')
    return value.strip()


def _choice(value, options):
    if value not in options or not isinstance(value,str):raise core.Error('الخيار: اختر قيمة صحيحة من القائمة')
    return value


def _int(value, minimum, maximum):
    if type(value) is not int or not minimum<=value<=maximum:raise core.Error(f'القيمة الرقمية: بين {minimum} و{maximum}')
    return value


def _restricted(c,u):
    import access
    return access.profile(c,u)


def brand(c,u,_fresh=False):
    # Identity/settings change rarely: 30s process cache keyed by
    # database fingerprint + org (core.cache_*), invalidated on
    # save_brand. can_manage stays per-call (role/restricted check).
    # _fresh bypasses the cache for save_brand's revision check, so a
    # save from another process/instance is never overwritten blindly.
    cached=None if _fresh else core.cache_get(c,'brand',u['org'])
    if cached is not None:
        cached['can_manage']=u['role']=='admin' and not _restricted(c,u)
        return cached
    # Explicit columns only: the logo BLOB (up to 1MB) is never
    # transferred just to render identity; length+revision+org give
    # the same cache-busting identity (revision bumps on every save,
    # including logo replacement).
    row=c.execute('SELECT display_name,short_name,primary_color,secondary_color,public_slug,public_enabled,default_language,date_style,number_style,letterhead,support_text,revision,length(logo) AS logo_len FROM ui_company_brand WHERE org=?',(u['org'],)).fetchone()
    result=dict(BRAND_DEFAULT)
    result['display_name']=c.execute('SELECT name FROM organizations WHERE id=?',(u['org'],)).fetchone()[0]
    if row:
        result.update({k:row[k] for k in BRAND_DEFAULT if k not in ('has_logo',)})
        if result['primary_color'].lower()=='#167d5a':result['primary_color']='#c2510a'
        if result['secondary_color'].lower()=='#334155':result['secondary_color']='#16283c'
        result['has_logo']=row['logo_len'] is not None
        result['public_enabled']=bool(result['public_enabled'])
    result['logo_url']='/api/ui/logo?v='+str(result['revision'])+'&identity='+hashlib.sha256(f"{u['org']}:{result['revision']}:{row['logo_len']}".encode()).hexdigest()[:16] if result['has_logo'] else None
    core.cache_put(c,'brand',u['org'],result)
    result['can_manage']=u['role']=='admin' and not _restricted(c,u)
    return result


def welcome_exempt(c,u):
    """Established users skip the first-use welcome (items 8+9).

    Completing MFA enrolment is the moment a user first enters the full
    workspace, and mfa.confirm audits it as 'security.mfa_enabled' with a
    UTC 'YYYY-MM-DD HH:MM:SS' stamp in both dialects. Anyone whose first
    such event is over a day old already used the system before the
    welcome existed, so they are exempt; a user activating now (or
    returning to finish an abandoned activation) has no old event and
    sees the welcome once, after full entry. Read-only: the computed
    flag is persisted opportunistically by the next preferences save,
    which encodes the full values dict."""
    cutoff=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(hours=24)).strftime('%Y-%m-%d %H:%M:%S')
    row=c.execute("SELECT min(at) FROM audit WHERE org=? AND actor=? AND event='security.mfa_enabled'",(u['org'],u['id'])).fetchone()
    return bool(row and row[0] and row[0]<cutoff)


def preferences(c,u):
    row=c.execute('SELECT settings,revision FROM ui_user_preferences WHERE user_id=? AND org=?',(u['id'],u['org'])).fetchone()
    value={**DEFAULTS,'grids':{}}
    if row:value.update(json.loads(row['settings']))
    else:
        b=brand(c,u)
        value.update(locale=b['default_language'],number_style=b['number_style'],date_style=b['date_style'])
        legacy=c.execute('SELECT widgets FROM dashboard_preferences WHERE user_id=?',(u['id'],)).fetchone()
        if legacy:
            selected=json.loads(legacy[0]);mapping={'employees':'people','leave':'requests','payroll':'payroll','tasks':'tasks'}
            if isinstance(selected,list):value['widget_order']=[mapping[k] for k in selected if isinstance(k,str) and k in mapping]+['activity','attendance','leave','services']
    if not value.get('welcome_seen') and welcome_exempt(c,u):value['welcome_seen']=True
    return {'values':value,'revision':row['revision'] if row else 0}


def snapshot(c,u):
    return {'ui_preferences':preferences(c,u),'ui_brand':brand(c,u),'ui_release':'RC56','demo_mode':demo_mode()}


def demo_mode():
    import os
    return os.environ.get('MADAR_DEMO_MODE')=='1'


def save_preferences(c,u,d):
    patch=d.get('patch');revision=_int(d.get('revision'),0,2**31-1)
    if not isinstance(patch,dict) or set(patch)-set(DEFAULTS):raise core.Error('إعدادات العرض: أرسل إعدادات عرض معروفة فقط')
    old=preferences(c,u)
    if revision!=old['revision']:raise core.Error('تغيرت التفضيلات في جلسة أخرى؛ أعد التحميل')
    value=old['values']
    for key,v in patch.items():
        if key=='locale':v=_choice(v,('ar','en'))
        elif key=='density':v=_choice(v,('comfortable','compact'))
        elif key=='sidebar_collapsed':
            if type(v) is not bool:raise core.Error('القائمة الجانبية المطوية: اختر مفعّل أو متوقف',field='sidebar_collapsed')
        elif key=='welcome_seen':
            if type(v) is not bool:raise core.Error('رسالة الترحيب: قيمة صحيحة مطلوبة',field='welcome_seen')
        elif key=='number_style':v='latn'  # owner: English numerals always
        elif key=='date_style':v=_choice(v,('iso','dmy'))
        elif key=='dashboard':v=_choice(v,('default','executive','hr','hr_manager','finance','managers','supervisors','employees','manager','employee','it','restricted'))
        elif key=='widget_order':
            if not isinstance(v,list) or len(v)>8 or any(not isinstance(x,str) for x in v) or len(set(v))!=len(v) or set(v)-{'people','requests','tasks','payroll','activity','attendance','leave','services'}:raise core.Error('ترتيب المؤشرات: حتى 8 مؤشرات معروفة دون تكرار',field='widget_order')
        elif key=='grids':
            if not isinstance(v,dict) or len(v)>80:raise core.Error('تفضيلات الجداول تتجاوز الحد')
            clean={}
            for name,g in v.items():
                if not isinstance(name,str) or not re.fullmatch(r'[a-zA-Z0-9_.:/ -]{1,160}',name) or not isinstance(g,dict) or set(g)-{'sort','direction','hidden','size','search','page','start','end','status','department'}:raise core.Error('إعدادات الجدول: إعدادات جدول معروفة فقط')
                item={}
                for field,x in g.items():
                    if field=='hidden':
                        if not isinstance(x,list) or len(x)>40 or any(type(i) is not int or not 0<=i<50 for i in x):raise core.Error('الأعمدة المخفية: حتى 40 عمودًا صحيحًا')
                        item[field]=sorted(set(x))
                    elif field in ('page','sort'):item[field]=_int(x,-1 if field=='sort' else 0,100000)
                    elif field=='size':item[field]=_int(x,5,100)
                    elif field=='direction':item[field]=_choice(x,('asc','desc'))
                    else:item[field]=_text(x,120)
                clean[name]=item
            v=clean
        value[key]=v
    encoded=json.dumps(value,separators=(',',':'))
    if len(encoded.encode())>32768:raise core.Error('تفضيلات العرض تتجاوز الحد')
    c.execute('INSERT INTO ui_user_preferences(user_id,org,settings,revision) VALUES (?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET settings=excluded.settings,revision=excluded.revision',(u['id'],u['org'],encoded,revision+1))
    core.audit(c,u,'ui.preferences.changed',{'sections':sorted(patch)})
    return preferences(c,u)


def contrast(color):
    if not isinstance(color,str) or not re.fullmatch('#[0-9a-fA-F]{6}',color):raise core.Error('اللون: اختر لونًا بصيغة #RRGGBB',field='primary_color')
    parts=[int(color[i:i+2],16)/255 for i in (1,3,5)]
    linear=[x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4 for x in parts]
    lum=sum(x*w for x,w in zip(linear,(.2126,.7152,.0722)))
    if 1.05/(lum+.05)<4.5:raise core.Error('اللون لا يحقق تباين النص الأبيض 4.5:1')
    return color.lower()


def png_logo(value):
    """Bounded, noninterlaced 8-bit RGB/RGBA PNG. Strip all metadata/active formats."""
    if not isinstance(value,str) or len(value)>1500000:raise core.Error('صيغة الشعار غير مدعومة؛ استخدم PNG أو JPG أو WebP')
    try:data=base64.b64decode(value,validate=True)
    except (ValueError,binascii.Error):raise core.Error('الشعار: ارفع صورة PNG أو JPG أو WebP صحيحة',field='logo')
    if len(data)>1048576 or not data.startswith(b'\x89PNG\r\n\x1a\n'):raise core.Error('صيغة الشعار غير مدعومة؛ استخدم PNG أو JPG أو WebP')
    pos=8;chunks=[];compressed=[];dimensions=None;ended=False
    while pos<len(data):
        if pos+12>len(data):raise core.Error('ملف PNG غير مكتمل')
        size=struct.unpack('>I',data[pos:pos+4])[0];kind=data[pos+4:pos+8]
        if size>1048576 or pos+12+size>len(data):raise core.Error('الشعار: ملف PNG أكبر من الحد المسموح (1 ميغابايت)',field='logo')
        content=data[pos+8:pos+8+size];crc=struct.unpack('>I',data[pos+8+size:pos+12+size])[0]
        if zlib.crc32(kind+content)&0xffffffff!=crc:raise core.Error('الشعار: ملف PNG تالف — ارفع نسخة سليمة',field='logo')
        if kind==b'IHDR':
            if dimensions or pos!=8 or size!=13:raise core.Error('الشعار: صيغة PNG غير مدعومة — استخدم PNG عاديًا',field='logo')
            w,h,depth,color,comp,filt,interlace=struct.unpack('>IIBBBBB',content)
            if not 1<=w<=1024 or not 1<=h<=1024 or w*h>1048576 or depth!=8 or color not in (2,6) or comp or filt or interlace:raise core.Error('صيغة الشعار غير مدعومة؛ استخدم PNG أو JPG أو WebP')
            dimensions=(w,h,3 if color==2 else 4);chunks.append(data[pos:pos+12+size])
        elif kind==b'IDAT':
            if not dimensions:raise core.Error('ترويسة PNG مفقودة')
            compressed.append(content);chunks.append(data[pos:pos+12+size])
        elif kind==b'IEND':
            if size or pos+12!=len(data):raise core.Error('الشعار: ملف PNG تالف — ارفع نسخة سليمة',field='logo')
            chunks.append(data[pos:pos+12]);ended=True
        elif kind[0]&32==0:raise core.Error('صيغة PNG غير مدعومة')
        pos+=size+12
    if not dimensions or not ended or not compressed:raise core.Error('ملف PNG غير مكتمل')
    expected=dimensions[1]*(1+dimensions[0]*dimensions[2]);dec=zlib.decompressobj()
    try:raw=dec.decompress(b''.join(compressed),expected+1)
    except zlib.error:raise core.Error('الشعار: ملف PNG تالف — ارفع نسخة سليمة',field='logo')
    if len(raw)!=expected or not dec.eof or dec.unused_data or dec.unconsumed_tail or any(raw[i]>4 for i in range(0,len(raw),1+dimensions[0]*dimensions[2])):raise core.Error('الشعار: أبعاد PNG تتجاوز الحد المسموح',field='logo')
    return b'\x89PNG\r\n\x1a\n'+b''.join(chunks)


def save_brand(c,u,d):
    core.require(u,'admin')
    if _restricted(c,u):raise core.Error('تخصيص الهوية متاح لمسؤول المنشأة غير المقيد فقط')
    current=brand(c,u,_fresh=True)
    if d.get('revision')!=current['revision']:raise core.Error('تغيرت الهوية؛ أعد التحميل قبل الحفظ')
    allowed={'revision','display_name','short_name','primary_color','secondary_color','logo','remove_logo','public_slug','public_enabled','default_language','date_style','number_style','letterhead','support_text'}
    if set(d)-allowed:raise core.Error('إعدادات هوية غير معروفة')
    data={**current,**d}
    for k,n in [('display_name',120),('short_name',24),('letterhead',400),('support_text',300)]:data[k]=_text(data[k],n,empty=k in ('letterhead','support_text'))
    for k in ('primary_color','secondary_color'):data[k]=contrast(data[k])
    for k,choices in [('default_language',('ar','en')),('date_style',('iso','dmy')),('number_style',('latn',))]:data[k]=_choice(data[k],choices)
    if type(data['public_enabled']) is not bool:raise core.Error('نشر الهوية: اختر مفعّل أو متوقف',field='public_enabled')
    slug=_text(data['public_slug'] or '',60)
    if slug and not re.fullmatch(r'[a-z0-9][a-z0-9-]{2,59}',slug):raise core.Error('معرف صفحة الدخول: إنجليزي صغير وأرقام وشرطات من 3 إلى 60 حرفًا',field='public_slug')
    if data['public_enabled'] and not slug:raise core.Error('معرف صفحة الدخول: حدد المعرف قبل نشر الهوية',field='public_slug')
    old=c.execute('SELECT logo FROM ui_company_brand WHERE org=?',(u['org'],)).fetchone();logo=old[0] if old else None
    if d.get('remove_logo') is True:logo=None
    if d.get('logo'):logo=png_logo(d['logo'])
    fields=['display_name','short_name','primary_color','secondary_color','public_slug','public_enabled','default_language','date_style','number_style','letterhead','support_text']
    values=[data[k] if k!='public_slug' else slug or None for k in fields];values[5]=int(data['public_enabled'])
    # Identifiers below are a module-owned, fixed allowlist, never request values.
    names=','.join(fields);updates=','.join(k+'=excluded.'+k for k in fields)
    c.execute('INSERT INTO ui_company_brand(org,'+names+',logo,revision) VALUES ('+','.join('?' for _ in range(len(fields)+3))+') ON CONFLICT(org) DO UPDATE SET '+updates+',logo=excluded.logo,revision=excluded.revision',(u['org'],*values,logo,current['revision']+1))
    core.audit(c,u,'ui.brand.changed',{'revision':current['revision']+1,'public':data['public_enabled'],'has_logo':logo is not None})
    core.cache_invalidate(c,'brand',u['org'])
    return brand(c,u)


def public_brand(c,slug):
    if not isinstance(slug,str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{2,59}',slug):return dict(BRAND_DEFAULT)
    row=c.execute('SELECT org FROM ui_company_brand WHERE public_slug=? AND public_enabled=1',(slug,)).fetchone()
    if not row:return dict(BRAND_DEFAULT)
    b=brand(c,{'org':row[0],'id':-1,'role':'employee'});b.pop('can_manage',None);b['logo_url']='/api/ui/public-logo?workspace='+slug if b['has_logo'] else None
    return {k:b[k] for k in ('display_name','short_name','primary_color','secondary_color','default_language','support_text','has_logo','logo_url','public_enabled')}


def logo(c,u=None,slug=None):
    if u:row=c.execute('SELECT logo FROM ui_company_brand WHERE org=?',(u['org'],)).fetchone()
    elif isinstance(slug,str) and re.fullmatch(r'[a-z0-9][a-z0-9-]{2,59}',slug):row=c.execute('SELECT logo FROM ui_company_brand WHERE public_slug=? AND public_enabled=1',(slug,)).fetchone()
    else:row=None
    return bytes(row[0]) if row and row[0] else None


DATASETS={
 'employees':{'roles':('admin','hr','finance','employee'),'permission':'directory.read','fields':[('id','المعرف'),('name','الاسم'),('number','الرقم الوظيفي'),('department','القسم'),('title','المسمى الوظيفي'),('branch','الفرع'),('hospital','المستشفى'),('hospital_department','قسم المستشفى'),('contract_start','بداية العقد'),('id_expiry_date','انتهاء الإقامة'),('active','الحالة')],'state':'employees'},
 'attendance':{'roles':('admin','hr','employee'),'permission':'attendance.read','fields':[('id','المعرف'),('name','الموظف'),('day','التاريخ'),('arrival','الحضور'),('departure','الانصراف')],'state':'attendance'},
 'contracts':{'roles':('admin','hr','employee'),'permission':'contracts.read','fields':[('id','المعرف'),('name','الموظف'),('kind','النوع'),('start','البداية'),('end','النهاية'),('reference','المرجع')],'state':'contracts'},
 'leave':{'roles':('admin','hr','employee'),'permission':'leave.read','fields':[('id','المعرف'),('name','الموظف'),('start','البداية'),('end','النهاية'),('days','الأيام'),('status','الحالة')],'state':'requests'},
 'payroll':{'roles':('admin','finance'),'permission':None,'fields':[('id','المعرف'),('period','الفترة'),('employees','الموظفون'),('net','الإجمالي الأولي'),('status','الحالة')],'state':'payroll'},
}


def dataset(c,u,d,*,export=False):
    if not isinstance(u,dict):u=dict(u)
    import access
    name=d.get('resource');spec=DATASETS.get(name)
    if not spec:raise core.Error('مجموعة البيانات غير متاحة')
    core.require(u,*spec['roles']);p=_restricted(c,u)
    if p and (not spec['permission'] or spec['permission'] not in access.allowed(c,u,p)):raise access.Denied('مجموعة البيانات خارج صلاحياتك')
    search=text_search.normalize(_text(d.get('search',''),120));department=_text(d.get('department',''),120)
    hospital_ids=None
    if d.get('hospital') not in (None,'',0):
        import hospitals as _hosp
        _hrow=_hosp.require_visible(c,u,_int(d['hospital'],1,2**63-1))
        hospital_ids={r[0] for r in c.execute('SELECT employee FROM employee_hospital WHERE org=? AND hospital=?',(u['org'],_hrow['id']))}
    page=_int(d.get('page',0),0,100000);size=_int(d.get('size',25),5,100)
    direction=_choice(d.get('direction','asc'),('asc','desc'));fields=list(spec['fields'])
    if name=='employees' and not p and u['role'] in ('admin','finance'):fields += [('base','الراتب الأساسي'),('allowance','البدلات')]
    keys=[k for k,_ in fields];sort=d.get('sort','name' if 'name' in keys else keys[0])
    if sort not in [k for k in keys if k not in ('title','branch','hospital','hospital_department','contract_start','id_expiry_date')]:raise core.Error('عمود فرز غير مسموح')
    selected=d.get('columns',keys)
    if not isinstance(selected,list) or not selected or any(not isinstance(x,str) for x in selected) or len(selected)!=len(set(selected)) or any(k not in keys for k in selected):raise core.Error('أعمدة العرض أو التصدير غير مسموحة')
    start=d.get('start','');end=d.get('end','')
    if start or end:
        try:
            a=core.date_value(start,'start','من تاريخ');b=core.date_value(end,'end','إلى تاريخ')
            if a>b or (b-a).days>366:raise ValueError()
        except (ValueError,TypeError):raise core.Error('نطاق التاريخ: النهاية بعد البداية وبحد أقصى 367 يومًا',field='end')
    active=_choice(d.get('status','all'),('all','active','archived')) if name=='employees' else 'all'
    totals={}
    if name=='employees':
        where='e.org=?';args=[u['org']];joins=access.JOINS if p else ''
        if p:
            clause,values=access.scope(p);where+=clause;args+=values
        import role_scope
        scope=role_scope.scope_employee_ids(c,u,permission=('employees.view','accounts.manage'))
        if scope is not None:
            if not scope:where+=' AND 1=0'
            else:
                where+=' AND e.id IN (%s)'%(','.join('?'*len(scope)))
                args+=sorted(scope)
        if 'identity' in d:where+=' AND e.id=?';args.append(_int(d['identity'],1,2**63-1))
        if active!='all':where+=' AND e.active=?';args.append(int(active=='active'))
        if department:where+=' AND e.department=?';args.append(department)
        if hospital_ids is not None:
            if not hospital_ids:where+=' AND 1=0'
            else:
                where+=' AND e.id IN (%s)'%(','.join('?'*len(hospital_ids)));args+=sorted(hospital_ids)
        residency=_choice(d.get('residency',''),('','expired','7','30','60','90','soon','valid')) if name=='employees' else ''
        if residency:
            import employee_details as _ed
            _today=dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).date()
            _ids=[]
            for _eid,_raw in _ed.expiry_map(c,u['org']).items():
                try:_days=(dt.date.fromisoformat(_raw)-_today).days
                except ValueError:continue
                _bucket=_ed.residency_bucket(_days)
                if residency=='soon' and _days<=90:_ids.append(_eid)
                elif residency=='valid' and _days>90:_ids.append(_eid)
                elif _bucket==residency:_ids.append(_eid)
            if not _ids:where+=' AND 1=0'
            else:
                where+=' AND e.id IN (%s)'%(','.join('?'*len(_ids)));args+=sorted(_ids)
        limit=5001 if export else size;offset=0 if export else page*size
        stored=[k for k in keys if k not in ('title','branch','hospital','hospital_department','contract_start','id_expiry_date')]
        if search:
            # LIKE cannot fold Arabic variants (أ/ة/ى, diacritics, tatweel):
            # SQL keeps tenant/scope/filter authority, Python matches the
            # normalized text over light candidate columns, then only the
            # requested page of full rows is fetched, in sorted order.
            extra=',e.base,e.allowance' if 'base' in keys else ''
            matched=[r for r in c.execute('SELECT e.id,e.name,e.number,e.department'+extra+' FROM employees e'+joins+' WHERE '+where+' ORDER BY e.'+sort+' '+direction.upper()+',e.id',args) if text_search.matches(search,r['name'],r['number'],r['department'])]
            total=len(matched)
            if 'base' in keys:totals={'base':sum(r['base'] or 0 for r in matched),'allowance':sum(r['allowance'] or 0 for r in matched)}
            page_ids=[r['id'] for r in matched[offset:offset+limit]]
            rows=[]
            if page_ids:
                by_id={r['id']:dict(r) for r in c.execute('SELECT '+','.join('e.'+k for k in stored)+' FROM employees e WHERE e.org=? AND e.id IN (%s)'%(','.join('?'*len(page_ids))),(u['org'],*page_ids))}
                rows=[by_id[i] for i in page_ids if i in by_id]
        else:
            total=c.execute('SELECT count(*) FROM employees e'+joins+' WHERE '+where,args).fetchone()[0]
            if 'base' in keys:
                sums=c.execute('SELECT COALESCE(sum(e.base),0),COALESCE(sum(e.allowance),0) FROM employees e'+joins+' WHERE '+where,args).fetchone();totals={'base':sums[0],'allowance':sums[1]}
            rows=[dict(r) for r in c.execute('SELECT '+','.join('e.'+k for k in stored)+' FROM employees e'+joins+' WHERE '+where+' ORDER BY e.'+sort+' '+direction.upper()+',e.id LIMIT ? OFFSET ?',(*args,limit,offset))]
        import employee_details as _ed2
        _expiries=_ed2.expiry_map(c,u['org'])
        # Batched enrichment: 2 queries per 400-row chunk instead of
        # 2 per row (export of 1600 was 3200 queries).
        _assign={};_contract={}
        _ids=[r['id'] for r in rows]
        for _i in range(0,len(_ids),400):
            _chunk=_ids[_i:_i+400];_marks=','.join('?'*len(_chunk))
            for a in c.execute('SELECT a.employee,p.title,b.name AS branch FROM org_assignments a JOIN positions p ON p.org=a.org AND p.id=a.position JOIN departments dep ON dep.org=p.org AND dep.id=p.department JOIN branches b ON b.org=dep.org AND b.id=dep.branch WHERE a.org=? AND a.employee IN (%s)'%_marks,(u['org'],*_chunk)):
                _assign[a['employee']]=(a['title'],a['branch'])
            for ct in c.execute('SELECT employee,min(start) AS s FROM contracts WHERE org=? AND employee IN (%s) GROUP BY employee'%_marks,(u['org'],*_chunk)):
                _contract[ct['employee']]=ct['s']
        for r in rows:
            r['title'],r['branch']=_assign.get(r['id'],(None,None))
            r['contract_start']=_contract.get(r['id'])
            r['id_expiry_date']=_expiries.get(r['id'])
        try:
            _hmap={r[0]:(r[1],r[2]) for r in c.execute('SELECT eh.employee,h.name,d.name FROM employee_hospital eh JOIN hospitals h ON h.org=eh.org AND h.id=eh.hospital LEFT JOIN hospital_departments d ON d.org=eh.org AND d.id=eh.hospital_department WHERE eh.org=?',(u['org'],))}
        except Exception:
            _hmap={}
        for r in rows:
            r['hospital'],r['hospital_department']=_hmap.get(r['id'],(None,None))
        _photos=_ed2.photo_map(c,u['org'])
        for r in rows:
            # Finance/payroll do not need other employees' photos.
            _dir_ok=u['role'] in ('admin','hr') or r['id']==u.get('employee')
            if not _dir_ok and u['role']=='employee':
                import permissions as _perm
                _dir_ok='employees.view' in _perm.grants_for(c,u)
            r['photo']=_photos.get(r['id'],'') if _dir_ok else ''
    elif p:
        # Restricted profiles keep the exact restricted snapshot scope.
        state=core.snapshot(c,u)
        lookup={'attendance':'attendance','contracts':'contracts','leave':'requests'};raw=state.get(lookup.get(name,''),[])
        if department:
            allowed={e['id'] for e in state.get('employees',[]) if e.get('department')==department}
            raw=[r for r in raw if r.get('employee') in allowed]
        rows=[{k:r.get(k) for k in keys} for r in raw]
        if search:rows=[r for r in rows if any(search in text_search.normalize(v) for v in r.values())]
        if start:
            date_key='day' if name=='attendance' else 'start' if name in ('contracts','leave') else 'period'
            rows=[r for r in rows if (r.get(date_key) or '')[:10]>=(start[:7] if name=='payroll' else start) and (r.get(date_key) or '')[:10]<=(end[:7] if name=='payroll' else end)]
        rows.sort(key=lambda r:(r.get(sort) is None,r.get(sort) if isinstance(r.get(sort),(int,float)) else str(r.get(sort) or '')),reverse=direction=='desc');total=len(rows)
        if name=='payroll':totals={'net':sum(r.get('net') or 0 for r in rows)}
        rows=rows[:5001] if export else rows[page*size:(page+1)*size]
    else:
        # Direct scoped SQL with real pagination. This replaces a full
        # core.snapshot() (every section/producer) per dataset call --
        # measured 195,857 queries / 65s for one leave page on the
        # synthetic 1600-employee database. Scope is exactly
        # role_scope.scope_employee_ids (self / subtree / grant scope /
        # all), the same set snapshot filtering applied.
        import role_scope
        _grants=None;_payroll_proxy=False
        if u['role']=='employee':
            import permissions
            _grants=permissions.grants_for(c,u)
            # Preserve snapshot scope exactly: a payroll-granted
            # employee ran producers as finance, whose people/time
            # producers return no leave/attendance/contracts rows.
            _payroll_proxy=bool(_grants) and any(
                perm.startswith('payroll') or perm=='adjustments.manage'
                for perm in _grants)
        _perm={'attendance':'attendance.manage','leave':'approvals.act',
               'payroll':('payroll.view','payroll.edit','payroll.approve'),
               'contracts':'employees.view'}.get(name)
        scope=role_scope.scope_employee_ids(c,u,_grants=_grants,permission=_perm)
        cols={'leave':('r.id','e.name','r.start','r.end','r.days','r.status'),
              'attendance':('t.id','e.name','t.day','t.arrival','t.departure'),
              'contracts':('t.id','e.name','t.kind','t.start','t.end','t.reference'),
              'payroll':('p.id','p.period','COUNT(l.employee)','COALESCE(SUM(l.net),0)','p.status')}[name]
        expr=dict(zip(keys,cols))
        if name=='payroll':
            base='FROM payroll p LEFT JOIN payroll_lines l ON l.run=p.id AND l.org=p.org'
            where='p.org=?';args=[u['org']];emp_col=None;date_col='p.period'
            if department:where+=' AND 1=0'  # payroll rows carry no employee; prior contract
            if hospital_ids is not None:
                if not hospital_ids:where+=' AND 1=0'
                else:
                    where+=' AND (l.employee IS NULL OR l.employee IN (%s))'%(','.join('?'*len(hospital_ids)));args+=sorted(hospital_ids)
        else:
            table={'leave':'requests r','attendance':'attendance t','contracts':'contracts t'}[name]
            alias=table.split()[1]
            base=f'FROM {table} JOIN employees e ON e.org={alias}.org AND e.id={alias}.employee'
            where=f'{alias}.org=?';args=[u['org']];emp_col=f'{alias}.employee'
            date_col={'leave':'r.start','attendance':'t.day','contracts':'t.start'}[name]
            if department:where+=' AND e.department=?';args.append(department)
            if hospital_ids is not None:
                if not hospital_ids:where+=' AND 1=0'
                else:
                    where+=f' AND {emp_col} IN (%s)'%(','.join('?'*len(hospital_ids)));args+=sorted(hospital_ids)
        if _payroll_proxy:where+=' AND 1=0'
        if scope is not None and emp_col:
            if not scope:where+=' AND 1=0'
            else:
                where+=f' AND {emp_col} IN (%s)'%(','.join('?'*len(scope)))
                args+=sorted(scope)
        if start:
            if name=='payroll':
                where+=' AND substr(p.period,1,7)>=? AND substr(p.period,1,7)<=?';args+=[start[:7],end[:7]]
            else:
                where+=f' AND substr({date_col},1,10)>=? AND substr({date_col},1,10)<=?';args+=[start,end]
        select=','.join(f'{expr[k]} AS {k}' for k in keys)
        group=' GROUP BY p.id,p.period,p.status' if name=='payroll' else ''
        if search:
            # Arabic folding cannot run in SQL: light dataset columns
            # only, scope/filter authority stays in SQL, page sliced
            # after matching (same approach as employees dataset).
            rows=[dict(r) for r in c.execute(f'SELECT {select} {base} WHERE {where}{group}',args)]
            rows=[r for r in rows if any(search in text_search.normalize(v) for v in r.values())]
            rows.sort(key=lambda r:(r.get(sort) is None,r.get(sort) if isinstance(r.get(sort),(int,float)) else str(r.get(sort) or '')),reverse=direction=='desc');total=len(rows)
            if name=='payroll':totals={'net':sum(r.get('net') or 0 for r in rows)}
            rows=rows[:5001] if export else rows[page*size:(page+1)*size]
        else:
            count_base='FROM payroll p' if name=='payroll' else base
            total=c.execute(f'SELECT count(*) {count_base} WHERE {where}',args).fetchone()[0]
            if name=='payroll':
                totals={'net':c.execute(f'SELECT COALESCE(SUM(l.net),0) {base} WHERE {where}',args).fetchone()[0]}
            limit=5001 if export else size;offset=0 if export else page*size
            order=f"ORDER BY ({expr[sort]} IS NULL) {'DESC' if direction=='desc' else 'ASC'},{expr[sort]} {direction.upper()},{expr['id']} DESC"
            rows=[dict(r) for r in c.execute(f'SELECT {select} {base} WHERE {where}{group} {order} LIMIT ? OFFSET ?',(*args,limit,offset))]
    if export and total>5000:raise core.Error('التصدير يتجاوز 5000 سجل؛ قلّص الفلاتر')
    core.audit(c,u,'ui.dataset.exported' if export else 'ui.dataset.read',{'resource':name,'count':len(rows),'columns':selected})
    return {'resource':name,'columns':[{'key':k,'label':label,'type':'money' if k in ('base','allowance','net') else 'number' if k in ('id','days','employees') else 'text'} for k,label in fields if k in selected],'rows':[{**{k:r[k] for k in selected},**({'photo':r.get('photo','')} if name=='employees' else {})} for r in rows],'total':total,'page':page,'size':size,'totals':{k:v for k,v in totals.items() if k in selected},'brand':brand(c,u)}


def employee_profile(c,u,d):
    """Profile lookup reuses the exact directory role, tenant and scope policy."""
    identity=_int(d.get('id'),1,2**63-1)
    result=dataset(c,u,{'resource':'employees','identity':identity})
    if not result['rows']:raise core.Error('الملف غير متاح ضمن صلاحيات الحساب')
    # People section only (assignments/contracts live there); a full
    # snapshot ran every producer for one profile lookup. The profile
    # shows this employee's documents instead of the archiving log;
    # employee_history rows stay in the database and on the archived
    # employees page, they are just not part of the profile payload.
    visible=core.snapshot_section(c,u,'people')
    import documents, employee_details
    try:full=employee_details.read(c,u,{'id':identity})
    except core.Error:full=None
    # Restricted access profiles never gain document management here;
    # their POST routes are fenced by access.guard as well.
    can_manage=(not _restricted(c,u)
                and documents.can_manage(c,u,identity))
    return {'employee':result['rows'][0],'full':full,
            'assignment':next((r for r in visible.get('org_assignments',[]) if r['employee']==identity),None),
            'contracts':[r for r in visible.get('contracts',[]) if r['employee']==identity],
            'documents':(documents.list_for_employee(c,u,identity)
                         if can_manage else []),
            'can_manage_documents':can_manage}


def search(c,u,d):
    q=text_search.normalize(_text(d.get('query',''),100))
    if len(q)<2:return {'results':[]}
    import role_scope
    pages=set(role_scope.allowed_pages(c,u)) if not _restricted(c,u) else None
    # Employees/departments/positions all live in the people section;
    # global search must not run every state producer per keystroke.
    state=core.snapshot_section(c,u,'people');result=[]
    for e in state.get('employees',[]):
        if q in text_search.normalize(str(e.get('name',''))+' '+str(e.get('number',''))):result.append({'type':'employee','id':e['id'],'title':e['name'],'detail':e.get('department',''),'page':'employees'})
        if len(result)>=12:break
    departments=sorted({e['department'] for e in state.get('employees',[]) if e.get('department') and q in text_search.normalize(e['department'])})
    result += [{'type':'department','title':v,'detail':'','page':'employees'} for v in departments[:5]]
    for position in state.get('positions',[]):
        title=position.get('title') or position.get('name') or ''
        if q in text_search.normalize(title):result.append({'type':'position','title':title,'detail':'','page':'structure'})
    if pages is not None:result=[r for r in result if r.get('page') in pages]
    return {'results':result[:20]}



def dashboard(c,u,d,*,_state=None):
    import access
    state=core.snapshot(c,u) if _state is None else _state;p=_restricted(c,u)
    # Role boards derive from the real org chart: a supervisor has direct
    # reports; a manager manages at least one supervisor. HR/finance lead a
    # function, so they also get the managers board. No schema change.
    direct=[];subtree=[];children={}
    if u['employee'] is not None and not p:
        direct=[r[0] for r in c.execute('SELECT employee FROM org_assignments WHERE org=? AND manager=?',(u['org'],u['employee']))]
        for emp,mgr in c.execute('SELECT employee,manager FROM org_assignments WHERE org=? AND manager IS NOT NULL',(u['org'],)):
            children.setdefault(mgr,[]).append(emp)
        seen=set();queue=list(direct)
        while queue:
            cur=queue.pop()
            if cur in seen:continue
            seen.add(cur);queue.extend(children.get(cur,[]))
        subtree=sorted(seen)
    supervisor=bool(direct)
    # Derived from the org-chart map already loaded above (was one
    # query per direct report).
    manager_level=any(x in children for x in direct)
    if p:allowed=['restricted']
    elif u['role']=='admin':allowed=['executive','hr','hr_manager','finance','managers','supervisors','employees','it']
    else:
        allowed=[]
        import role_scope
        persona=role_scope.persona(c,u)
        if persona in ('hr','hr_manager','finance','payroll'):
            allowed.append('finance' if persona=='payroll' else persona)
        if persona=='manager' or manager_level or u['role'] in ('hr','finance'):allowed.append('managers')
        if persona in ('supervisor','manager') or supervisor:allowed.append('supervisors')
        if persona in ('employee','supervisor','manager'):allowed.append('employees')
    view={'manager':'supervisors','employee':'employees'}.get(d.get('view','default'),d.get('view','default'))
    if view=='default':view=allowed[0]
    if view not in allowed:raise access.Denied('لوحة التحكم خارج صلاحياتك')
    employees=state.get('employees',[]);team=[]
    scope_ids=None
    if view in ('managers','supervisors'):
        team=[dict(r) for r in c.execute('SELECT e.id,e.number,e.name,e.department,e.active FROM employees e JOIN org_assignments a ON a.org=e.org AND a.employee=e.id WHERE e.org=? AND a.manager=? ORDER BY e.name',(u['org'],u['employee']))] if u['employee'] is not None else []
        if view=='supervisors':employees=team;scope_ids={e['id'] for e in team}
        elif u['role']=='employee':
            scope_ids=set(subtree)
            employees=[dict(r) for r in c.execute('SELECT id,number,name,department,active FROM employees WHERE org=? AND id IN (%s) ORDER BY name'%(','.join('?'*len(subtree)) or 'NULL'),(u['org'],*subtree))] if subtree else []
    metrics=[]
    people_label={'supervisors':'أعضاء الفريق المباشر','managers':'الموظفون ضمن النطاق'}.get(view,'الموظفون النشطون')
    if view!='employees' and (not p or 'directory.read' in access.allowed(c,u,p)):metrics.append({'key':'people','label':people_label,'value':sum(bool(e.get('active')) for e in employees),'unit':'count','page':'employees'})
    reqs=state.get('requests',[])
    if scope_ids is not None:reqs=[r for r in reqs if r.get('employee') in scope_ids]
    if view in ('executive','hr','hr_manager','employees','managers','supervisors'):
        metrics.append({'key':'requests','label':'طلبات الإجازة المعلقة','value':sum(r.get('status')=='pending' for r in reqs),'unit':'count','page':'leave'})
    if view=='employees':
        metrics.append({'key':'leave','label':'أيام إجازة معتمدة','value':sum(r.get('days') or 0 for r in reqs if r.get('status')=='approved'),'unit':'count','page':'leave'})
    if view in ('managers','supervisors','employees'):
        today=dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).date().isoformat()
        att=state.get('attendance',[])
        if scope_ids is not None:att=[r for r in att if r.get('employee') in scope_ids]
        metrics.append({'key':'attendance','label':'حضور اليوم','value':sum((r.get('day') or '')[:10]==today for r in att),'unit':'count','page':'attendance'})
    if view in ('executive','finance','hr_manager'):
        runs=state.get('payroll',[]);period=max((r['period'] for r in runs),default='')
        metrics.append({'key':'payroll','label':'صافي أحدث مسير أولي','value':sum(r['net'] for r in runs if r['period']==period),'unit':'money','period':period,'page':'payroll'})
    if view=='restricted':metrics.append({'key':'services','label':'الصلاحيات الممنوحة','value':len(p['permissions']),'unit':'count','page':'home'})
    task_rows=state.get('work_tasks',state.get('tasks',[]))
    metrics.append({'key':'tasks','label':'المهام المفتوحة المتاحة','value':sum(r.get('status') not in ('closed','completed','cancelled') for r in task_rows),'unit':'count','page':'tasks'})
    departments={}
    for e in employees:
        if e.get('active'):departments[e.get('department') or 'غير محدد']=departments.get(e.get('department') or 'غير محدد',0)+1
    import employee_details
    residency=employee_details.residency_alerts(c,u)
    if view in ('executive','hr','hr_manager','managers','supervisors','employees'):
        metrics.append({'key':'residency','label':'إقامات منتهية أو تنتهي خلال 90 يومًا','value':len(residency),'unit':'count','page':'employees'})
    notices=[*({'message':a['message'],'at':a['expiry'],'read_at':None} for a in residency),*state.get('approval_notices',[]),*state.get('automation_notices',[])]
    result={'view':view,'allowed_views':allowed,'role':u['role'],'is_supervisor':supervisor,'is_manager':bool(manager_level or u['role'] in ('hr','finance')),'manager':supervisor,'metrics':metrics,'departments':[{'name':k,'value':v} for k,v in sorted(departments.items(),key=lambda x:(-x[1],x[0]))],'team':team,'notifications':notices[:8],'residency_alerts':residency[:8],'tasks':task_rows[:8],'requests':reqs[:6],'payroll':state.get('payroll',[])[:6] if view in ('executive','finance','hr_manager') else [],'currency':'SAR','source':'authorized live database snapshot','production_approved':False}
    if view=='it':
        import observability
        result['technical']=observability.status(c,u)
    return result

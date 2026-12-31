"""Versioned informational request forms; no payroll or statutory side effects."""
import json, datetime as dt, re, hashlib
import core, custom_routes, portal, approvals, documents, access
SCHEMA='''
CREATE TABLE IF NOT EXISTS flex_forms(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),name TEXT NOT NULL,description TEXT NOT NULL,fields TEXT NOT NULL,steps TEXT NOT NULL,version INTEGER NOT NULL DEFAULT 1,enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),name_en TEXT NOT NULL DEFAULT '',icon TEXT NOT NULL DEFAULT 'file-text',color TEXT NOT NULL DEFAULT '#2563eb',eligibility TEXT NOT NULL DEFAULT '{}',UNIQUE(org,id),UNIQUE(org,name));
CREATE TABLE IF NOT EXISTS flex_requests(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,form_id INTEGER NOT NULL,employee INTEGER NOT NULL,creator INTEGER NOT NULL REFERENCES users(id),definition TEXT NOT NULL,answers TEXT NOT NULL,route TEXT NOT NULL,stage INTEGER NOT NULL DEFAULT 1,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(org,id),FOREIGN KEY(org,form_id) REFERENCES flex_forms(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS flex_decisions(org INTEGER NOT NULL,request_id INTEGER NOT NULL,stage INTEGER NOT NULL,actor INTEGER NOT NULL REFERENCES users(id),actor_employee INTEGER,decision TEXT NOT NULL CHECK(decision IN ('approved','rejected')),note TEXT NOT NULL,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,request_id,stage),FOREIGN KEY(org,request_id) REFERENCES flex_requests(org,id));
CREATE TABLE IF NOT EXISTS flex_attachments(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,request_id INTEGER NOT NULL,field_key TEXT NOT NULL,filename TEXT NOT NULL,content BLOB NOT NULL,sha256 TEXT NOT NULL,UNIQUE(org,request_id,field_key),FOREIGN KEY(org,request_id) REFERENCES flex_requests(org,id));
'''
TYPES={'text','textarea','integer','money','date','time','select','multiselect','boolean','employee','department','attachment'}
STEP_ROLES=('admin','hr','hr_manager','finance','payroll','manager','supervisor')
def dump(x):return json.dumps(x,ensure_ascii=False)
def _ensure(c):
    # Probe inside a savepoint: on PostgreSQL the sqlite_master query
    # fails and would otherwise abort the whole transaction (25P02),
    # breaking every later query in the request.
    try:
        c.execute('SAVEPOINT flex_ensure')
        try:
            cols=[r[1] for r in c.execute('PRAGMA table_info(flex_forms)')] if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='flex_forms'").fetchone() else []
        except Exception:
            c.execute('ROLLBACK TO flex_ensure')
            c.execute('RELEASE flex_ensure')
            return  # PostgreSQL columns are added by the additive migration
        c.execute('RELEASE flex_ensure')
    except Exception:
        return
    for col,ddl in (('name_en',"TEXT NOT NULL DEFAULT ''"),('icon',"TEXT NOT NULL DEFAULT 'file-text'"),('color',"TEXT NOT NULL DEFAULT '#2563eb'"),('eligibility',"TEXT NOT NULL DEFAULT '{}'")):
        if cols and col not in cols:
            try:c.execute(f'ALTER TABLE flex_forms ADD COLUMN {col} {ddl}')
            except Exception:pass
STRING_LABELS={'name':'الاسم','description':'الوصف','reason':'السبب','note':'الملاحظات','reference':'المرجع','facts':'الوقائع','response':'الرد','name_en':'الاسم بالإنجليزية','icon':'الأيقونة','color':'اللون','label':'عنوان الحقل'}
def string(v,maxlen,required=True,field=None,label=None):
    label=label or STRING_LABELS.get(field,'النص')
    if not isinstance(v,str) or (required and not v.strip()):
        raise core.Error(f'{label}: حقل مطلوب',field=field)
    if len(v.strip())>maxlen:
        raise core.Error(f'{label}: الحد الأقصى {maxlen} حرفًا (أدخلت {len(v.strip())})',field=field)
    return v.strip()
def org_name(c,u,d):
    core.require(u,'admin');name=string(d.get('name'),150,field='name');c.execute('UPDATE organizations SET name=? WHERE id=?',(name,u['org']));core.audit(c,u,'organization.name.updated',{});return u['org']
def validate_fields(fields):
    if not isinstance(fields,list) or not 1<=len(fields)<=20:raise core.Error('اختر من حقل واحد إلى عشرين حقلًا')
    result=[];keys=set()
    for f in fields:
        if not isinstance(f,dict):raise core.Error('حقول النموذج: كل حقل يحتاج مفتاحًا وعنوانًا ونوعًا',field='fields')
        k=f.get('key');t=f.get('type');required=f.get('required')
        if not isinstance(k,str) or not re.fullmatch('[a-z][a-z0-9_]{0,31}',k) or k in keys or t not in TYPES or type(required) is not bool:raise core.Error('تعريف الحقل: المفتاح إنجليزي يبدأ بحرف (حتى 32) وغير مكرر، مع نوع صحيح وتحديد الإلزام',field='fields')
        keys.add(k);item={'key':k,'label':string(f.get('label'),100),'type':t,'required':required}
        if t in ('select','multiselect'):
            opts=f.get('options');
            if not isinstance(opts,list) or not 1<=len(opts)<=30:raise core.Error('خيارات الحقل: من خيار واحد إلى 30 خيارًا',field='fields')
            opts=[string(x,100) for x in opts]
            if len(set(opts))!=len(opts):raise core.Error('خيارات مكررة')
            item['options']=opts
        show=f.get('show_if')
        if show is not None:
            if not isinstance(show,dict) or show.get('field') not in keys or 'equals' not in show:raise core.Error('شرط ظهور الحقل: اختر حقلًا سابقًا وقيمة للمقارنة',field='fields')
            item['show_if']={'field':show['field'],'equals':show['equals']}
        result.append(item)
    return result
def validate_steps(c,u,steps):
    if not isinstance(steps,list) or not 1<=len(steps)<=8:raise core.Error('اختر من مرحلة واحدة إلى ثماني مراحل')
    users={x['id'] for x in custom_routes.active_users(c,u['org'])};result=[]
    for s in steps:
        if not isinstance(s,dict):raise core.Error('مراحل الاعتماد: كل مرحلة تحتاج جهة مراجعة صحيحة',field='steps')
        t=s.get('type');v=s.get('value')
        if t=='manager':item={'type':t}
        elif t=='role' and v in STEP_ROLES:item={'type':t,'value':v}
        elif t=='user' and type(v) is int and v in users:item={'type':t,'value':v}
        else:raise core.Error('جهة المراجعة: اختر المدير أو دورًا أو مستخدمًا نشطًا',field='steps')
        cond=s.get('condition')
        if cond is not None:
            if not isinstance(cond,dict) or cond.get('op') not in ('gt','gte','lt','lte','eq','neq') or not isinstance(cond.get('field'),str) or 'value' not in cond:raise core.Error('شرط المرحلة: اختر حقلًا وعامل مقارنة وقيمة',field='steps')
            item['condition']={'field':cond['field'],'op':cond['op'],'value':cond['value']}
        auto=s.get('auto')
        if auto is not None:
            if auto not in ('approved','rejected'):raise core.Error('القرار التلقائي: اختر اعتماد أو رفض',field='steps')
            item['auto']=auto
        esc=s.get('escalate_days')
        if esc is not None:
            if type(esc) is not int or not 1<=esc<=90:raise core.Error('مدة التصعيد: بين 1 و90 يومًا',field='steps')
            item['escalate_days']=esc
        result.append(item)
    return result
def definition(r):
    d=dict(r);d['fields']=json.loads(r['fields']);d['steps']=json.loads(r['steps'])
    try:d['eligibility']=json.loads(d.get('eligibility') or '{}')
    except ValueError:d['eligibility']={}
    return d
def _can_manage(c,u):
    import permissions, role_scope
    return role_scope.persona(c,u) in ('admin','hr','hr_manager') or permissions.has(c,u,'requests.manage')
def eligible(c,u,form):
    import role_scope
    e=form.get('eligibility') or {}
    if not e or e.get('mode','all')=='all':return True
    if e.get('mode')=='roles':return role_scope.persona(c,u) in (e.get('roles') or [])
    if e.get('mode')=='employees':return u['employee'] in (e.get('employees') or [])
    if e.get('mode')=='departments':
        row=c.execute('SELECT department FROM employees WHERE org=? AND id=?',(u['org'],u['employee'])).fetchone()
        return bool(row) and row[0] in (e.get('departments') or [])
    return False
def _validate_eligibility(e):
    if e is None:return {}
    if not isinstance(e,dict):raise core.Error('أهلية التقديم: اختر الجميع أو أدوارًا أو موظفين أو أقسامًا',field='eligibility')
    mode=e.get('mode','all')
    if mode=='all':return {'mode':'all'}
    if mode=='roles':
        roles=e.get('roles') or []
        if not roles or any(r not in ('employee','supervisor','manager','hr','hr_manager','finance','payroll','admin') for r in roles):raise core.Error('أدوار الأهلية: اختر دورًا واحدًا على الأقل من الأدوار الثمانية',field='eligibility')
        return {'mode':mode,'roles':roles}
    if mode=='employees':
        emps=e.get('employees') or []
        if not emps or any(type(x) is not int for x in emps):raise core.Error('موظفو الأهلية: اختر موظفًا واحدًا على الأقل',field='eligibility')
        return {'mode':mode,'employees':emps}
    if mode=='departments':
        deps=e.get('departments') or []
        if not deps or any(not isinstance(x,str) or not x.strip() for x in deps):raise core.Error('أقسام الأهلية: اكتب قسمًا واحدًا على الأقل',field='eligibility')
        return {'mode':mode,'departments':[x.strip() for x in deps]}
    raise core.Error('أهلية التقديم: اختر الجميع أو أدوارًا أو موظفين أو أقسامًا',field='eligibility')
def save(c,u,d):
    _ensure(c)
    if not _can_manage(c,u):raise core.Error('إنشاء الطلبات المخصصة لمدير النظام أو الموارد البشرية')
    name=string(d.get('name'),100,field='name');desc=string(d.get('description',''),500,False,field='description');fields=validate_fields(d.get('fields'));steps=validate_steps(c,u,d.get('steps'));i=d.get('id');enabled=d.get('enabled',True)
    if type(enabled) is not bool:raise core.Error('حالة النموذج: اختر مفعّل أو متوقف',field='enabled')
    name_en=string(d.get('name_en',''),100,False,field='name_en');icon=string(d.get('icon','file-text'),40,False,field='icon') or 'file-text';color=string(d.get('color','#2563eb'),20,False,field='color') or '#2563eb'
    if not re.fullmatch(r'#[0-9a-fA-F]{6}',color):raise core.Error('لون النموذج: اختر لونًا بصيغة #RRGGBB',field='color')
    eligibility=dump(_validate_eligibility(d.get('eligibility')))
    if i is None:i=c.execute('INSERT INTO flex_forms(org,name,description,fields,steps,enabled,name_en,icon,color,eligibility) VALUES (?,?,?,?,?,?,?,?,?,?)',(u['org'],name,desc,dump(fields),dump(steps),int(enabled),name_en,icon,color,eligibility)).lastrowid
    else:
        if type(i) is not int or c.execute('UPDATE flex_forms SET name=?,description=?,fields=?,steps=?,enabled=?,name_en=?,icon=?,color=?,eligibility=?,version=version+1 WHERE org=? AND id=? AND version=?',(name,desc,dump(fields),dump(steps),int(enabled),name_en,icon,color,eligibility,u['org'],i,d.get('version'))).rowcount!=1:raise core.Error('النموذج غير موجود أو تم تعديله؛ أعد تحميل الصفحة')
    core.audit(c,u,'flex.form.saved',{'id':i});return i

EXAMPLES=[
 {'name':'طلب عهدة','name_en':'Asset request','description':'طلب استلام عهدة أو جهاز','icon':'package','color':'#0f766e','eligibility':{'mode':'all'},
  'fields':[{'key':'item','label':'العهدة المطلوبة','type':'text','required':True},{'key':'reason','label':'سبب الطلب','type':'textarea','required':True},{'key':'needed_by','label':'تاريخ الحاجة','type':'date','required':False}],
  'steps':[{'type':'manager'},{'type':'role','value':'hr'}]},
 {'name':'طلب خطاب تعريف','name_en':'Employment letter','description':'طلب خطاب تعريف بالراتب أو بالعمل','icon':'file-text','color':'#2563eb','eligibility':{'mode':'all'},
  'fields':[{'key':'letter_type','label':'نوع الخطاب','type':'select','required':True,'options':['تعريف بالعمل','تعريف بالراتب']},{'key':'addressed_to','label':'موجه إلى','type':'text','required':True}],
  'steps':[{'type':'role','value':'hr'}]},
 {'name':'طلب تغيير وردية','name_en':'Shift change','description':'طلب تغيير وردية العمل','icon':'clock','color':'#b45309','eligibility':{'mode':'all'},
  'fields':[{'key':'current_shift','label':'الوردية الحالية','type':'text','required':True},{'key':'wanted_shift','label':'الوردية المطلوبة','type':'text','required':True},{'key':'from_date','label':'اعتبارًا من','type':'date','required':True},{'key':'reason','label':'السبب','type':'textarea','required':False}],
  'steps':[{'type':'manager'},{'type':'role','value':'hr'}]},
]
def examples(c,u,d=None):
    _ensure(c)
    if not _can_manage(c,u):raise core.Error('إنشاء الطلبات المخصصة لمدير النظام أو الموارد البشرية')
    created=[]
    for ex in EXAMPLES:
        if c.execute('SELECT 1 FROM flex_forms WHERE org=? AND name=?',(u['org'],ex['name'])).fetchone():continue
        created.append(save(c,u,{**ex,'enabled':True}))
    core.audit(c,u,'flex.examples.created',{'ids':created});return {'created':created}

def validate_answers(fields,answers):
    if not isinstance(answers,dict) or set(answers)-{f['key'] for f in fields}:raise core.Error('حقول الطلب: أرسل حقول النموذج فقط دون حقول إضافية',field='answers')
    result={};total_bytes=0
    for f in fields:
        k=f['key'];t=f['type'];v=answers.get(k)
        show=f.get('show_if')
        if show and answers.get(show['field'])!=show['equals']:
            continue
        if v is None or v=='':
            if f['required']:raise core.Error(f"{f['label']}: حقل مطلوب",field=k)
            continue
        if t in ('text','textarea'):v=string(v,300 if t=='text' else 2000,f['required'],field=k,label=f['label'])
        elif t=='integer':
            if type(v) is not int or abs(v)>1000000000:raise core.Error(f"{f['label']}: أدخل عددًا صحيحًا بين -1,000,000,000 و1,000,000,000",field=k)
        elif t=='boolean':
            if type(v) is not bool:raise core.Error(f"{f['label']}: اختر نعم أو لا",field=k)
        elif t=='employee':
            if type(v) is not int or v<=0:raise core.Error(f"{f['label']}: اختر موظفًا صحيحًا من القائمة",field=k)
        elif t=='attachment':
            if not isinstance(v,dict) or set(v)!={'filename','content'}:raise core.Error(f"{f['label']}: ارفع ملف PDF صحيحًا",field=k)
            name=v['filename']
            if not isinstance(name,str) or not 1<=len(name)<=100 or re.search(r'[/\\\x00-\x1f\x7f]',name) or not name.lower().endswith('.pdf'):raise core.Error(f"{f['label']}: اسم ملف PDF حتى 100 حرف وينتهي بـ.pdf",field=k)
            total_bytes+=len(documents.decode_pdf(v['content']))
            if total_bytes>documents.MAX_FILE:raise core.Error('إجمالي المرفقات يتجاوز 1 ميغابايت')
        elif t=='date':
            v=core.date_value(v,k,f['label']).isoformat()
        elif t=='select' and v not in f['options']:raise core.Error(f"{f['label']}: اختر قيمة من القائمة",field=k)
        elif t=='multiselect':
            if not isinstance(v,list) or not v or any(x not in f['options'] for x in v):raise core.Error(f"{f['label']}: اختر خيارًا واحدًا على الأقل من القائمة",field=k)
        elif t=='money':
            if isinstance(v,bool) or not isinstance(v,(int,float)) or v<0 or v>100000000:raise core.Error(f"{f['label']}: مبلغ بين 0 و100,000,000",field=k)
        elif t=='time':
            v=core.time_value(v,k,f['label']).strftime('%H:%M')
        elif t=='department':v=string(v,150,f['required'],field=k,label=f['label'])
        result[k]=v
    return result

def _persona_of(c,org,x):
    import role_scope
    return role_scope.persona(c,{**x,'org':org})
def _condition_met(cond,answers,employee_row):
    if not cond:return True
    field=cond['field']
    actual=answers.get(field)
    if field=='department' and employee_row is not None:actual=employee_row['department']
    if isinstance(actual,dict):actual=actual.get('name')
    value=cond['value'];op=cond['op']
    try:
        if op=='gt':return actual is not None and actual>value
        if op=='gte':return actual is not None and actual>=value
        if op=='lt':return actual is not None and actual<value
        if op=='lte':return actual is not None and actual<=value
        if op=='eq':return actual==value
        if op=='neq':return actual!=value
    except TypeError:return False
    return False
def _notify(c,org,recipients,request_id,message,event):
    for uid in set(recipients):
        try:
            c.execute('SAVEPOINT flex_notify')
            try:c.execute('INSERT INTO automation_notices(org,recipient,kind,target,event_key,message) VALUES (?,?,?,?,?,?) ON CONFLICT(org,recipient,kind,target,event_key) DO NOTHING',(org,uid,'flex',request_id,event,message))
            except Exception:c.execute('ROLLBACK TO flex_notify')
            c.execute('RELEASE flex_notify')
        except Exception:pass
def submit(c,u,d):
    _ensure(c)
    e=portal.identity(c,u);r=c.execute('SELECT * FROM flex_forms WHERE org=? AND id=? AND enabled=1 AND version=?',(u['org'],d.get('form_id'),d.get('version'))).fetchone()
    if not r:raise core.Error('النموذج غير متاح أو تم تحديثه')
    f=definition(r)
    if not eligible(c,u,f):raise core.Error('هذا الطلب غير متاح لفئتك')
    answers=validate_answers(f['fields'],d.get('answers'));m=c.execute('SELECT manager FROM org_assignments WHERE org=? AND employee=?',(u['org'],e['id'])).fetchone();manager=m[0] if m else None
    emp_row=c.execute('SELECT * FROM employees WHERE org=? AND id=?',(u['org'],e['id'])).fetchone()
    users=[x for x in custom_routes.active_users(c,u['org']) if x['employee']!=e['id'] and x['id']!=u['id']];route=[]
    for s in f['steps']:
        if not _condition_met(s.get('condition'),answers,emp_row):continue
        t=s['type'];v=s.get('value');candidates=[x['id'] for x in users if (t=='manager' and manager is not None and x['employee']==manager) or (t=='role' and _persona_of(c,u['org'],x)==v) or (t=='user' and x['id']==v)]
        route.append({**s,'ids':candidates})
    if not route:raise core.Error('لا توجد خطوة موافقة منطبقة على هذا الطلب')
    if not custom_routes.feasible([r for r in route if not r.get('auto')],users):raise core.Error('لا يوجد مراجعون مستقلون متاحون لجميع المراحل')
    # Resolve names at submission time. Never accept a client-supplied employee label.
    for field in f['fields']:
        if field['type']=='employee' and field['key'] in answers:
            selected=c.execute('SELECT id,name FROM employees WHERE org=? AND id=? AND active=1',(u['org'],answers[field['key']])).fetchone()
            if not selected:raise core.Error('الموظف المحدد غير متاح في المنشأة')
            answers[field['key']]=dict(selected)
    with approvals.atomic(c):
        i=c.execute('INSERT INTO flex_requests(org,form_id,employee,creator,definition,answers,route) VALUES (?,?,?,?,?,?,?)',(u['org'],r['id'],e['id'],u['id'],dump(f),'{}',dump(route))).lastrowid
        for field in f['fields']:
            key=field['key']
            if field['type']!='attachment' or key not in answers:continue
            file=answers[key];content=documents.decode_pdf(file['content']);digest=hashlib.sha256(content).hexdigest()
            import data_crypto
            encrypted=data_crypto.seal(content,f'flex/{u["org"]}/{i}/{key}',required=True)
            aid=c.execute('INSERT INTO flex_attachments(org,request_id,field_key,filename,content,sha256) VALUES (?,?,?,?,?,?)',(u['org'],i,key,file['filename'],encrypted,digest)).lastrowid
            answers[key]={'id':aid,'filename':file['filename'],'size':len(content),'sha256':digest}
        c.execute('UPDATE flex_requests SET answers=? WHERE org=? AND id=?',(dump(answers),u['org'],i))
        core.audit(c,u,'flex.request.created',{'id':i})
        # Automatic first steps resolve immediately, in order.
        stage=1
        while stage<=len(route) and route[stage-1].get('auto'):
            decision=route[stage-1]['auto']
            c.execute('INSERT INTO flex_decisions(org,request_id,stage,actor,actor_employee,decision,note) VALUES (?,?,?,?,?,?,?)',(u['org'],i,stage,u['id'],None,decision,'قرار تلقائي حسب إعداد نوع الطلب'))
            if decision=='rejected' or stage==len(route):
                c.execute('UPDATE flex_requests SET status=?,stage=? WHERE org=? AND id=?',(decision,stage,u['org'],i))
                _notify(c,u['org'],[u['id']],i,f"طلبك «{f['name']}» {'اعتُمد' if decision=='approved' else 'رُفض'} تلقائيًا",f'auto-{stage}')
                return i
            stage+=1
        if stage>1:c.execute('UPDATE flex_requests SET stage=? WHERE org=? AND id=?',(stage,u['org'],i))
        _notify(c,u['org'],route[stage-1]['ids'],i,f"طلب جديد «{f['name']}» بانتظار موافقتك",f'stage-{stage}')
        return i

def visible(c,u,r,route=None):
    if r['org']!=u['org']:return False
    return bool(r['employee']==u['employee'] or allowed(c,u,r,route or json.loads(r['route'])) or c.execute('SELECT 1 FROM flex_decisions WHERE org=? AND request_id=? AND actor=?',(u['org'],r['id'],u['id'])).fetchone())

def download(c,u,i):
    # A restricted read profile does not inherit attachment access from the base role.
    if access.profile(c,u):raise access.Denied('المرفق غير متاح في صلاحياتك المخصصة')
    r=c.execute('SELECT r.*,a.content,a.field_key FROM flex_attachments a JOIN flex_requests r ON r.org=a.org AND r.id=a.request_id WHERE a.org=? AND a.id=?',(u['org'],i)).fetchone()
    if not r or not visible(c,u,r):raise core.Error('المرفق غير متاح')
    import data_crypto
    core.audit(c,u,'flex.attachment.accessed',{'id':i})
    return data_crypto.open_envelope(r['content'],f'flex/{u["org"]}/{r["id"]}/{r["field_key"]}')

def allowed(c,u,r,route):
    if r['status']!='pending' or r['org']!=u['org'] or r['creator']==u['id'] or r['employee']==u['employee']:return False
    s=route[r['stage']-1]
    import permissions
    if permissions.has(c,u,'approvals.act'):pass
    elif u['id'] not in s['ids'] or (s['type']=='role' and _persona_of(c,u['org'],dict(u))!=s['value']):return False
    if u['id'] not in {x['id'] for x in custom_routes.active_users(c,u['org'])}:return False
    return not c.execute('SELECT 1 FROM flex_decisions WHERE org=? AND request_id=? AND (actor=? OR actor_employee=?)',(u['org'],r['id'],u['id'],u['employee'])).fetchone()
def decide(c,u,d):
    r=c.execute('SELECT * FROM flex_requests WHERE org=? AND id=?',(u['org'],d.get('id'))).fetchone();decision=d.get('decision');note=string(d.get('note',''),500,False,field='note')
    if decision=='rejected' and not note:raise core.Error('سبب الرفض إلزامي: حدد سبب رفض الطلب المخصص في حقل note')
    if not r or decision not in ('approved','rejected'):raise core.Error('القرار: اختر اعتماد أو رفض لطلب موجود',field='decision')
    route=json.loads(r['route'])
    if not allowed(c,u,r,route) or d.get('stage')!=r['stage']:raise core.Error('الطلب غير متاح لهذه المرحلة')
    with approvals.atomic(c):
        c.execute('INSERT INTO flex_decisions(org,request_id,stage,actor,actor_employee,decision,note) VALUES (?,?,?,?,?,?,?)',(u['org'],r['id'],r['stage'],u['id'],u['employee'],decision,note))
        final=decision=='rejected' or r['stage']==len(route)
        if not final:
            users=custom_routes.active_users(c,u['org']);byid={x['id']:x for x in users};used=[('employee',x['actor_employee']) if x['actor_employee'] is not None else ('user',x['actor']) for x in c.execute('SELECT actor,actor_employee FROM flex_decisions WHERE org=? AND request_id=?',(u['org'],r['id']))]
            remaining=[{**s,'ids':[i for i in s['ids'] if i in byid and (s['type']!='role' or byid[i]['role']==s['value'])]} for s in route[r['stage']:]]
            if not custom_routes.feasible(remaining,users,used):raise core.Error('هذا الاعتماد يمنع إكمال المسار؛ يلزم مراجع مستقل آخر')
        c.execute('UPDATE flex_requests SET status=?,stage=? WHERE org=? AND id=?',(decision if final else 'pending',r['stage'] if final else r['stage']+1,u['org'],r['id']));core.audit(c,u,'flex.request.decided',{'id':r['id'],'stage':r['stage'],'decision':decision})
        fname=json.loads(r['definition']).get('name','طلب مخصص')
        if final:_notify(c,u['org'],[r['creator']],r['id'],f"طلبك «{fname}» {'اعتُمد' if decision=='approved' else 'رُفض'}",f"final-{r['stage']}")
        else:_notify(c,u['org'],route[r['stage']]['ids'],r['id'],f"طلب «{fname}» بانتظار موافقتك",f"stage-{r['stage']+1}")
    return r['id']
def snapshot(c,u):
    _ensure(c)
    org=u['org'];admin=_can_manage(c,u);forms=[definition(r) for r in c.execute('SELECT * FROM flex_forms WHERE org=?'+('' if admin else ' AND enabled=1')+' ORDER BY name',(org,))]
    if not admin:
        forms=[f for f in forms if eligible(c,u,f)]
        for f in forms:f.pop('steps',None);f.pop('eligibility',None)
    requests=[]
    for r in c.execute('SELECT r.*,e.name AS employee_name FROM flex_requests r JOIN employees e ON e.org=r.org AND e.id=r.employee WHERE r.org=? ORDER BY r.id DESC',(org,)):
        route=json.loads(r['route']);actionable=allowed(c,u,r,route);history=[dict(h) for h in c.execute('SELECT stage,actor,actor_employee,decision,note,at FROM flex_decisions WHERE org=? AND request_id=? ORDER BY stage',(org,r['id']))]
        if not visible(c,u,r,route):continue
        f=json.loads(r['definition']);requests.append({'id':r['id'],'name':f['name'],'fields':f['fields'],'answers':json.loads(r['answers']),'employee_name':r['employee_name'],'status':r['status'],'stage':r['stage'],'total':len(route),'actionable':actionable,'history':[{k:v for k,v in h.items() if k not in ('actor','actor_employee')} for h in history]})
    picker=[dict(x) for x in c.execute('SELECT id,name FROM employees WHERE org=? AND active=1 ORDER BY name,id',(org,))] if u['employee'] is not None and _persona_of(c,org,dict(u)) in ('employee','supervisor','manager') and any(f['type']=='employee' and eligible(c,u,form) for form in forms for f in form['fields']) else []
    return {'organization_name':c.execute('SELECT name FROM organizations WHERE id=?',(org,)).fetchone()[0],'flex_forms':forms,'flex_requests':requests,'flex_employee_options':picker,'flex_users':custom_routes.active_users(c,org) if admin else [],'flex_can_manage':admin,'flex_departments':sorted({r[0] for r in c.execute('SELECT DISTINCT department FROM employees WHERE org=?',(org,))}) if admin else []}

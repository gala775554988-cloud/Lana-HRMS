"""Restrictive access profiles: never elevate the underlying role."""
import json
import core, structure

SCHEMA='''
CREATE TABLE IF NOT EXISTS access_profiles(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),name TEXT NOT NULL,base_role TEXT NOT NULL CHECK(base_role IN ('hr','finance')),permissions TEXT NOT NULL,branch INTEGER,department INTEGER,UNIQUE(org,id),UNIQUE(org,name),FOREIGN KEY(org,branch) REFERENCES branches(org,id),FOREIGN KEY(org,department) REFERENCES departments(org,id));
CREATE TABLE IF NOT EXISTS access_position_scopes(org INTEGER NOT NULL,profile INTEGER PRIMARY KEY,position INTEGER NOT NULL,FOREIGN KEY(org,profile) REFERENCES access_profiles(org,id),FOREIGN KEY(org,position) REFERENCES positions(org,id));
CREATE TABLE IF NOT EXISTS access_assignments(org INTEGER NOT NULL,user_id INTEGER PRIMARY KEY REFERENCES users(id),profile INTEGER NOT NULL,FOREIGN KEY(org,profile) REFERENCES access_profiles(org,id));
'''
PERMISSIONS={'hr':{'directory.read','attendance.read','attendance.create','contracts.read','contracts.create','leave.read'},'finance':{'directory.read'}}
# Explicit per-resource projections: never expose document blobs, notes, or unrelated rows.
# Each tuple is (base roles, table, employee FK, column projection, Arabic title).
READ_RESOURCES={
 'assets.read':(('hr',),'asset_loans','employee',('id','asset','issued_at','returned_at'),'العهد المسلمة'),
 'shifts.read':(('hr',),'shift_days','employee',('id','shift','day'),'جداول الدوام'),
 'tasks.read':(('hr',),'work_tasks','assignee',('id','title','due','priority','status'),'المهام والتكليفات'),
 'documents.read':(('hr',),'documents','employee',('id','kind','reference','issued','expires','status'),'الوثائق'),
 'letters.read':(('hr',),'letters','employee',('id','title','status'),'الخطابات'),
 'training.read':(('hr',),'training_enrollments','employee',('id','course','status','certificate'),'التدريب'),
 'development.read':(('hr',),'development_plans','employee',('id','title','due','status'),'خطط التطوير'),
 'benefits.read':(('hr',),'benefit_assignments','employee',('id','benefit','start','end','ended'),'المزايا'),
 'insurance.read':(('hr',),'insurance_coverage','employee',('id','policy','start','end','ended'),'التأمين الطبي'),
 'performance.read':(('hr',),'performance_reviews','employee',('id','cycle','status','score'),'تقييم الأداء'),
 'discipline.read':(('hr',),'discipline_cases','employee',('id','reference','kind','incident','status','outcome'),'المخالفات'),
 'exits.read':(('hr','finance'),'exits','employee',('id','kind','last_day','status'),'إنهاء الخدمة'),
 'forms.read':(('hr',),'flex_requests','employee',('id','form_id','status','created_at'),'الطلبات المخصصة'),
 'loans.read':(('finance',),'loans','employee',('id','principal','months','first_period','status'),'السلف'),
 'expenses.read':(('finance',),'expense_claims','employee',('id','kind','reference','amount','start','end','status'),'المصروفات'),
 'adjustments.read':(('finance',),'payroll_adjustments','employee',('id','period','kind','amount','reference','status'),'بنود الرواتب'),
 'payroll.read':(('finance',),'payroll_lines','employee',('run','base','allowance','deduction','net'),'تفاصيل الرواتب'),
}
for permission,(roles,_,_,_,_) in READ_RESOURCES.items():
    for role in roles:PERMISSIONS[role].add(permission)
PERMISSIONS['hr'].update(('documents.download','letters.download','tasks.create'))
DEPENDENCIES={'attendance.create':'attendance.read','contracts.create':'contracts.read','documents.download':'documents.read','letters.download':'letters.read','tasks.create':'tasks.read'}
POST={'/api/attendance':'attendance.create','/api/contracts':'contracts.create','/api/tasks/create':'tasks.create'}

class Denied(core.Error): pass

def profile(c,u):
    return c.execute('SELECT p.*,s.position FROM access_assignments a JOIN access_profiles p ON p.org=a.org AND p.id=a.profile LEFT JOIN access_position_scopes s ON s.org=p.org AND s.profile=p.id WHERE a.org=? AND a.user_id=?',(u['org'],u['id'])).fetchone()

def save(c,u,d):
    core.require(u,'admin'); name=structure.clean(d,'name');role=d.get('base_role');perms=d.get('permissions');b=d.get('branch');dep=d.get('department')
    if role not in PERMISSIONS or not isinstance(perms,list) or not perms or any(not isinstance(x,str) or x not in PERMISSIONS[role] for x in perms):raise core.Error('الصلاحيات: اختر صلاحية واحدة على الأقل من صلاحيات الدور الأساسي',field='permissions')
    if 'directory.read' not in perms or any(k in perms and v not in perms for k,v in DEPENDENCIES.items()):raise core.Error('يجب تفعيل صلاحيات العرض اللازمة')
    if b is not None:structure.lookup(c,u,'branches',b)
    if dep is not None:
        row=structure.lookup(c,u,'departments',dep)
        if b is not None and row['branch']!=b:raise core.Error('القسم لا يتبع الفرع المحدد')
    position=d.get('position')
    if position is not None:
        if type(position) is not int:raise core.Error('الوظيفة: اختر وظيفة صحيحة من القائمة',field='position')
        job=structure.lookup(c,u,'positions',position);department=structure.lookup(c,u,'departments',job['department'])
        if (dep is not None and dep!=job['department']) or (b is not None and b!=department['branch']):raise core.Error('الوظيفة لا تتبع النطاق المحدد')
    vals=(name,role,json.dumps(sorted(set(perms))),b,dep);i=d.get('id')
    if i is None:i=c.execute('INSERT INTO access_profiles(org,name,base_role,permissions,branch,department) VALUES (?,?,?,?,?,?)',(u['org'],*vals)).lastrowid
    else:
        old=structure.lookup(c,u,'access_profiles',i)
        if old['base_role']!=role:raise core.Error('لا يمكن تغيير الدور الأساسي لنموذج قائم')
        c.execute('UPDATE access_profiles SET name=?,base_role=?,permissions=?,branch=?,department=? WHERE org=? AND id=?',(*vals,u['org'],i))
    c.execute('DELETE FROM access_position_scopes WHERE org=? AND profile=?',(u['org'],i))
    if position is not None:c.execute('INSERT INTO access_position_scopes VALUES (?,?,?)',(u['org'],i,position))
    core.audit(c,u,'access.profile.saved',{'id':i,'permissions':sorted(set(perms)),'branch':b,'department':dep});return i

def assign(c,u,d):
    core.require(u,'admin');p=structure.lookup(c,u,'access_profiles',d['profile']);target=structure.lookup(c,u,'users',d['user'])
    if target['role']!=p['base_role'] or target['id']==u['id']:raise core.Error('لا يمكن تخصيص هذا الحساب بهذا الدور')
    c.execute('INSERT INTO access_assignments(org,user_id,profile) VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET profile=excluded.profile WHERE access_assignments.org=excluded.org',(u['org'],target['id'],p['id']))
    core.audit(c,u,'access.profile.assigned',{'user':target['id'],'profile':p['id']});return target['id']

def restore(c,u,d):
    core.require(u,'admin');target=structure.lookup(c,u,'users',d['user'])
    if d.get('confirm') is not True:raise core.Error('يجب تأكيد استعادة صلاحيات الدور الأساسي')
    if not c.execute('DELETE FROM access_assignments WHERE org=? AND user_id=?',(u['org'],target['id'])).rowcount:raise core.Error('لا يوجد تخصيص')
    core.audit(c,u,'access.profile.restored',{'user':target['id']});return target['id']

def allowed(c,u,p):
    if p['base_role']!=u['role'] or u['role'] not in PERMISSIONS:return set()
    return set(json.loads(p['permissions'])) & PERMISSIONS[u['role']]

def scope(p):
    sql='';args=[]
    if p['branch'] is not None:sql+=' AND d.branch=?';args.append(p['branch'])
    if p['department'] is not None:sql+=' AND d.id=?';args.append(p['department'])
    if 'position' in p.keys() and p['position'] is not None:sql+=' AND pos.id=?';args.append(p['position'])
    return sql,args

JOINS=' LEFT JOIN org_assignments a ON a.org=e.org AND a.employee=e.id LEFT JOIN positions pos ON pos.org=a.org AND pos.id=a.position LEFT JOIN departments d ON d.org=pos.org AND d.id=pos.department LEFT JOIN branches b ON b.org=d.org AND b.id=d.branch '

def guard(c,u,path,d=None):
    p=profile(c,u)
    if not p:return
    if path in ('/api/logout','/api/ui/preferences','/api/ui/data','/api/ui/export','/api/ui/search','/api/ui/dashboard','/api/problem-reports/submit'):return
    perm=POST.get(path)
    if not perm or perm not in allowed(c,u,p):raise Denied('العملية غير متاحة في صلاحياتك المخصصة')
    eid=(d or {}).get('assignee' if path=='/api/tasks/create' else 'employee');where,args=scope(p)
    if type(eid) is not int or not c.execute('SELECT e.id FROM employees e'+JOINS+'WHERE e.org=? AND e.id=? AND e.active=1'+where,(u['org'],eid,*args)).fetchone():raise Denied('الموظف خارج نطاق الصلاحية')

def guard_download(c,u,kind,i):
    p=profile(c,u)
    if not p:return
    if kind not in ('documents','letters') or kind+'.download' not in allowed(c,u,p):raise Denied('التنزيل غير متاح في الصلاحيات المخصصة')
    where,args=scope(p)
    if not c.execute(f'SELECT t.id FROM {kind} t JOIN employees e ON e.org=t.org AND e.id=t.employee'+JOINS+'WHERE e.org=? AND t.id=?'+where,(u['org'],i,*args)).fetchone():raise Denied('الملف خارج نطاق الصلاحية')

def restricted_snapshot(c,u,p):
    perms=allowed(c,u,p);where,args=scope(p);org=u['org'];result={'role':u['role'],'restricted_access':{'name':p['name'],'permissions':sorted(perms)},'employees':[],'attendance':[],'contracts':[],'requests':[]}
    if 'directory.read' in perms:
        result['employees']=[dict(r) for r in c.execute('SELECT e.id,e.number,e.name,e.department,e.active,b.name AS branch FROM employees e'+JOINS+'WHERE e.org=?'+where+' ORDER BY e.id',(org,*args))]
    for key,table,perm,cols in [('attendance','attendance','attendance.read','t.id,t.employee,t.day,t.arrival,t.departure'),('contracts','contracts','contracts.read','t.id,t.employee,t.kind,t.start,t.end,t.reference'),('requests','requests','leave.read','t.id,t.employee,t.start,t.end,t.days,t.status')]:
        if perm in perms:result[key]=[dict(r) for r in c.execute(f'SELECT {cols},e.name FROM {table} t JOIN employees e ON e.org=t.org AND e.id=t.employee'+JOINS+'WHERE e.org=?'+where+' ORDER BY t.id DESC',(org,*args))]
    result['access_sections']={}
    for permission,(_,table,employee_fk,columns,title) in READ_RESOURCES.items():
        if permission not in perms:continue
        projection=','.join('t.'+col for col in columns)
        rows=[dict(r) for r in c.execute(f'SELECT {projection},e.name AS employee_name FROM {table} t JOIN employees e ON e.org=t.org AND e.id=t.{employee_fk}'+JOINS+'WHERE e.org=?'+where,(org,*args))]
        if permission=='forms.read':
            import flexible
            visible={r['id'] for r in flexible.snapshot(c,u)['flex_requests']}
            rows=[r for r in rows if r['id'] in visible]
        if permission=='discipline.read' and u['employee'] is not None:
            # The ordinary HR view excludes a linked account's own investigation.
            rows=[r for r in rows if c.execute('SELECT employee FROM discipline_cases WHERE org=? AND id=?',(org,r['id'])).fetchone()[0]!=u['employee']]
        result['access_sections'][permission]={'title':title,'columns':['employee_name',*columns],'rows':rows}
    return result

def admin_snapshot(c,u):
    import permissions, role_scope
    if role_scope.persona(c,u) not in ('admin','hr','hr_manager'):return {}
    roles_data=role_scope.overview(c,u)
    roles_data={**roles_data,**permissions.grants_snapshot(c,u),
                **permissions.visibility_snapshot(c,u)}
    if u['role']!='admin':
        return {**roles_data,'access_profiles':[],'access_users':[],
                'access_options':{}}
    org=u['org'];return {'access_profiles':[{**dict(r),'permissions':json.loads(r['permissions'])} for r in c.execute('SELECT p.*,s.position FROM access_profiles p LEFT JOIN access_position_scopes s ON s.org=p.org AND s.profile=p.id WHERE p.org=? ORDER BY p.id',(org,))], 'access_users':[dict(r) for r in c.execute("SELECT u.id,u.username,u.role,a.profile FROM users u LEFT JOIN access_assignments a ON a.org=u.org AND a.user_id=u.id WHERE u.org=? AND u.role IN ('hr','finance') ORDER BY u.id",(org,))], 'access_options':{r:sorted(p) for r,p in PERMISSIONS.items()},**roles_data}

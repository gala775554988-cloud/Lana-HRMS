"""Configurable approval routes with immutable per-case routing snapshots."""
import json
import core
SCHEMA='''
CREATE TABLE IF NOT EXISTS custom_approval_routes(org INTEGER NOT NULL REFERENCES organizations(id),kind TEXT NOT NULL CHECK(kind IN ('leave','loan')),steps TEXT NOT NULL,PRIMARY KEY(org,kind));
CREATE TABLE IF NOT EXISTS conditional_approval_rules(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),kind TEXT NOT NULL CHECK(kind IN ('leave','loan')),name TEXT NOT NULL,priority INTEGER NOT NULL,conditions TEXT NOT NULL,steps TEXT NOT NULL,UNIQUE(org,kind,priority));
CREATE TABLE IF NOT EXISTS custom_approval_cases(org INTEGER NOT NULL,case_id INTEGER NOT NULL,steps TEXT NOT NULL,current INTEGER NOT NULL DEFAULT 1,PRIMARY KEY(org,case_id),FOREIGN KEY(org,case_id) REFERENCES approval_cases(org,id));
'''
ROLES={'admin':'مدير النظام','hr':'الموارد البشرية','finance':'الإدارة المالية'}
def final_roles(kind):return ('admin','hr' if kind=='leave' else 'finance')
def active_users(c,org):
    return [dict(r) for r in c.execute('SELECT u.id,u.username,u.role,u.system_role,u.employee,e.name FROM users u LEFT JOIN employees e ON e.org=u.org AND e.id=u.employee WHERE u.org=? AND NOT EXISTS (SELECT 1 FROM account_controls ac WHERE ac.user_id=u.id AND ac.org=u.org AND ac.disabled=1) AND (u.employee IS NULL OR e.active=1)',(org,))]
def configuration(c,org,kind):
    r=c.execute('SELECT steps FROM custom_approval_routes WHERE org=? AND kind=?',(org,kind)).fetchone()
    return json.loads(r['steps']) if r else None

def validate_steps(c,u,kind,steps,*,allow_parallel=False):
    import approvals
    if kind not in approvals.KINDS or not isinstance(steps,list) or not 1<=len(steps)<=8:raise core.Error('اختر من مرحلة واحدة إلى ثماني مراحل')
    users={r['id']:r for r in active_users(c,u['org'])};clean=[]
    for s in steps:
        if not isinstance(s,dict):raise core.Error('مراحل الاعتماد: كل مرحلة تحتاج جهة اعتماد صحيحة',field='steps')
        t=s.get('type');v=s.get('value');item={'type':t}
        if t=='parallel':
            if not allow_parallel:raise core.Error('المراجعة المتوازية متاحة للإجازات والسلف فقط')
            if not isinstance(v,list) or not 2<=len(v)<=8 or any(type(x) is not int or x not in users for x in v) or len(set(v))!=len(v) or len({identity(users[x]) for x in v})!=len(v):raise core.Error('اختر من حسابين إلى ثمانية حسابات مستقلة للمراجعة المتوازية')
            item['value']=v
            mode=s.get('mode','all')
            if mode not in ('all','any'):raise core.Error('اختر آلية موافقة صحيحة')
            if mode=='any':item['mode']='any'
        elif t=='manager':pass
        elif t=='role' and isinstance(v,str) and v in ROLES:item['value']=v
        elif t=='user' and type(v) is int and v in users:item['value']=v
        else:raise core.Error('جهة الاعتماد: اختر مديرًا أو دورًا أو حسابًا نشطًا',field='steps')
        clean.append(item)
    last=clean[-1];role=last.get('value') if last['type']=='role' else users[last['value']]['role'] if last['type']=='user' else None
    if role not in final_roles(kind):raise core.Error('المرحلة الأخيرة يجب أن تكون لحساب مخول باعتماد هذا النوع من الطلبات')
    return clean

def configure(c,u,d):
    import approvals
    core.require(u,'admin');kind=d.get('kind');clean=validate_steps(c,u,kind,d.get('steps'),allow_parallel=True)
    with approvals.atomic(c):
        c.execute('INSERT INTO custom_approval_routes VALUES (?,?,?) ON CONFLICT(org,kind) DO UPDATE SET steps=excluded.steps',(u['org'],kind,json.dumps(clean,ensure_ascii=False)))
        approvals.configure(c,u,{'kind':kind,'enabled':True});core.audit(c,u,'approval.route_configured',{'kind':kind,'steps':clean})
    return kind

def reset(c,u,d):
    import approvals
    core.require(u,'admin');kind=d.get('kind')
    if kind not in approvals.KINDS:raise core.Error('نوع الطلب: اختر إجازة أو سلفة',field='kind')
    c.execute('DELETE FROM custom_approval_routes WHERE org=? AND kind=?',(u['org'],kind));core.audit(c,u,'approval.route_reset',{'kind':kind});return kind

def identity(u):return ('employee',u['employee']) if u['employee'] is not None else ('user',u['id'])
def resolve(c,u,kind,employee,manager,steps):
    import access
    users=[x for x in active_users(c,u['org']) if not access.profile(c,{**x,'org':u['org']}) and x['id']!=u['id'] and x['employee']!=employee and identity(x)!=identity(u)]
    result=[]
    for i,s in enumerate(steps):
        t=s['type'];v=s.get('value')
        if t=='parallel':
            mode=s.get('mode','all')
            result.append({'label':'مراجعة متوازية (الجميع)' if mode=='all' else 'مراجعة متوازية (أحد المراجعين)','type':t,'value':v,'mode':mode,'ids':[x for x in v if any(y['id']==x for y in users)]})
            if len(result[-1]['ids'])!=len(v):raise core.Error('أحد المراجعين المتوازيين غير متاح أو غير مستقل')
            continue
        label='المدير المباشر' if t=='manager' else ROLES[v] if t=='role' else next((x['name'] or x['username'] for x in users if x['id']==v),'حساب محدد')
        candidates=[x for x in users if (t=='manager' and manager is not None and x['employee']==manager) or (t=='role' and x['role']==v) or (t=='user' and x['id']==v)]
        if i==len(steps)-1:candidates=[x for x in candidates if x['role'] in final_roles(kind)]
        result.append({'label':label,'type':t,'value':v,'ids':[x['id'] for x in candidates]})
    if not feasible(expand(result),users):raise core.Error('لا يوجد مسار مكتمل بمراجعين مستقلين ونشطين لهذا الموظف')
    return result

def expand(steps):
    return [slot for s in steps for slot in ([{**s,'ids':[uid]} for uid in s['ids']] if s['type']=='parallel' and s.get('mode','all')=='all' else [s])]

def feasible(steps,users,used=()):
    # Bipartite matching by human identity, rather than exponential search.
    people={x['id']:identity(x) for x in users};matched={};used=set(used)
    def visit(i,seen):
        for uid in steps[i]['ids']:
            p=people.get(uid)
            if p is None or p in used or p in seen:continue
            seen.add(p)
            if p not in matched or visit(matched[p],seen):matched[p]=i;return True
        return False
    return all(visit(i,set()) for i in range(len(steps)))

def raw_case(c,r):
    x=c.execute('SELECT steps,current FROM custom_approval_cases WHERE org=? AND case_id=?',(r['org'],r['id'])).fetchone()
    return (json.loads(x['steps']),x['current']) if x else None

def case(c,r):
    import escalation
    route=raw_case(c,r)
    return (escalation.effective(c,r,*route),route[1]) if route else None

def eligible(u,r,route):
    steps,current=route;s=steps[current-1]
    if u['id'] not in s['ids']:return False
    if s['type']=='role' and u['role']!=s['value']:return False
    if current==len(steps) and u['role'] not in final_roles(r['kind']):return False
    return True

def next_possible(c,r,steps,current):
    import access
    users=[x for x in active_users(c,r['org']) if not access.profile(c,{**x,'org':r['org']})];used=[('employee',x['actor_employee']) if x['actor_employee'] is not None else ('user',x['actor']) for x in c.execute('SELECT actor,actor_employee FROM approval_decisions WHERE org=? AND case_id=? UNION SELECT actor,actor_employee FROM parallel_approval_votes WHERE org=? AND case_id=?',(r['org'],r['id'],r['org'],r['id']))]
    remaining=[]
    for idx,s in enumerate(steps[current-1:],current):
        ids=[u['id'] for u in users if eligible(u,r,(steps,idx))]
        if s['type']=='parallel' and s.get('mode','all')=='all':
            done={x[0] for x in c.execute('SELECT actor FROM parallel_approval_votes WHERE org=? AND case_id=? AND stage=? AND decision=\'approved\'',(r['org'],r['id'],idx))}
            required=set(s['ids'])-done
            if not required.issubset(ids):return False
            ids=list(required)
        remaining.append({**s,'ids':ids})
    return feasible(expand(remaining),users,used)

def rules(c,org,kind=None):
    query='SELECT * FROM conditional_approval_rules WHERE org=?'+(' AND kind=?' if kind else '')+' ORDER BY priority,id'
    return [{**dict(r),'conditions':json.loads(r['conditions']),'steps':json.loads(r['steps'])} for r in c.execute(query,(org,kind) if kind else (org,))]

def save_rule(c,u,d):
    import approvals,structure
    core.require(u,'admin');kind=d.get('kind');name=d.get('name');priority=d.get('priority');conditions=d.get('conditions');rid=d.get('id')
    clean=validate_steps(c,u,kind,d.get('steps'),allow_parallel=True)
    if not isinstance(name,str) or not name.strip() or len(name.strip())>100 or type(priority) is not int or not 1<=priority<=9999:raise core.Error('اسم القاعدة والأولوية: الاسم مطلوب حتى 100 حرف والأولوية بين 1 و9999',field='name')
    if not isinstance(conditions,dict) or not conditions or set(conditions)-{'branch','department','minimum','maximum'}:raise core.Error('اختر شرطًا صالحًا واحدًا على الأقل')
    for field,table in [('branch','branches'),('department','departments')]:
        if field in conditions:structure.lookup(c,u,table,conditions[field])
    if 'branch' in conditions and 'department' in conditions:
        if structure.lookup(c,u,'departments',conditions['department'])['branch']!=conditions['branch']:raise core.Error('القسم لا يتبع الفرع المحدد')
    limit=365 if kind=='leave' else 10**12
    for field in ('minimum','maximum'):
        if field in conditions and (type(conditions[field]) is not int or not 1<=conditions[field]<=limit):raise core.Error(f'حد الشرط ({field}): قيمة بين 1 و{limit}',field='conditions')
    if conditions.get('minimum',1)>conditions.get('maximum',limit):raise core.Error('الحد الأدنى يتجاوز الأعلى')
    with approvals.atomic(c):
        values=(name.strip(),priority,json.dumps(conditions),json.dumps(clean,ensure_ascii=False))
        if rid is None:
            rid=c.execute('INSERT INTO conditional_approval_rules(org,kind,name,priority,conditions,steps) VALUES (?,?,?,?,?,?)',(u['org'],kind,*values)).lastrowid
        elif type(rid) is not int or c.execute('UPDATE conditional_approval_rules SET name=?,priority=?,conditions=?,steps=? WHERE org=? AND kind=? AND id=?',(*values,u['org'],kind,rid)).rowcount!=1:raise core.Error('القاعدة غير موجودة')
        approvals.configure(c,u,{'kind':kind,'enabled':True});core.audit(c,u,'approval.rule_saved',{'id':rid,'kind':kind,'priority':priority,'conditions':conditions,'steps':clean})
    return rid

def delete_rule(c,u,d):
    core.require(u,'admin');rid=d.get('id')
    if type(rid) is not int or c.execute('DELETE FROM conditional_approval_rules WHERE org=? AND id=?',(u['org'],rid)).rowcount!=1:raise core.Error('القاعدة غير موجودة')
    core.audit(c,u,'approval.rule_deleted',{'id':rid});return rid

def select_rule(c,org,kind,target,employee):
    assignment=c.execute('SELECT d.id AS department,d.branch FROM org_assignments a JOIN positions p ON p.org=a.org AND p.id=a.position JOIN departments d ON d.org=p.org AND d.id=p.department WHERE a.org=? AND a.employee=?',(org,employee)).fetchone()
    table,field=('requests','days') if kind=='leave' else ('loans','principal')
    amount=c.execute(f'SELECT {field} FROM {table} WHERE org=? AND id=? AND employee=?',(org,target,employee)).fetchone()
    if not amount:raise core.Error('الطلب غير موجود')
    for r in rules(c,org,kind):
        cond=r['conditions'];v=amount[field]
        if any(key in cond and (assignment is None or assignment[key]!=cond[key]) for key in ('branch','department')):continue
        if v<cond.get('minimum',1) or v>cond.get('maximum',10**18):continue
        return r
    return None

"""Organizational structure, reporting lines and auditable assignments."""
import core, workforce

SCHEMA = '''
CREATE TABLE IF NOT EXISTS branches(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),code TEXT NOT NULL,name TEXT NOT NULL,city TEXT NOT NULL,UNIQUE(org,id),UNIQUE(org,code));
CREATE TABLE IF NOT EXISTS departments(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,branch INTEGER NOT NULL,name TEXT NOT NULL,UNIQUE(org,id),UNIQUE(org,branch,name),FOREIGN KEY(org,branch) REFERENCES branches(org,id));
CREATE TABLE IF NOT EXISTS positions(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,department INTEGER NOT NULL,title TEXT NOT NULL,UNIQUE(org,id),UNIQUE(org,department,title),FOREIGN KEY(org,department) REFERENCES departments(org,id));
CREATE TABLE IF NOT EXISTS org_assignments(org INTEGER NOT NULL,employee INTEGER NOT NULL,position INTEGER NOT NULL,manager INTEGER,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,employee),FOREIGN KEY(org,employee) REFERENCES employees(org,id),FOREIGN KEY(org,position) REFERENCES positions(org,id),FOREIGN KEY(org,manager) REFERENCES employees(org,id),CHECK(manager IS NULL OR manager<>employee));
CREATE TABLE IF NOT EXISTS org_assignment_history(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,position INTEGER NOT NULL,manager INTEGER,actor INTEGER NOT NULL REFERENCES users(id),at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,FOREIGN KEY(org,employee) REFERENCES employees(org,id),FOREIGN KEY(org,position) REFERENCES positions(org,id),FOREIGN KEY(org,manager) REFERENCES employees(org,id));
'''

LABELS={'name':'الاسم','code':'الرمز','city':'المدينة','title':'المسمى','note':'الملاحظات'}
def clean(d,key):
    v=d.get(key);label=LABELS.get(key,'الحقل')
    if not isinstance(v,str) or not v.strip():raise core.Error(f'{label}: حقل مطلوب',field=key)
    if len(v.strip())>150:raise core.Error(f'{label}: الحد الأقصى 150 حرفًا (أدخلت {len(v.strip())})',field=key)
    return v.strip()

def lookup(c,u,table,i):
    if type(i) is not int or i<=0:raise core.Error('الاختيار: اختر سجلًا صحيحًا من القائمة',field='id')
    row=c.execute(f'SELECT * FROM {table} WHERE org=? AND id=?',(u['org'],i)).fetchone()
    if not row:raise core.Error('السجل التنظيمي غير موجود')
    return row

def branch(c,u,d):
    core.require(u,'admin','hr')
    import saas;saas.check_limit(c,u,'branches')
    i=c.execute('INSERT INTO branches(org,code,name,city) VALUES (?,?,?,?)',(u['org'],clean(d,'code').upper(),clean(d,'name'),clean(d,'city'))).lastrowid
    core.audit(c,u,'structure.branch.created',{'id':i});return i

def department(c,u,d):
    core.require(u,'admin','hr');b=lookup(c,u,'branches',d['branch'])
    i=c.execute('INSERT INTO departments(org,branch,name) VALUES (?,?,?)',(u['org'],b['id'],clean(d,'name'))).lastrowid
    core.audit(c,u,'structure.department.created',{'id':i});return i

def position(c,u,d):
    core.require(u,'admin','hr');dep=lookup(c,u,'departments',d['department'])
    i=c.execute('INSERT INTO positions(org,department,title) VALUES (?,?,?)',(u['org'],dep['id'],clean(d,'title'))).lastrowid
    core.audit(c,u,'structure.position.created',{'id':i});return i

def assign(c,u,d):
    core.require(u,'admin','hr');e=workforce.employee(c,u,d['employee'],True);p=lookup(c,u,'positions',d['position']);dep=lookup(c,u,'departments',p['department']);m=d.get('manager')
    if m is not None:
        if type(m) is not int:raise core.Error('المدير المباشر: اختر مديرًا صحيحًا من القائمة',field='manager')
        workforce.employee(c,u,m,True)
        seen={e['id']};cursor=m
        while cursor is not None:
            if cursor in seen:raise core.Error('المدير المباشر: هذا الاختيار ينشئ حلقة في التسلسل الإداري — اختر مديرًا أعلى في التسلسل',field='manager')
            seen.add(cursor)
            r=c.execute('SELECT manager FROM org_assignments WHERE org=? AND employee=?',(u['org'],cursor)).fetchone();cursor=r['manager'] if r else None
    c.execute('INSERT INTO org_assignments(org,employee,position,manager) VALUES (?,?,?,?) ON CONFLICT(org,employee) DO UPDATE SET position=excluded.position,manager=excluded.manager,updated_at=CURRENT_TIMESTAMP',(u['org'],e['id'],p['id'],m))
    c.execute('UPDATE employees SET department=? WHERE org=? AND id=?',(dep['name'],u['org'],e['id']))
    c.execute('INSERT INTO org_assignment_history(org,employee,position,manager,actor) VALUES (?,?,?,?,?)',(u['org'],e['id'],p['id'],m,u['id']))
    core.audit(c,u,'structure.employee.assigned',{'id':e['id'],'position':p['id'],'manager':m});return e['id']

QUERY='''SELECT a.employee,a.position,a.manager,e.name,e.active,p.title,d.name AS department,b.name AS branch,m.name AS manager_name,m.active AS manager_active,a.updated_at FROM org_assignments a JOIN employees e ON e.org=a.org AND e.id=a.employee JOIN positions p ON p.org=a.org AND p.id=a.position JOIN departments d ON d.org=p.org AND d.id=p.department JOIN branches b ON b.org=d.org AND b.id=d.branch LEFT JOIN employees m ON m.org=a.org AND m.id=a.manager WHERE a.org=?'''

def snapshot(c,u):
    org=u['org'];admin=u['role'] in ('admin','hr');own=u['role']=='employee'
    result={k:[] for k in ('branches','departments','positions','org_assignments','org_assignment_history')}
    if admin:
        for table in ('branches','departments','positions'):
            result[table]=[dict(r) for r in c.execute(f'SELECT * FROM {table} WHERE org=? ORDER BY id',(org,))]
        result['org_assignment_history']=[dict(r) for r in c.execute('SELECT h.employee,e.name,p.title,m.name AS manager_name,h.at FROM org_assignment_history h JOIN employees e ON e.org=h.org AND e.id=h.employee JOIN positions p ON p.org=h.org AND p.id=h.position LEFT JOIN employees m ON m.org=h.org AND m.id=h.manager WHERE h.org=? ORDER BY h.id DESC',(org,))]
    if admin or own:
        result['org_assignments']=[dict(r) for r in c.execute(QUERY+(' AND a.employee=?' if own else '')+' ORDER BY e.id',(org,u['employee']) if own else (org,))]
    return result

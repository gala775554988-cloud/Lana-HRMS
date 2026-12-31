"""Tenant-scoped job grades and advisory base salary bands, in integer halalas."""
import core, structure, access
SCHEMA='''
CREATE TABLE IF NOT EXISTS job_grades(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),code TEXT NOT NULL,name TEXT NOT NULL,rank INTEGER NOT NULL CHECK(rank BETWEEN 1 AND 1000),UNIQUE(org,id),UNIQUE(org,code),UNIQUE(org,rank));
CREATE TABLE IF NOT EXISTS grade_bands(org INTEGER NOT NULL,grade INTEGER NOT NULL,revision INTEGER NOT NULL,minimum INTEGER NOT NULL,midpoint INTEGER NOT NULL,maximum INTEGER NOT NULL,actor INTEGER NOT NULL REFERENCES users(id),at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(org,grade,revision),FOREIGN KEY(org,grade) REFERENCES job_grades(org,id),CHECK(0<=minimum AND minimum<=midpoint AND midpoint<=maximum));
CREATE TABLE IF NOT EXISTS position_grades(org INTEGER NOT NULL,position INTEGER NOT NULL,grade INTEGER NOT NULL,PRIMARY KEY(org,position),FOREIGN KEY(org,position) REFERENCES positions(org,id),FOREIGN KEY(org,grade) REFERENCES job_grades(org,id));
'''
def require(c,u,*roles):
    core.require(u,*roles)
    if access.profile(c,u):raise core.Error('الصلاحية غير متاحة للحساب المقيّد')
def create(c,u,d):
    require(c,u,'admin','hr');rank=d.get('rank')
    if type(rank) is not int or not 1<=rank<=1000:raise core.Error('الدرجة من 1 إلى 1000')
    code=structure.clean(d,'code').upper();name=structure.clean(d,'name')
    if c.execute('SELECT 1 FROM job_grades WHERE org=? AND (code=? OR rank=?)',(u['org'],code,rank)).fetchone():raise core.Error('رمز أو ترتيب الدرجة مكرر')
    i=c.execute('INSERT INTO job_grades(org,code,name,rank) VALUES(?,?,?,?)',(u['org'],code,name,rank)).lastrowid
    core.audit(c,u,'grade.created',{'id':i});return i
def band(c,u,d):
    require(c,u,'admin','finance');g=structure.lookup(c,u,'job_grades',d.get('grade'));vals=[core.nonnegative(d.get(k)) for k in ('minimum','midpoint','maximum')]
    if not 0<vals[0]<=vals[1]<=vals[2]:raise core.Error('يجب أن تكون الحدود موجبة ومرتبة')
    rev=c.execute('SELECT COALESCE(MAX(revision),0) FROM grade_bands WHERE org=? AND grade=?',(u['org'],g['id'])).fetchone()[0]
    if type(d.get('revision')) is not int or d['revision']!=rev:raise core.Error('تم تغيير النطاق؛ حدّث الصفحة')
    c.execute('INSERT INTO grade_bands(org,grade,revision,minimum,midpoint,maximum,actor) VALUES(?,?,?,?,?,?,?)',(u['org'],g['id'],rev+1,*vals,u['id']));core.audit(c,u,'grade.band.saved',{'id':g['id'],'revision':rev+1});return g['id']
def assign(c,u,d):
    require(c,u,'admin','hr');p=structure.lookup(c,u,'positions',d.get('position'));g=structure.lookup(c,u,'job_grades',d.get('grade'))
    c.execute('INSERT INTO position_grades VALUES(?,?,?) ON CONFLICT(org,position) DO UPDATE SET grade=excluded.grade',(u['org'],p['id'],g['id']));core.audit(c,u,'grade.position.assigned',{'position':p['id'],'grade':g['id']});return p['id']
def for_position(c,org,pos):
    return c.execute('SELECT g.* FROM position_grades p JOIN job_grades g ON g.org=p.org AND g.id=p.grade WHERE p.org=? AND p.position=?',(org,pos)).fetchone()
def promotion_guard(c,org,old,new):
    a,b=for_position(c,org,old),for_position(c,org,new)
    if a and b and b['rank']<=a['rank']:raise core.Error('الترقية تتطلب درجة أعلى؛ استخدم النقل لتغيير المسمى في الدرجة نفسها')
def assessment(c,org,employee,base):
    a=c.execute('SELECT position FROM org_assignments WHERE org=? AND employee=?',(org,employee)).fetchone();g=for_position(c,org,a[0]) if a else None
    if not g:return {'status':'ungraded'}
    b=c.execute('SELECT * FROM grade_bands WHERE org=? AND grade=? ORDER BY revision DESC LIMIT 1',(org,g['id'])).fetchone()
    if not b:return {'status':'unconfigured','grade':g['name']}
    return {'grade':g['name'],'revision':b['revision'],'minimum':b['minimum'],'midpoint':b['midpoint'],'maximum':b['maximum'],'status':'below' if base<b['minimum'] else 'above' if base>b['maximum'] else 'within'}
def snapshot(c,u):
    if u['role'] not in ('admin','hr','finance') or access.profile(c,u):return {}
    org=u['org'];financial=u['role'] in ('admin','finance')
    out={'job_grades':[dict(r) for r in c.execute('SELECT id,code,name,rank FROM job_grades WHERE org=? ORDER BY rank',(org,))], 'grade_positions':[dict(r) for r in c.execute('SELECT p.id AS position,p.title,d.name AS department,pg.grade FROM positions p JOIN departments d ON d.org=p.org AND d.id=p.department LEFT JOIN position_grades pg ON pg.org=p.org AND pg.position=p.id WHERE p.org=? ORDER BY p.id',(org,))]}
    if financial:
        out['grade_bands']=[dict(r) for r in c.execute('SELECT grade,revision,minimum,midpoint,maximum,at FROM grade_bands WHERE org=? ORDER BY grade,revision DESC',(org,))]
        out['grade_salary_review']=[{'employee':r['id'],'name':r['name'],'base':r['base'],**assessment(c,org,r['id'],r['base'])} for r in c.execute('SELECT id,name,base FROM employees WHERE org=? AND active=1 ORDER BY id',(org,))]
    return out

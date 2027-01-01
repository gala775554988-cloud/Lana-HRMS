"""Asset register and documented handover/return with tenant isolation."""
import core
import workforce
SCHEMA='''
CREATE TABLE IF NOT EXISTS assets(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),code TEXT NOT NULL,name TEXT NOT NULL,category TEXT NOT NULL,UNIQUE(org,code),UNIQUE(org,id));
CREATE TABLE IF NOT EXISTS asset_loans(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,asset INTEGER NOT NULL,employee INTEGER NOT NULL,issued_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,issue_note TEXT NOT NULL,returned_at TEXT,return_note TEXT,FOREIGN KEY(org,asset) REFERENCES assets(org,id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE UNIQUE INDEX IF NOT EXISTS asset_one_active_loan ON asset_loans(org,asset) WHERE returned_at IS NULL;
'''
def field(d,key,limit=150):
    v=d.get(key,'')
    if not isinstance(v,str) or not v.strip() or len(v.strip())>limit:raise core.Error('الحقل مطلوب أو يتجاوز الحد المسموح')
    return v.strip()
def register(c,u,d):
    core.require(u,'admin','hr')
    i=c.execute('INSERT INTO assets(org,code,name,category) VALUES (?,?,?,?)',(u['org'],field(d,'code'),field(d,'name'),field(d,'category'))).lastrowid
    core.audit(c,u,'asset.registered',{'id':i});return i
def issue(c,u,d):
    core.require(u,'admin','hr');e=workforce.employee(c,u,d['employee'],True)
    if not c.execute('SELECT 1 FROM assets WHERE org=? AND id=?',(u['org'],d['asset'])).fetchone():raise core.Error('العهدة غير موجودة')
    if c.execute('SELECT 1 FROM asset_loans WHERE org=? AND asset=? AND returned_at IS NULL',(u['org'],d['asset'])).fetchone():raise core.Error('العهدة مسلمة بالفعل')
    i=c.execute('INSERT INTO asset_loans(org,asset,employee,issue_note) VALUES (?,?,?,?)',(u['org'],d['asset'],e['id'],field(d,'note',500))).lastrowid
    core.audit(c,u,'asset.issued',{'id':i,'asset':d['asset'],'employee':e['id']});return i
def receive(c,u,d):
    core.require(u,'admin','hr')
    if c.execute('UPDATE asset_loans SET returned_at=CURRENT_TIMESTAMP,return_note=? WHERE org=? AND id=? AND returned_at IS NULL',(field(d,'note',500),u['org'],d['id'])).rowcount!=1:raise core.Error('العهدة غير متاحة للاستلام')
    core.audit(c,u,'asset.returned',{'id':d['id']});return d['id']
def snapshot(c,u):
    if u['role']=='finance':return {'assets':[],'asset_loans':[]}
    employee=u['role']=='employee';args=(u['org'],u['employee']) if employee else (u['org'],)
    loans=[dict(r) for r in c.execute('SELECT l.*,a.name AS asset_name,a.code,e.name AS employee_name FROM asset_loans l JOIN assets a ON a.org=l.org AND a.id=l.asset JOIN employees e ON e.org=l.org AND e.id=l.employee WHERE l.org=?'+(' AND l.employee=?' if employee else '')+' ORDER BY l.id DESC',args)]
    register=[] if employee else [dict(r) for r in c.execute('SELECT a.*,CASE WHEN EXISTS(SELECT 1 FROM asset_loans l WHERE l.org=a.org AND l.asset=a.id AND l.returned_at IS NULL) THEN 1 ELSE 0 END AS assigned FROM assets a WHERE a.org=? ORDER BY a.id DESC',(u['org'],))]
    return {'assets':register,'asset_loans':loans}

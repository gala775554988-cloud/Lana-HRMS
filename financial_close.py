"""Internal monthly reconciliation and two-person closure of journal proposals."""
import json, re, hashlib
import core, grades, structure, approvals, custom_routes, employer_costs
SCHEMA='''
CREATE TABLE IF NOT EXISTS financial_closes(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),period TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('draft','closed','rejected')),creator INTEGER NOT NULL REFERENCES users(id),reviewer INTEGER REFERENCES users(id),note TEXT NOT NULL,decision_note TEXT,manifest TEXT NOT NULL,digest TEXT NOT NULL,at TEXT DEFAULT CURRENT_TIMESTAMP,decided_at TEXT,UNIQUE(org,id));
CREATE UNIQUE INDEX IF NOT EXISTS financial_close_live ON financial_closes(org,period) WHERE status!='rejected';
'''
def period_value(p):
    if not isinstance(p,str) or not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])',p):raise core.Error('الفترة: أدخل شهرًا صحيحًا بصيغة سنة-شهر (2027-02)',field='period')
    return p

def guard(c,org,p):
    if c.execute("SELECT 1 FROM financial_closes WHERE org=? AND period=? AND status='closed'",(org,p)).fetchone():raise core.Error('الفترة المالية مغلقة')

def reconcile(c,u,p):
    grades.require(c,u,'admin','finance');p=period_value(p);org=u['org'];issues=[];entries=[];accounts={}
    run=c.execute('SELECT id,status FROM payroll WHERE org=? AND period=?',(org,p)).fetchone()
    if not run:issues.append('لا يوجد مسير رواتب للفترة')
    elif run['status'] not in ('reviewed','approved'):issues.append('مسير الرواتب غير مراجع')
    elif not c.execute("SELECT 1 FROM ledger_journals WHERE org=? AND run=? AND status='reviewed'",(org,run['id'])).fetchone():issues.append('لا يوجد قيد رواتب مراجع')
    if run and c.execute('SELECT COALESCE(SUM(employer_amount),0) FROM insurance_run_cost WHERE org=? AND run=?',(org,run['id'])).fetchone()[0]>0:
        if not c.execute("SELECT 1 FROM employer_cost_journals WHERE org=? AND run=? AND kind='cost' AND status='reviewed' AND period=?",(org,run['id'],p)).fetchone():issues.append('لا يوجد قيد مراجع لحصة صاحب العمل في التأمينات')
    for table,lines in [('ledger_journals','ledger_lines'),('ledger_supplements','ledger_supplement_lines'),('ledger_reversals','ledger_reversal_lines'),('employer_cost_journals','employer_cost_lines')]:
        for j in c.execute(f"SELECT * FROM {table} WHERE org=? AND period=? AND status!='rejected' ORDER BY id",(org,p)):
            if table=='employer_cost_journals':
                try:employer_costs.validate_journal(c,u,j)
                except core.Error as e:issues.append(str(e))
            ls=[dict(x) for x in c.execute(f'SELECT * FROM {lines} WHERE org=? AND journal=? ORDER BY id',(org,j['id']))];dr=sum(x['debit'] for x in ls);cr=sum(x['credit'] for x in ls)
            if j['status']!='reviewed':issues.append(f'قيد غير مراجع: {table} #{j["id"]}')
            if dr<=0 or dr!=cr:issues.append(f'قيد غير متوازن: {table} #{j["id"]}')
            entries.append({'type':table,'header':dict(j),'lines':ls})
            for x in ls:
                a=accounts.setdefault(x['account'],{'code':x['code'],'name':x['name'],'debit':0,'credit':0});a['debit']+=x['debit'];a['credit']+=x['credit']
    return {'period':p,'run':dict(run) if run else None,'issues':issues,'entries':entries,'accounts':list(accounts.values()),'debit':sum(x['debit'] for x in accounts.values()),'credit':sum(x['credit'] for x in accounts.values())}

def encoded(m):return json.dumps(m,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def propose(c,u,d):
    grades.require(c,u,'admin','finance');p=period_value(d.get('period'));note=structure.clean(d,'note')
    with approvals.atomic(c):
        guard(c,u['org'],p);m=reconcile(c,u,p)
        if m['issues']:raise core.Error('؛ '.join(m['issues']))
        if c.execute("SELECT 1 FROM financial_closes WHERE org=? AND period=? AND status='draft'",(u['org'],p)).fetchone():raise core.Error('توجد مسودة إقفال')
        s=encoded(m);i=c.execute("INSERT INTO financial_closes(org,period,status,creator,note,manifest,digest) VALUES(?,?,'draft',?,?,?,?)",(u['org'],p,u['id'],note,s,hashlib.sha256(s.encode()).hexdigest())).lastrowid;core.audit(c,u,'financial.close.proposed',{'id':i});return i

def decide(c,u,d):
    grades.require(c,u,'admin','finance');decision=d.get('decision');note=structure.clean(d,'note')
    if decision not in ('closed','rejected'):raise core.Error('القرار: اختر إقفال أو رفض',field='decision')
    with approvals.atomic(c):
        r=structure.lookup(c,u,'financial_closes',d.get('id'));a=c.execute('SELECT id,employee FROM users WHERE org=? AND id=?',(u['org'],r['creator'])).fetchone()
        if r['status']!='draft' or not a or custom_routes.identity(a)==custom_routes.identity(u):raise core.Error('يلزم مراجع مستقل ومسودة قائمة')
        if decision=='closed':
            m=reconcile(c,u,r['period'])
            if m['issues'] or encoded(m)!=r['manifest']:raise core.Error('تغيرت المطابقة؛ ارفض المسودة وأنشئ أخرى')
        c.execute('UPDATE financial_closes SET status=?,reviewer=?,decision_note=?,decided_at=CURRENT_TIMESTAMP WHERE org=? AND id=?',(decision,u['id'],note,u['org'],r['id']));core.audit(c,u,'financial.close.'+decision,{'id':r['id']});return r['id']

def snapshot(c,u):
    if u['role'] not in ('admin','finance') or grades.access.profile(c,u):return {}
    rows=[]
    for r in c.execute('SELECT * FROM financial_closes WHERE org=? ORDER BY id DESC',(u['org'],)):
        j=dict(r);m=json.loads(j.pop('manifest'));j.update({k:m[k] for k in ('accounts','debit','credit')});a=c.execute('SELECT id,employee FROM users WHERE org=? AND id=?',(u['org'],r['creator'])).fetchone();j['can_review']=bool(a and r['status']=='draft' and custom_routes.identity(a)!=custom_routes.identity(u));rows.append(j)
    return {'financial_closes':rows}

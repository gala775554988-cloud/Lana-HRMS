"""Employer insurance costs from reviewed frozen amounts, never statutory inference.
Separate additive journals preserve existing payroll and net pay snapshots.
"""
import hashlib, json
import core, grades, structure, approvals, accounting, costing

SCHEMA='''
CREATE TABLE IF NOT EXISTS employer_cost_parts(org INTEGER NOT NULL,run INTEGER NOT NULL,employee INTEGER NOT NULL,center INTEGER NOT NULL,record INTEGER NOT NULL REFERENCES insurance_monthly(id),code TEXT NOT NULL,name TEXT NOT NULL,amount INTEGER NOT NULL CHECK(amount>=0),PRIMARY KEY(org,run,employee,center),FOREIGN KEY(org,run,employee,center) REFERENCES cost_run_parts(org,run,employee,center));
CREATE TABLE IF NOT EXISTS employer_cost_journals(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,run INTEGER NOT NULL,source INTEGER,kind TEXT NOT NULL CHECK(kind IN ('cost','correction')),period TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','reviewed','rejected')),creator INTEGER NOT NULL REFERENCES users(id),reviewer INTEGER REFERENCES users(id),expense INTEGER NOT NULL,payable INTEGER NOT NULL,note TEXT NOT NULL,decision_note TEXT,manifest TEXT NOT NULL DEFAULT '',digest TEXT NOT NULL DEFAULT '',at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(org,id),FOREIGN KEY(org,run) REFERENCES payroll(org,id),FOREIGN KEY(org,source) REFERENCES employer_cost_journals(org,id),FOREIGN KEY(org,expense) REFERENCES ledger_accounts(org,id),FOREIGN KEY(org,payable) REFERENCES ledger_accounts(org,id),CHECK((kind='cost' AND source IS NULL) OR (kind='correction' AND source IS NOT NULL)));
CREATE UNIQUE INDEX IF NOT EXISTS employer_cost_one_run ON employer_cost_journals(org,run) WHERE kind='cost' AND status!='rejected';
CREATE UNIQUE INDEX IF NOT EXISTS employer_cost_one_correction ON employer_cost_journals(org,source) WHERE source IS NOT NULL AND status!='rejected';
CREATE TABLE IF NOT EXISTS employer_cost_lines(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,journal INTEGER NOT NULL,account INTEGER NOT NULL,code TEXT NOT NULL,name TEXT NOT NULL,center TEXT NOT NULL,description TEXT NOT NULL,debit INTEGER NOT NULL CHECK(debit>=0),credit INTEGER NOT NULL CHECK(credit>=0),effect TEXT NOT NULL CHECK(effect IN ('recognition','reversal')),CHECK((debit>0 AND credit=0) OR (credit>0 AND debit=0)),FOREIGN KEY(org,journal) REFERENCES employer_cost_journals(org,id),FOREIGN KEY(org,account) REFERENCES ledger_accounts(org,id));
'''

def freeze(c,u,run):
    """Only immutable run insurance and cost-center ratios are used, including legacy runs."""
    org=u['org']
    if c.execute('SELECT 1 FROM employer_cost_parts WHERE org=? AND run=?',(org,run)).fetchone():
        validate_parts(c,u,run);return
    for r in c.execute('SELECT * FROM insurance_run_cost WHERE org=? AND run=? AND employer_amount>0 ORDER BY employee',(org,run)).fetchall():
        rows=c.execute('SELECT center,bps,code,name FROM cost_run_parts WHERE org=? AND run=? AND employee=? ORDER BY center',(org,run,r['employee'])).fetchall()
        if not rows or sum(x['bps'] for x in rows)!=10000:raise core.Error('توزيع تكلفة المسير الأصلي غير مكتمل')
        amounts=costing.split(r['employer_amount'],[(x['center'],x['bps']) for x in rows])
        c.executemany('INSERT INTO employer_cost_parts VALUES (?,?,?,?,?,?,?,?)',[(org,run,r['employee'],x['center'],r['record'],x['code'],x['name'],amounts[x['center']]) for x in rows])
    validate_parts(c,u,run)

def validate_parts(c,u,run):
    source={r['employee']:r for r in c.execute('SELECT * FROM insurance_run_cost WHERE org=? AND run=? AND employer_amount>0',(u['org'],run))}
    grouped={};actual={}
    for r in c.execute('SELECT * FROM employer_cost_parts WHERE org=? AND run=?',(u['org'],run)):
        if r['employee'] not in source or r['record']!=source[r['employee']]['record']:raise core.Error('مصدر تكلفة صاحب العمل غير مطابق')
        grouped[r['employee']]=grouped.get(r['employee'],0)+r['amount']
        actual[(r['employee'],r['center'])]=(r['code'],r['name'],r['amount'])
    if grouped!={e:r['employer_amount'] for e,r in source.items()}:raise core.Error('توزيع تكلفة صاحب العمل غير مكتمل أو تغير مصدره')
    expected={}
    for e,r in source.items():
        rows=c.execute('SELECT center,bps,code,name FROM cost_run_parts WHERE org=? AND run=? AND employee=? ORDER BY center',(u['org'],run,e)).fetchall()
        if not rows or sum(x['bps'] for x in rows)!=10000:raise core.Error('توزيع تكلفة المسير الأصلي غير مكتمل')
        amounts=costing.split(r['employer_amount'],[(x['center'],x['bps']) for x in rows])
        expected.update({(e,x['center']):(x['code'],x['name'],amounts[x['center']]) for x in rows})
    if actual!=expected:raise core.Error('توزيع تكلفة صاحب العمل لا يطابق النسب المثبتة')
    return sum(grouped.values())

def allocate(c,u,d):
    grades.require(c,u,'admin','finance');r=structure.lookup(c,u,'payroll',d.get('run'))
    with approvals.atomic(c):
        freeze(c,u,r['id']);core.audit(c,u,'employer.cost.allocated',{'run':r['id']})
    return r['id']

def _mapping(c,u,d):
    expense=structure.lookup(c,u,'ledger_accounts',d.get('expense'));payable=structure.lookup(c,u,'ledger_accounts',d.get('payable'))
    if expense['kind']!='expense' or payable['kind']!='liability':raise core.Error('اختر حساب مصروف وحساب التزام لتكلفة صاحب العمل')
    return expense,payable

def _parts(c,org,run):
    return [dict(r) for r in c.execute('SELECT employee,center,record,code,name,amount FROM employer_cost_parts WHERE org=? AND run=? ORDER BY employee,center',(org,run))]

def _lines(c,org,journal):
    return [dict(r) for r in c.execute('SELECT account,code,name,center,description,debit,credit,effect FROM employer_cost_lines WHERE org=? AND journal=? ORDER BY id',(org,journal))]

def _encoded(c,r):
    return json.dumps({'header':{k:r[k] for k in ('org','run','source','kind','period','creator','expense','payable','note')},'parts':_parts(c,r['org'],r['run']),'lines':_lines(c,r['org'],r['id'])},ensure_ascii=False,sort_keys=True,separators=(',',':'))

def validate_journal(c,u,r):
    if validate_parts(c,u,r['run'])<=0:raise core.Error('لا توجد تكلفة موجبة مثبتة')
    encoded=_encoded(c,r)
    if encoded!=r['manifest'] or hashlib.sha256(encoded.encode()).hexdigest()!=r['digest']:raise core.Error('تغيرت بيانات قيد تكلفة صاحب العمل بعد إعداده')
    if r['source'] is not None:
        source=structure.lookup(c,u,'employer_cost_journals',r['source']);original=_encoded(c,source)
        if source['status']!='reviewed' or original!=source['manifest'] or hashlib.sha256(original.encode()).hexdigest()!=source['digest']:raise core.Error('تغير القيد المصدر للتصحيح')
    lines=_lines(c,u['org'],r['id'])
    if sum(x['debit'] for x in lines)<=0 or sum(x['debit'] for x in lines)!=sum(x['credit'] for x in lines):raise core.Error('قيد تكلفة صاحب العمل غير متوازن')

def propose(c,u,d):
    grades.require(c,u,'admin','finance')
    import financial_close
    with approvals.atomic(c):
        run=structure.lookup(c,u,'payroll',d.get('run'));note=structure.clean(d,'note')
        if run['status'] not in ('reviewed','approved'):raise core.Error('يلزم مسير رواتب مراجع')
        if c.execute("SELECT 1 FROM employer_cost_journals WHERE org=? AND run=? AND kind='cost' AND status!='rejected'",(u['org'],run['id'])).fetchone():raise core.Error('يوجد قيد تكلفة صاحب عمل لهذا المسير')
        period=financial_close.period_value(d.get('period',run['period']))
        if period<run['period']:raise core.Error('فترة الاعتراف تسبق المسير')
        if period!=run['period'] and not c.execute("SELECT 1 FROM financial_closes WHERE org=? AND period=? AND status='closed'",(u['org'],run['period'])).fetchone():raise core.Error('تسجل التكلفة في فترة المسير المفتوحة؛ الفترة اللاحقة لمعالجة التاريخ المغلق فقط')
        financial_close.guard(c,u['org'],period);freeze(c,u,run['id'])
        return _create(c,u,run['id'],None,'cost',period,note,*_mapping(c,u,d))

def correct(c,u,d):
    grades.require(c,u,'admin','finance')
    import financial_close
    with approvals.atomic(c):
        source=structure.lookup(c,u,'employer_cost_journals',d.get('source'));note=structure.clean(d,'note')
        if source['status']!='reviewed':raise core.Error('يلزم قيد تكلفة صاحب عمل مراجع')
        validate_journal(c,u,source)
        if c.execute("SELECT 1 FROM employer_cost_journals WHERE org=? AND source=? AND status!='rejected'",(u['org'],source['id'])).fetchone():raise core.Error('يوجد تصحيح لهذا القيد؛ استخدم آخر تصحيح مراجع')
        period=financial_close.period_value(d.get('period',source['period']));financial_close.guard(c,u['org'],period)
        if period<source['period']:raise core.Error('فترة التصحيح تسبق القيد')
        expense,payable=_mapping(c,u,d)
        if (expense['id'],payable['id'])==(source['expense'],source['payable']):raise core.Error('اختر تعيين حسابات مختلفًا للتصحيح')
        return _create(c,u,source['run'],source['id'],'correction',period,note,expense,payable)

def _create(c,u,run,source,kind,period,note,expense,payable):
    total=validate_parts(c,u,run)
    if total<=0:raise core.Error('لا توجد تكلفة صاحب عمل موجبة')
    i=c.execute('INSERT INTO employer_cost_journals(org,run,source,kind,period,creator,expense,payable,note) VALUES (?,?,?,?,?,?,?,?,?)',(u['org'],run,source,kind,period,u['id'],expense['id'],payable['id'],note)).lastrowid
    rows=[]
    if source:
        for x in _lines(c,u['org'],source):
            if x['effect']=='recognition':rows.append((x['account'],x['code'],x['name'],x['center'],'عكس تعيين القيد #'+str(source),x['credit'],x['debit'],'reversal'))
    bycenter={}
    for x in _parts(c,u['org'],run):bycenter[x['code']]=bycenter.get(x['code'],0)+x['amount']
    rows += [(expense['id'],expense['code'],expense['name'],center,'تكلفة صاحب العمل من مبالغ تأمينات مراجعة',amount,0,'recognition') for center,amount in sorted(bycenter.items()) if amount]
    rows.append((payable['id'],payable['code'],payable['name'],'','التزام حصة صاحب العمل — دون صرف أو تقديم خارجي',0,total,'recognition'))
    c.executemany('INSERT INTO employer_cost_lines(org,journal,account,code,name,center,description,debit,credit,effect) VALUES (?,?,?,?,?,?,?,?,?,?)',[(u['org'],i,*x) for x in rows])
    r=structure.lookup(c,u,'employer_cost_journals',i);encoded=_encoded(c,r)
    c.execute('UPDATE employer_cost_journals SET manifest=?,digest=? WHERE org=? AND id=?',(encoded,hashlib.sha256(encoded.encode()).hexdigest(),u['org'],i))
    core.audit(c,u,'employer.cost.proposed',{'id':i,'run':run,'kind':kind,'source':source,'amount':total});return i

def decide(c,u,d):
    grades.require(c,u,'admin','finance')
    import financial_close
    decision=d.get('decision');note=structure.clean(d,'note')
    if decision not in ('reviewed','rejected'):raise core.Error('القرار: اختر مراجعة أو رفض',field='decision')
    with approvals.atomic(c):
        r=structure.lookup(c,u,'employer_cost_journals',d.get('id'))
        if not accounting.can_review(c,u,r):raise core.Error('يلزم مراجع مستقل وقيد مسودة')
        financial_close.guard(c,u['org'],r['period'])
        if decision=='reviewed':validate_journal(c,u,r)
        c.execute("UPDATE employer_cost_journals SET status=?,reviewer=?,decision_note=? WHERE org=? AND id=? AND status='draft'",(decision,u['id'],note,u['org'],r['id']))
        core.audit(c,u,'employer.cost.'+decision,{'id':r['id']});return r['id']

def snapshot(c,u):
    if u['role'] not in ('admin','finance') or grades.access.profile(c,u):return {}
    org=u['org'];journals=[]
    for r in c.execute('SELECT * FROM employer_cost_journals WHERE org=? ORDER BY id DESC',(org,)):
        j={k:r[k] for k in r.keys() if k!='manifest'};j['can_review']=accounting.can_review(c,u,r)
        j['can_correct']=r['status']=='reviewed' and not c.execute("SELECT 1 FROM employer_cost_journals WHERE org=? AND source=? AND status!='rejected'",(org,r['id'])).fetchone()
        j['lines']=_lines(c,org,r['id']);journals.append(j)
    runs=[]
    for r in c.execute('SELECT p.id,p.period,p.status,COALESCE(SUM(i.employer_amount),0) amount FROM payroll p JOIN insurance_run_cost i ON i.org=p.org AND i.run=p.id WHERE p.org=? GROUP BY p.id ORDER BY p.period DESC',(org,)):
        x=dict(r);x['allocated']=c.execute('SELECT COALESCE(SUM(amount),0) FROM employer_cost_parts WHERE org=? AND run=?',(org,r['id'])).fetchone()[0];runs.append(x)
    return {'employer_cost_journals':journals,'employer_cost_runs':runs,'employer_cost_summary':[dict(r) for r in c.execute('SELECT p.period,x.code,x.name,SUM(x.amount) amount FROM employer_cost_parts x JOIN payroll p ON p.org=x.org AND p.id=x.run WHERE x.org=? GROUP BY x.run,p.period,p.status,x.code,x.name ORDER BY p.period DESC,x.code',(org,))]}

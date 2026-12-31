"""Internal payroll journal proposals in integer halalas; no external posting or payment."""
import core, grades, structure, approvals, custom_routes
SCHEMA='''
CREATE TABLE IF NOT EXISTS ledger_accounts(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),code TEXT NOT NULL,name TEXT NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('expense','liability','asset','clearing')),UNIQUE(org,id),UNIQUE(org,code));
CREATE TABLE IF NOT EXISTS ledger_journals(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,run INTEGER NOT NULL,period TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','reviewed','rejected')),creator INTEGER NOT NULL REFERENCES users(id),reviewer INTEGER REFERENCES users(id),note TEXT NOT NULL,decision_note TEXT,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(org,id),FOREIGN KEY(org,run) REFERENCES payroll(org,id));
CREATE UNIQUE INDEX IF NOT EXISTS ledger_one_live_run ON ledger_journals(org,run) WHERE status!='rejected';
CREATE TABLE IF NOT EXISTS ledger_lines(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,journal INTEGER NOT NULL,account INTEGER NOT NULL,code TEXT NOT NULL,name TEXT NOT NULL,center TEXT NOT NULL,description TEXT NOT NULL,debit INTEGER NOT NULL CHECK(debit>=0),credit INTEGER NOT NULL CHECK(credit>=0),CHECK((debit>0 AND credit=0) OR (credit>0 AND debit=0)),FOREIGN KEY(org,journal) REFERENCES ledger_journals(org,id),FOREIGN KEY(org,account) REFERENCES ledger_accounts(org,id));
'''
def create(c,u,d):
    grades.require(c,u,'admin','finance');code=structure.clean(d,'code').upper();name=structure.clean(d,'name');kind=d.get('kind')
    if kind not in ('expense','liability','asset','clearing'):raise core.Error('نوع الحساب: اختر مصروفًا أو التزامًا أو أصلًا أو حساب تسوية',field='kind')
    if c.execute('SELECT 1 FROM ledger_accounts WHERE org=? AND code=?',(u['org'],code)).fetchone():raise core.Error('رمز الحساب مكرر')
    i=c.execute('INSERT INTO ledger_accounts(org,code,name,kind) VALUES(?,?,?,?)',(u['org'],code,name,kind)).lastrowid;core.audit(c,u,'ledger.account.created',{'id':i});return i

def propose(c,u,d):
    grades.require(c,u,'admin','finance');org=u['org'];note=structure.clean(d,'note')
    with approvals.atomic(c):
        run=structure.lookup(c,u,'payroll',d.get('run'))
        if run['status']!='approved':raise core.Error('يتطلب اقتراح القيد الاعتماد النهائي للمسير أولًا (حالة «معتمد»)')
        if c.execute("SELECT 1 FROM ledger_journals WHERE org=? AND run=? AND status!='rejected'",(org,run['id'])).fetchone():raise core.Error('يوجد قيد غير مرفوض لهذا المسير')
        exp=structure.lookup(c,u,'ledger_accounts',d.get('expense'));pay=structure.lookup(c,u,'ledger_accounts',d.get('payable'));ded=structure.lookup(c,u,'ledger_accounts',d.get('clearing'))
        if exp['kind']!='expense' or pay['kind']!='liability' or ded['kind']!='clearing' or len({exp['id'],pay['id'],ded['id']})!=3:raise core.Error('تعيين الحسابات: اختر ثلاثة حسابات مختلفة — مصروف والتزام وتسوية كلٌّ في حقله',field='expense')
        import financial_close
        financial_close.guard(c,org,run['period'])
        source=c.execute('SELECT COALESCE(SUM(base+allowance),0),COALESCE(SUM(net),0),COALESCE(SUM(deduction),0) FROM payroll_lines WHERE org=? AND run=?',(org,run['id'])).fetchone();gross,net,discount=source
        if gross<=0 or net<0 or discount<0 or gross!=net+discount:raise core.Error('مبالغ المسير غير متوازنة أو فارغة')
        # Verify each employee snapshot, not just the aggregate.
        invalid=c.execute('''SELECT 1 FROM payroll_lines l LEFT JOIN (SELECT employee,SUM(gross) g,SUM(net) n FROM cost_run_parts WHERE org=? AND run=? GROUP BY employee) x ON x.employee=l.employee WHERE l.org=? AND l.run=? AND (x.g IS NULL OR x.g!=l.base+l.allowance OR x.n!=l.net OR l.base+l.allowance!=l.net+l.deduction)''',(org,run['id'],org,run['id'])).fetchone()
        rows=c.execute('SELECT code,SUM(gross) AS gross FROM cost_run_parts WHERE org=? AND run=? GROUP BY code ORDER BY code',(org,run['id'])).fetchall()
        if invalid or sum(r['gross'] for r in rows)!=gross:raise core.Error('توزيع التكلفة غير مكتمل أو غير مطابق للمسير')
        i=c.execute('INSERT INTO ledger_journals(org,run,period,creator,note) VALUES(?,?,?,?,?)',(org,run['id'],run['period'],u['id'],note)).lastrowid
        def line(a,center,desc,debit,credit):
            if debit or credit:c.execute('INSERT INTO ledger_lines(org,journal,account,code,name,center,description,debit,credit) VALUES(?,?,?,?,?,?,?,?,?)',(org,i,a['id'],a['code'],a['name'],center,desc,debit,credit))
        for r in rows:line(exp,r['code'],'إجمالي الرواتب',r['gross'],0)
        line(pay,'','صافي الرواتب المستحق',0,net);line(ded,'','خصومات المسير المجمعة - تحتاج تسوية تفصيلية',0,discount)
        core.audit(c,u,'ledger.journal.proposed',{'id':i,'run':run['id']});return i

def can_review(c,u,r):
    a=c.execute('SELECT id,employee FROM users WHERE org=? AND id=?',(u['org'],r['creator'])).fetchone()
    return bool(r['status']=='draft' and a and custom_routes.identity(a)!=custom_routes.identity(u))

def decide(c,u,d):
    grades.require(c,u,'admin','finance');note=structure.clean(d,'note');decision=d.get('decision')
    if decision not in ('reviewed','rejected'):raise core.Error('القرار: اختر مراجعة/اعتماد أو رفض',field='decision')
    with approvals.atomic(c):
        r=structure.lookup(c,u,'ledger_journals',d.get('id'))
        if not can_review(c,u,r):raise core.Error('يلزم مراجع مستقل وقيد مسودة')
        if decision=='reviewed':
            debit,credit=c.execute('SELECT COALESCE(SUM(debit),0),COALESCE(SUM(credit),0) FROM ledger_lines WHERE org=? AND journal=?',(u['org'],r['id'])).fetchone()
            if debit<=0 or debit!=credit:raise core.Error('القيد غير متوازن')
        if c.execute("UPDATE ledger_journals SET status=?,reviewer=?,decision_note=? WHERE org=? AND id=? AND status='draft'",(decision,u['id'],note,u['org'],r['id'])).rowcount!=1:raise core.Error('تمت المراجعة مسبقًا')
        core.audit(c,u,'ledger.journal.'+decision,{'id':r['id']});return r['id']

def snapshot(c,u):
    if u['role'] not in ('admin','finance') or grades.access.profile(c,u):return {}
    org=u['org'];journals=[]
    for r in c.execute('SELECT * FROM ledger_journals WHERE org=? ORDER BY id DESC',(org,)):
        j=dict(r);j['can_review']=can_review(c,u,r);j['lines']=[dict(x) for x in c.execute('SELECT code,name,center,description,debit,credit FROM ledger_lines WHERE org=? AND journal=? ORDER BY id',(org,r['id']))];journals.append(j)
    return {'ledger_accounts':[dict(x) for x in c.execute('SELECT * FROM ledger_accounts WHERE org=? ORDER BY code',(org,))],'ledger_journals':journals}

# Separate supplemental journals preserve existing payroll journal snapshots.
SCHEMA += '''
CREATE TABLE IF NOT EXISTS ledger_supplements(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('loan','settlement')),source INTEGER NOT NULL,period TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','reviewed','rejected')),creator INTEGER NOT NULL REFERENCES users(id),reviewer INTEGER REFERENCES users(id),note TEXT NOT NULL,decision_note TEXT,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(org,id));
CREATE UNIQUE INDEX IF NOT EXISTS ledger_supplement_live ON ledger_supplements(org,kind,source) WHERE status!='rejected';
CREATE TABLE IF NOT EXISTS ledger_supplement_lines(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,journal INTEGER NOT NULL,account INTEGER NOT NULL,code TEXT NOT NULL,name TEXT NOT NULL,description TEXT NOT NULL,debit INTEGER NOT NULL CHECK(debit>=0),credit INTEGER NOT NULL CHECK(credit>=0),CHECK((debit>0 AND credit=0) OR (credit>0 AND debit=0)),FOREIGN KEY(org,journal) REFERENCES ledger_supplements(org,id),FOREIGN KEY(org,account) REFERENCES ledger_accounts(org,id));
'''

def supplement(c,u,d):
    grades.require(c,u,'admin','finance');org=u['org'];kind=d.get('kind');note=structure.clean(d,'note');lines=[]
    def account(key,kind):
        a=structure.lookup(c,u,'ledger_accounts',d.get(key))
        if a['kind']!=kind:raise core.Error('الحساب: الحساب المختار ليس من النوع المطلوب لهذا البند — اختر حسابًا آخر',field=key)
        return a
    def add(a,desc,dr=0,cr=0):
        if dr or cr:lines.append((a['id'],a['code'],a['name'],desc,dr,cr))
    with approvals.atomic(c):
        if kind=='loan':
            l=structure.lookup(c,u,'loans',d.get('source'))
            if l['status']!='disbursed' or not l['disbursement_ref'] or not l['disbursed_at']:raise core.Error('يلزم إثبات الصرف الخارجي')
            source=l['id'];period=l['disbursed_at'][:7];receivable=account('receivable','asset');cash=account('cash','asset')
            if receivable['id']==cash['id']:raise core.Error('يجب فصل النقد عن الذمم')
            add(receivable,'سلفة موظف - '+str(source),dr=l['principal']);add(cash,'صرف خارجي مسجل - '+str(source),cr=l['principal'])
        elif kind=='settlement':
            j=structure.lookup(c,u,'ledger_journals',d.get('source'))
            if j['status']!='reviewed':raise core.Error('يلزم قيد رواتب مراجع')
            source=j['id'];period=j['period'];run=j['run']
            # Recover only amounts already represented in the original journal.
            loan_rows=c.execute('''SELECT i.amount,i.loan FROM loan_payroll_proposals p JOIN loan_installments i ON i.org=p.org AND i.id=p.installment WHERE p.org=? AND p.run=?''',(org,run)).fetchall()
            claims=c.execute('''SELECT x.id,x.amount,x.kind FROM expense_claims x JOIN payroll_adjustment_lines p ON p.org=x.org AND p.adjustment=x.adjustment JOIN payroll_adjustments a ON a.org=p.org AND a.id=p.adjustment WHERE x.org=? AND p.run=? AND x.status='approved' AND a.status='approved' AND a.kind='allowance' AND a.amount=x.amount''',(org,run)).fetchall()
            loan_total=sum(r['amount'] for r in loan_rows);claim_total=sum(r['amount'] for r in claims)
            orig=c.execute('SELECT l.*,a.kind FROM ledger_lines l JOIN ledger_accounts a ON a.org=l.org AND a.id=l.account WHERE l.org=? AND l.journal=?',(org,source)).fetchall()
            if loan_total:
                clearing=[r for r in orig if r['kind']=='clearing' and r['credit']>0]
                if len(clearing)!=1 or loan_total>clearing[0]['credit']:raise core.Error('تسوية الخصومات غير مطابقة')
                receivable=account('receivable','asset')
                for r in loan_rows:
                    prior=c.execute('''SELECT l.account FROM ledger_supplements s JOIN ledger_supplement_lines l ON l.org=s.org AND l.journal=s.id WHERE s.org=? AND s.kind='loan' AND s.source=? AND s.status='reviewed' AND l.debit>0''',(org,r['loan'])).fetchone()
                    if not prior or prior[0]!=receivable['id']:raise core.Error('يلزم قيد صرف سلفة مراجع بنفس حساب الذمم')
                add(structure.lookup(c,u,'ledger_accounts',clearing[0]['account']),'إعادة تصنيف أقساط السلف',dr=loan_total);add(receivable,'أقساط ضمن مسير مراجع - ليست تحصيلًا مؤكدًا',cr=loan_total)
            if claim_total:
                # No new expense recognition: reclassify payroll expense already booked.
                original=[r for r in orig if r['kind']=='expense' and r['debit']>0];expense_ids={r['account'] for r in original}
                if len(expense_ids)!=1 or claim_total>sum(r['debit'] for r in original):raise core.Error('مصروف المسير غير مطابق')
                a=structure.lookup(c,u,'ledger_accounts',next(iter(expense_ids)));b=account('claim_expense','expense')
                if a['id']==b['id']:raise core.Error('يلزم حساب مصروفات مستقل')
                add(b,'مصروفات وانتدابات وتعويضات ضمن المسير',dr=claim_total);add(a,'إعادة تصنيف مصروف الرواتب دون زيادة التكلفة',cr=claim_total)
        else:raise core.Error('نوع القيد: اختر نوع قيد صحيحًا من القائمة',field='kind')
        import financial_close
        financial_close.guard(c,org,period)
        if not lines or sum(x[4] for x in lines)!=sum(x[5] for x in lines):raise core.Error('لا توجد مبالغ قابلة للتسوية أو القيد غير متوازن')
        if c.execute("SELECT 1 FROM ledger_supplements WHERE org=? AND kind=? AND source=? AND status!='rejected'",(org,kind,source)).fetchone():raise core.Error('يوجد قيد قائم لهذا المصدر')
        i=c.execute('INSERT INTO ledger_supplements(org,kind,source,period,creator,note) VALUES(?,?,?,?,?,?)',(org,kind,source,period,u['id'],note)).lastrowid
        c.executemany('INSERT INTO ledger_supplement_lines(org,journal,account,code,name,description,debit,credit) VALUES(?,?,?,?,?,?,?,?)',[(org,i,*l) for l in lines]);core.audit(c,u,'ledger.supplement.proposed',{'id':i,'kind':kind,'source':source});return i

def supplement_decide(c,u,d):
    grades.require(c,u,'admin','finance');decision=d.get('decision');note=structure.clean(d,'note')
    if decision not in ('reviewed','rejected'):raise core.Error('القرار: اختر مراجعة/اعتماد أو رفض',field='decision')
    with approvals.atomic(c):
        r=structure.lookup(c,u,'ledger_supplements',d.get('id'))
        if not can_review(c,u,r):raise core.Error('يلزم مراجع مستقل')
        dr,cr=c.execute('SELECT COALESCE(SUM(debit),0),COALESCE(SUM(credit),0) FROM ledger_supplement_lines WHERE org=? AND journal=?',(u['org'],r['id'])).fetchone()
        if decision=='reviewed' and (dr<=0 or dr!=cr):raise core.Error('القيد غير متوازن')
        if c.execute("UPDATE ledger_supplements SET status=?,reviewer=?,decision_note=? WHERE org=? AND id=? AND status='draft'",(decision,u['id'],note,u['org'],r['id'])).rowcount!=1:raise core.Error('تمت المراجعة مسبقًا')
        core.audit(c,u,'ledger.supplement.'+decision,{'id':r['id']});return r['id']

_base_snapshot=snapshot
def snapshot(c,u):
    result=_base_snapshot(c,u)
    if not result:return result
    result['ledger_supplements']=[]
    for r in c.execute('SELECT * FROM ledger_supplements WHERE org=? ORDER BY id DESC',(u['org'],)):
        j=dict(r);j['can_review']=can_review(c,u,r);j['lines']=[dict(x) for x in c.execute('SELECT code,name,description,debit,credit FROM ledger_supplement_lines WHERE org=? AND journal=? ORDER BY id',(u['org'],r['id']))];result['ledger_supplements'].append(j)
    return result

# Corrections are additive; original approved journals and source records stay intact.
SCHEMA += '''
CREATE TABLE IF NOT EXISTS ledger_reversals(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),source_type TEXT NOT NULL CHECK(source_type IN ('payroll','supplement')),source INTEGER NOT NULL,period TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','reviewed','rejected')),creator INTEGER NOT NULL REFERENCES users(id),reviewer INTEGER REFERENCES users(id),note TEXT NOT NULL,decision_note TEXT,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(org,id));
CREATE UNIQUE INDEX IF NOT EXISTS ledger_reversal_live ON ledger_reversals(org,source_type,source) WHERE status!='rejected';
CREATE TABLE IF NOT EXISTS ledger_reversal_lines(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,journal INTEGER NOT NULL,account INTEGER NOT NULL,code TEXT NOT NULL,name TEXT NOT NULL,center TEXT NOT NULL,description TEXT NOT NULL,debit INTEGER NOT NULL CHECK(debit>=0),credit INTEGER NOT NULL CHECK(credit>=0),CHECK((debit>0 AND credit=0) OR (credit>0 AND debit=0)),FOREIGN KEY(org,journal) REFERENCES ledger_reversals(org,id),FOREIGN KEY(org,account) REFERENCES ledger_accounts(org,id));
'''

def reverse(c,u,d):
    grades.require(c,u,'admin','finance')
    import financial_close
    kind=d.get('source_type');period=financial_close.period_value(d.get('period'));note=structure.clean(d,'note')
    if kind not in ('payroll','supplement'):raise core.Error('نوع القيد: اختر نوع قيد صحيحًا من القائمة',field='kind')
    table,lines=('ledger_journals','ledger_lines') if kind=='payroll' else ('ledger_supplements','ledger_supplement_lines')
    with approvals.atomic(c):
        source=structure.lookup(c,u,table,d.get('source'))
        if source['status']!='reviewed' or period<source['period']:raise core.Error('يلزم قيد مراجع وفترة تصحيح لاحقة أو مساوية')
        financial_close.guard(c,u['org'],period)
        if c.execute("SELECT 1 FROM ledger_reversals WHERE org=? AND source_type=? AND source=? AND status!='rejected'",(u['org'],kind,source['id'])).fetchone():raise core.Error('يوجد قيد عكسي قائم')
        rows=c.execute(f'SELECT * FROM {lines} WHERE org=? AND journal=? ORDER BY id',(u['org'],source['id'])).fetchall()
        if not rows or sum(x['debit'] for x in rows)<=0 or sum(x['debit'] for x in rows)!=sum(x['credit'] for x in rows):raise core.Error('المصدر غير متوازن')
        i=c.execute('INSERT INTO ledger_reversals(org,source_type,source,period,creator,note) VALUES (?,?,?,?,?,?)',(u['org'],kind,source['id'],period,u['id'],note)).lastrowid
        c.executemany('INSERT INTO ledger_reversal_lines(org,journal,account,code,name,center,description,debit,credit) VALUES (?,?,?,?,?,?,?,?,?)',[(u['org'],i,x['account'],x['code'],x['name'],x['center'] if 'center' in x.keys() else '',f'عكس {kind} #{source["id"]}',x['credit'],x['debit']) for x in rows])
        replacement=d.get('replacement',[])
        if not isinstance(replacement,list) or len(replacement)>100:raise core.Error('بنود التصحيح: أضف بندًا واحدًا على الأقل بحد أقصى 100 بند',field='replacement')
        corrected=[]
        for item in replacement:
            if not isinstance(item,dict):raise core.Error('بند التصحيح: كل بند يحتاج حسابًا ومبلغًا صحيحين',field='replacement')
            a=structure.lookup(c,u,'ledger_accounts',item.get('account'))
            dr=core.riyals_to_halalas(item['debit_riyals'],'correct_amount','مبلغ القيد البديل') if 'debit_riyals' in item else core.nonnegative(item.get('debit',0),field='correct_amount',label='مبلغ القيد البديل')
            cr=core.riyals_to_halalas(item['credit_riyals'],'correct_amount','مبلغ القيد البديل') if 'credit_riyals' in item else core.nonnegative(item.get('credit',0),field='correct_amount',label='مبلغ القيد البديل')
            center=item.get('center','');description=item.get('description','تصحيح القيد')
            if (dr>0)==(cr>0) or not isinstance(center,str) or len(center)>100 or not isinstance(description,str) or not 1<=len(description.strip())<=500:raise core.Error('بند التصحيح: طرف واحد موجب (مدين أو دائن) وبيان حتى 500 حرف ومركز تكلفة حتى 100 حرف',field='replacement')
            corrected.append((u['org'],i,a['id'],a['code'],a['name'],center,description.strip(),dr,cr))
        if corrected and sum(x[-2] for x in corrected)!=sum(x[-1] for x in corrected):raise core.Error('قيد التصحيح: إجمالي المدين يجب أن يساوي إجمالي الدائن',field='replacement')
        c.executemany('INSERT INTO ledger_reversal_lines(org,journal,account,code,name,center,description,debit,credit) VALUES (?,?,?,?,?,?,?,?,?)',corrected)
        core.audit(c,u,'ledger.reversal.proposed',{'id':i,'source_type':kind,'source':source['id'],'replacement_lines':len(corrected)});return i

def reverse_decide(c,u,d):
    grades.require(c,u,'admin','finance')
    import financial_close
    decision=d.get('decision');note=structure.clean(d,'note')
    if decision not in ('reviewed','rejected'):raise core.Error('القرار: اختر مراجعة/اعتماد أو رفض',field='decision')
    with approvals.atomic(c):
        r=structure.lookup(c,u,'ledger_reversals',d.get('id'))
        if not can_review(c,u,r):raise core.Error('يلزم مراجع مستقل ومسودة قائمة')
        financial_close.guard(c,u['org'],r['period'])
        dr,cr=c.execute('SELECT COALESCE(SUM(debit),0),COALESCE(SUM(credit),0) FROM ledger_reversal_lines WHERE org=? AND journal=?',(u['org'],r['id'])).fetchone()
        if decision=='reviewed' and (dr<=0 or dr!=cr):raise core.Error('القيد غير متوازن')
        c.execute("UPDATE ledger_reversals SET status=?,reviewer=?,decision_note=? WHERE org=? AND id=? AND status='draft'",(decision,u['id'],note,u['org'],r['id']))
        core.audit(c,u,'ledger.reversal.'+decision,{'id':r['id']});return r['id']

_snapshot_with_supplements=snapshot
def snapshot(c,u):
    result=_snapshot_with_supplements(c,u)
    if not result:return result
    result['ledger_reversals']=[]
    for r in c.execute('SELECT * FROM ledger_reversals WHERE org=? ORDER BY id DESC',(u['org'],)):
        j=dict(r);j['can_review']=can_review(c,u,r)
        j['lines']=[dict(x) for x in c.execute('SELECT code,name,center,description,debit,credit FROM ledger_reversal_lines WHERE org=? AND journal=? ORDER BY id',(u['org'],r['id']))]
        result['ledger_reversals'].append(j)
    return result

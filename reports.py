"""Role-scoped, read-only reports and per-user dashboard preferences."""
import datetime as dt
import io, json, zipfile
from xml.etree.ElementTree import Element, SubElement, tostring
import core, scheduling

SCHEMA='''CREATE TABLE IF NOT EXISTS dashboard_preferences(user_id INTEGER PRIMARY KEY REFERENCES users(id), widgets TEXT NOT NULL);'''
REPORTS={
 'employees':('دليل الموظفين',('admin','hr','finance'),['الرقم الوظيفي','الاسم','القسم','الحالة']),
 'leave':('طلبات الإجازة',('admin','hr'),['الموظف','البداية','النهاية','الأيام','الحالة','نوع الإجازة']),
 'attendance':('مراجعة الحضور المجدول',('admin','hr'),['الموظف','اليوم','الفترة','الحضور','الانصراف','التأخير بالدقائق','الخروج المبكر بالدقائق','الحالة']),
 'payroll':('مسيرات الرواتب (مسودات ومراجعات)',('admin','finance'),['الفترة','الحالة','عدد الموظفين','صافي المسير (ريال)']),
 'costing':('توزيع تكلفة الرواتب',('admin','finance'),['الفترة','حالة المسير','رمز المركز','مركز التكلفة','الإجمالي قبل الخصم (ريال)','الصافي (ريال)','عدد الموظفين']),
 'employer_costing':('توزيع تكلفة صاحب العمل',('admin','finance'),['الفترة','حالة المسير','رمز المركز','مركز التكلفة','حصة صاحب العمل (ريال)']),
 'tasks':('المهام والتكليفات',('admin','hr'),['الموظف','المهمة','الاستحقاق','الأولوية','الحالة']),
}
STATUS={'pending':'قيد المراجعة','approved':'معتمد','rejected':'مرفوض','draft':'مسودة','reviewed':'تمت المراجعة','scheduled':'مجدول','leave_conflict':'تعارض إجازة','leave':'إجازة','exception':'استثناء','complete':'مكتمل','incomplete':'غير مكتمل','missing_review':'يحتاج مراجعة','open':'مفتوحة','progress':'قيد التنفيذ','submitted':'مرسلة للمراجعة','closed':'مغلقة','cancelled':'ملغاة','normal':'عادي','high':'عالٍ','urgent':'عاجل'}
WIDGETS={'employees':('الموظفون النشطون',('admin','hr','finance','employee')),'leave':('طلبات الإجازة المعلقة',('admin','hr','employee')),'payroll':('مسيرات الرواتب',('admin','finance')),'tasks':('المهام غير المكتملة',('admin','hr','employee'))}
LIMIT=5000

def date_range(d):
    try:
        start=core.date_value(d.get('start'),'start','من تاريخ');end=core.date_value(d.get('end'),'end','إلى تاريخ')
    except (ValueError,TypeError,KeyError):raise core.Error('حدد تاريخ البداية والنهاية')
    if start>end or (end-start).days>366:raise core.Error('فترة التقرير: النهاية بعد البداية وبحد أقصى 367 يومًا',field='end')
    return start.isoformat(),end.isoformat()

def build(c,u,d):
    key=d.get('kind'); info=REPORTS.get(key)
    if not info:raise core.Error('نوع التقرير غير معروف')
    title,roles,headers=info
    import role_scope
    persona=role_scope.persona(c,u)
    scope=role_scope.scope_employee_ids(c,u,permission='reports.view')
    import permissions as _perm
    scoped=(persona in ('supervisor','manager')
            or 'reports.view' in _perm.grants_for(c,u)) \
        and scope is not None and key in ('employees','leave','attendance','tasks')
    if scope is not None and key in ('payroll','costing','employer_costing'):
        raise core.Error('هذا التقرير على مستوى المنشأة ويحتاج نطاق «الكل»')
    if persona=='payroll' and key=='payroll':
        pass
    elif not scoped:
        core.require(u,*roles)
    org=u['org']; args=[org]; filters=[];start=end=None
    if key!='employees':start,end=date_range(d)
    if key=='employees':
        sql='SELECT e.number,e.name,e.department,e.active FROM employees e WHERE e.org=?';status=d.get('active','all')
        if status not in ('all','active','archived'):raise core.Error('الحالة: اختر الكل أو نشط أو مؤرشف',field='status')
        if status!='all':filters.append('e.active=?');args.append(int(status=='active'))
        order='e.id'; transform=lambda r:[r[0],r[1],r[2],'نشط' if r[3] else 'مؤرشف']
    elif key=='leave':
        sql="SELECT e.name,r.start,r.end,r.days,r.status,COALESCE(t.name,'سنوية') FROM requests r JOIN employees e ON e.org=r.org AND e.id=r.employee LEFT JOIN leave_type_requests t ON t.org=r.org AND t.request_id=r.id WHERE r.org=?";filters.append('r.start<=? AND r.end>=?');args.extend([end,start]);order='r.start,r.id';transform=lambda r:[*r[:4],STATUS[r[4]],r[5]]
    elif key=='attendance':
        sql="""SELECT e.name,d.day,s.name AS shift_name,s.start,s.end,s.grace,COALESCE(f.flex,0) AS flex,a.arrival,a.departure,EXISTS(SELECT 1 FROM requests r WHERE r.org=d.org AND r.employee=d.employee AND r.status='approved' AND d.day BETWEEN r.start AND r.end) AS on_leave FROM shift_days d JOIN employees e ON e.org=d.org AND e.id=d.employee JOIN shifts s ON s.org=d.org AND s.id=d.shift LEFT JOIN shift_flex f ON f.org=s.org AND f.shift=s.id LEFT JOIN attendance a ON a.org=d.org AND a.employee=d.employee AND a.day=d.day WHERE d.org=?""";filters.append('d.day BETWEEN ? AND ?');args.extend([start,end]);order='d.day,d.id'
        today=dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).date().isoformat()
        def transform(r):
            x=scheduling.evaluate(r,today);return [x['name'],x['day'],x['shift_name'],x['arrival'],x['departure'],x['late'],x['early'],STATUS[x['status']]]
    elif key=='payroll':
        sql='SELECT p.period,p.status,COUNT(l.employee),COALESCE(SUM(l.net),0) FROM payroll p LEFT JOIN payroll_lines l ON l.org=p.org AND l.run=p.id WHERE p.org=?';filters.append('p.period BETWEEN ? AND ?');args.extend([start[:7],end[:7]]);order='p.period';transform=lambda r:[r[0],STATUS[r[1]],r[2],r[3]/100]
    elif key=='employer_costing':
        import grades, employer_costs
        grades.require(c,u,'admin','finance')
        for run in c.execute('SELECT id FROM payroll WHERE org=? AND period BETWEEN ? AND ?',(org,start[:7],end[:7])):
            employer_costs.validate_parts(c,u,run['id'])
        sql='SELECT p.period,p.status,x.code,x.name,SUM(x.amount) FROM employer_cost_parts x JOIN payroll p ON p.org=x.org AND p.id=x.run WHERE x.org=?';filters.append('p.period BETWEEN ? AND ?');args.extend([start[:7],end[:7]]);order='p.period,x.code';transform=lambda r:[r[0],STATUS[r[1]],r[2],r[3],r[4]/100]
    elif key=='costing':
        import grades
        grades.require(c,u,'admin','finance')
        sql='SELECT p.period,p.status,x.code,x.name,SUM(x.gross),SUM(x.net),COUNT(*) FROM cost_run_parts x JOIN payroll p ON p.org=x.org AND p.id=x.run WHERE x.org=?';filters.append('p.period BETWEEN ? AND ?');args.extend([start[:7],end[:7]]);order='p.period,x.code';transform=lambda r:[r[0],STATUS[r[1]],r[2],r[3],r[4]/100,r[5]/100,r[6]]
    else:
        sql='SELECT e.name,t.title,t.due,t.priority,t.status FROM work_tasks t JOIN employees e ON e.org=t.org AND e.id=t.assignee WHERE t.org=?';filters.append('t.due BETWEEN ? AND ?');args.extend([start,end]);order='t.due,t.id';transform=lambda r:[*r[:3],STATUS[r[3]],STATUS[r[4]]]
    if scoped and scope is not None:
        col='e.id' if key=='employees' else 'r.employee' if key=='leave' else 'd.employee' if key=='attendance' else 't.assignee'
        if not scope:filters.append('1=0')
        else:
            filters.append(col+' IN (%s)'%(','.join('?'*len(scope))))
            args+=sorted(scope)
    dep=d.get('department','')
    if dep:
        if key in ('payroll','costing','employer_costing') or not isinstance(dep,str) or len(dep)>120:raise core.Error('فلتر القسم غير متاح')
        filters.append('e.department=?');args.append(dep)
    sql+= ''.join(' AND '+f for f in filters)+(' GROUP BY p.id' if key=='payroll' else ' GROUP BY x.run,p.period,p.status,x.code,x.name' if key in ('costing','employer_costing') else '')+' ORDER BY '+order+' LIMIT ?';args.append(LIMIT+1)
    rows=c.execute(sql,args).fetchall()
    if len(rows)>LIMIT:raise core.Error('التقرير يتجاوز 5000 سجل؛ قلّص نطاق البحث')
    result={'kind':key,'title':title,'headers':headers,'rows':[transform(r) for r in rows],'start':start,'end':end,'department':dep,'active':d.get('active','all') if key=='employees' else None}
    import ui_workspace
    b=ui_workspace.brand(c,u);result['brand']={k:b[k] for k in ('display_name','letterhead','has_logo','logo_url')}
    core.audit(c,u,'report.generated',{'kind':key,'start':start,'end':end,'count':len(rows),'department':dep})
    return result

def preferences(c,u):
    import role_scope
    persona=role_scope.persona(c,u)
    allowed=[k for k,(_,roles) in WIDGETS.items() if u['role'] in roles or persona in ('supervisor','manager') or (persona=='hr_manager' and 'finance' in roles)]
    row=c.execute('SELECT widgets FROM dashboard_preferences WHERE user_id=?',(u['id'],)).fetchone()
    selected=[k for k in json.loads(row[0]) if k in allowed] if row else allowed
    return {'dashboard_widgets':selected,'dashboard_options':{k:WIDGETS[k][0] for k in allowed},'report_options':{k:v[0] for k,v in REPORTS.items() if u['role'] in v[1] or (persona=='hr_manager' and 'finance' in v[1]) or (persona in ('supervisor','manager') and k in ('employees','leave','attendance','tasks')) or (persona=='payroll' and k=='payroll')}}

def save_preferences(c,u,d):
    v=d.get('widgets');allowed=preferences(c,u)['dashboard_options']
    if not isinstance(v,list) or len(v)>len(allowed) or any(not isinstance(k,str) or k not in allowed for k in v) or len(set(v))!=len(v):raise core.Error('مؤشرات لوحة التحكم: اختر مؤشرات معروفة دون تكرار',field='widgets')
    c.execute('INSERT INTO dashboard_preferences VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET widgets=excluded.widgets',(u['id'],json.dumps(v)));return u['id']

# Minimal, valid XLSX: text is always inline string, never a formula.
NS='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
def xlsx(report):
    root=Element('worksheet',xmlns=NS);views=SubElement(root,'sheetViews');SubElement(views,'sheetView',workbookViewId='0',rightToLeft='1');data=SubElement(root,'sheetData')
    for i,values in enumerate([report['headers'],*report['rows']],1):
        row=SubElement(data,'row',r=str(i))
        for j,v in enumerate(values):
            col=j+1;letters=''
            while col:
                col,rem=divmod(col-1,26);letters=chr(65+rem)+letters
            cell=SubElement(row,'c',r=f'{letters}{i}')
            if isinstance(v,(int,float)) and not isinstance(v,bool):SubElement(cell,'v').text=str(v)
            else:
                cell.set('t','inlineStr');t=SubElement(SubElement(cell,'is'),'t',{'xml:space':'preserve'});t.text=''.join(ch for ch in str(v if v is not None else '') if ch in '\t\r\n' or (ord(ch)>=32 and ord(ch) not in (0xfffe,0xffff)))
    # Excel page headers keep existing cell coordinates and numeric data intact.
    brand=report.get('brand')
    if brand:
        def literal(value):return ''.join(ch for ch in str(value or '') if ord(ch)>=32).replace('&','&&')[:400]
        header=SubElement(root,'headerFooter')
        SubElement(header,'oddHeader').text='&C'+literal(brand.get('display_name'))+' — '+literal(report.get('title'))
        SubElement(header,'oddFooter').text='&C'+literal(brand.get('letterhead'))+'&R&P / &N'
    rel='http://schemas.openxmlformats.org/package/2006/relationships';off='http://schemas.openxmlformats.org/officeDocument/2006/relationships';ct='http://schemas.openxmlformats.org/package/2006/content-types'
    parts={'[Content_Types].xml':f'<Types xmlns="{ct}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>', '_rels/.rels':f'<Relationships xmlns="{rel}"><Relationship Id="rId1" Type="{off}/officeDocument" Target="xl/workbook.xml"/></Relationships>', 'xl/workbook.xml':f'<workbook xmlns="{NS}" xmlns:r="{off}"><sheets><sheet name="Report" sheetId="1" r:id="rId1"/></sheets></workbook>', 'xl/_rels/workbook.xml.rels':f'<Relationships xmlns="{rel}"><Relationship Id="rId1" Type="{off}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>', 'xl/worksheets/sheet1.xml':tostring(root,encoding='utf-8',xml_declaration=True)}
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
        for k,v in parts.items():z.writestr(k,v)
    return out.getvalue()

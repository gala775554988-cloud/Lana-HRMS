"""Employee-only service hub; contact details are self-reported, not login identities."""
import re
import core

SCHEMA = '''
CREATE TABLE IF NOT EXISTS employee_contacts(
 org INTEGER NOT NULL, employee INTEGER NOT NULL,
 email TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(org,employee), FOREIGN KEY(org,employee) REFERENCES employees(org,id));
'''


def identity(c,u):
    if u['employee'] is None:raise core.Error('الحساب غير مرتبط بسجل موظف')
    row=c.execute('SELECT e.id,e.number,e.name,e.department,o.name AS organization FROM employees e JOIN organizations o ON o.id=e.org WHERE e.org=? AND e.id=? AND e.active=1',(u['org'],u['employee'])).fetchone()
    if not row:raise core.Error('الحساب الوظيفي غير نشط')
    return dict(row)


def save_contact(c,u,d):
    e=identity(c,u)
    if set(d)-{'email','phone'}:raise core.Error('لا يمكن تغيير هوية الموظف')
    email=d.get('email','');phone=d.get('phone','')
    if not isinstance(email,str) or not isinstance(phone,str):raise core.Error('بيانات التواصل: أدخل البريد والهاتف كنص صحيح',field='email')
    email=email.strip();phone=phone.strip().replace(' ','').replace('-','')
    if len(email)>254 or (email and not re.fullmatch(r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+',email)):raise core.Error('البريد الإلكتروني: أدخل بريدًا صحيحًا حتى 254 حرفًا',field='email')
    if phone and not re.fullmatch(r'\+?[0-9]{7,15}',phone):raise core.Error('رقم الهاتف: من 7 إلى 15 رقمًا مع + اختيارية في البداية',field='phone')
    c.execute('INSERT INTO employee_contacts(org,employee,email,phone) VALUES (?,?,?,?) ON CONFLICT(org,employee) DO UPDATE SET email=excluded.email,phone=excluded.phone,updated_at=CURRENT_TIMESTAMP',(u['org'],e['id'],email,phone))
    core.audit(c,u,'portal.contact.updated',{'employee':e['id']});return e['id']


def snapshot(c,u):
    if u['employee'] is None:return {'employee_portal':None}
    try:e=identity(c,u)
    except core.Error:return {'employee_portal':None}
    args=(u['org'],e['id'])
    balance=c.execute('SELECT days FROM balances WHERE org=? AND employee=?',args).fetchone()
    contact=c.execute('SELECT email,phone,updated_at FROM employee_contacts WHERE org=? AND employee=?',args).fetchone()
    # Own submissions only, not the broader set of cases visible to a manager/delegate.
    rows=c.execute('''SELECT kind,id,status,detail,decision_note FROM (
      SELECT 'leave' AS kind,id,status,start || ' — ' || end AS detail,decision_note FROM requests WHERE org=? AND employee=?
      UNION ALL SELECT 'loan',id,status,first_period,decision_note FROM loans WHERE org=? AND employee=?
      UNION ALL SELECT 'letter',id,status,title,'' FROM letters WHERE org=? AND employee=?
      UNION ALL SELECT 'document',id,status,kind,'' FROM documents WHERE org=? AND employee=?
      UNION ALL SELECT 'exit',id,status,last_day,'' FROM exits WHERE org=? AND employee=?
      UNION ALL SELECT 'salary_certificate',id,status,purpose,decision_note FROM salary_certificates WHERE org=? AND employee=?
      ) ORDER BY kind,id DESC''',args*6)
    requests=[dict(r) for r in rows]
    requests += [dict(r) for r in c.execute("SELECT 'flex' AS kind,id,status,json_extract(definition,'$.name') AS detail FROM flex_requests WHERE org=? AND employee=? ORDER BY id DESC",args)]
    requests += [dict(r) for r in c.execute("SELECT 'expense' AS kind,id,status,reference AS detail FROM expense_claims WHERE org=? AND employee=? ORDER BY id DESC",args)]
    requests += [dict(r) for r in c.execute("SELECT 'attendance_request' AS kind,id,status,day || ' — ' || CASE kind WHEN 'correction' THEN 'تصحيح البصمة' WHEN 'permission' THEN 'استئذان' WHEN 'remote' THEN 'عمل عن بعد' WHEN 'field' THEN 'مهمة خارجية' END AS detail FROM attendance_requests WHERE org=? AND employee=? ORDER BY id DESC",args)]
    notices=c.execute('SELECT COUNT(*) FROM approval_notices WHERE org=? AND recipient=? AND read_at IS NULL',(u['org'],u['id'])).fetchone()[0]
    notices+=c.execute('SELECT COUNT(*) FROM automation_notices WHERE org=? AND recipient=? AND read_at IS NULL',(u['org'],u['id'])).fetchone()[0]
    task_count=c.execute("SELECT COUNT(*) FROM work_tasks WHERE org=? AND assignee=? AND status IN ('open','progress','submitted')",args).fetchone()[0]
    return {'employee_portal':{'profile':e,'contact':dict(contact) if contact else {'email':'','phone':'','updated_at':None},'balance':balance[0] if balance else None,'requests':requests,'pending':sum(r['status']=='pending' for r in requests),'unread':notices,'tasks':task_count}}

"""Workforce records, contract registry and verified attendance foundation."""
import datetime as dt
import core

SCHEMA = '''
CREATE TABLE IF NOT EXISTS employee_history(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,action TEXT NOT NULL,reason TEXT NOT NULL,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS contracts(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('fixed','unlimited')),start TEXT NOT NULL,end TEXT,reference TEXT NOT NULL,UNIQUE(org,reference),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS attendance(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,day TEXT NOT NULL,arrival TEXT NOT NULL,departure TEXT,source TEXT NOT NULL DEFAULT 'manual',UNIQUE(org,employee,day),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
'''

def employee(c,u,eid,active=False):
    row=c.execute('SELECT * FROM employees WHERE org=? AND id=?'+(' AND active=1' if active else ''),(u['org'],eid)).fetchone()
    if not row: raise core.Error('الموظف: اختر موظفًا نشطًا موجودًا',field='employee')
    return row

def archive(c,u,d):
    core.require(u,'admin','hr'); e=employee(c,u,d['id']); active=d['active']; reason=str(d['reason']).strip()
    if type(active) is not bool or e['active']==active: raise core.Error('حالة الموظف: الموظف بالفعل في الحالة المطلوبة',field='active')
    if not reason or len(reason)>500: raise core.Error('سبب الأرشفة/الاستعادة: حقل مطلوب بحد أقصى 500 حرف',field='reason')
    if not active and c.execute("SELECT 1 FROM users WHERE org=? AND employee=? AND role='admin'",(u['org'],e['id'])).fetchone() and not c.execute("SELECT 1 FROM users a WHERE a.org=? AND a.role='admin' AND (a.employee IS NULL OR (a.employee!=? AND EXISTS(SELECT 1 FROM employees x WHERE x.org=a.org AND x.id=a.employee AND x.active=1)))",(u['org'],e['id'])).fetchone():raise core.Error('لا يمكن أرشفة آخر مدير نشط؛ أضف مديرًا مستقلًا أولًا')
    action='restored' if active else 'archived'
    c.execute('UPDATE employees SET active=? WHERE org=? AND id=?',(int(active),u['org'],e['id']))
    acct=c.execute('SELECT id FROM users WHERE org=? AND employee=?',(u['org'],e['id'])).fetchone()
    if not active:
        c.execute('DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE org=? AND employee=?)',(u['org'],e['id']))
        if acct:c.execute('INSERT INTO account_controls(user_id,org,disabled,changed_by,reason) VALUES (?,?,1,?,?) ON CONFLICT(user_id) DO UPDATE SET disabled=1,changed_by=excluded.changed_by,reason=excluded.reason,changed_at=CURRENT_TIMESTAMP',(acct[0],u['org'],u['id'],'archived: '+reason))
    elif acct:
        c.execute("UPDATE account_controls SET disabled=0,changed_by=?,reason='restored',changed_at=CURRENT_TIMESTAMP WHERE org=? AND user_id=? AND reason LIKE 'archived:%'",(u['id'],u['org'],acct[0]))
    c.execute('INSERT INTO employee_history(org,employee,action,reason) VALUES (?,?,?,?)',(u['org'],e['id'],action,reason));core.audit(c,u,'employee.'+action,{'id':e['id']});return e['id']

def contract(c,u,d):
    core.require(u,'admin','hr');e=employee(c,u,d['employee'],True);kind=d['kind'];start=core.date_value(d.get('start'),'start','تاريخ البداية');end=core.date_value(d.get('end'),'end','تاريخ النهاية') if d.get('end') else None;ref=str(d['reference']).strip()
    if kind not in ('fixed','unlimited'): raise core.Error('نوع العقد: اختر محدد المدة أو غير محدد',field='kind')
    if kind=='fixed' and not end: raise core.Error('تاريخ نهاية العقد: مطلوب للعقد محدد المدة',field='end')
    if kind=='unlimited' and end: raise core.Error('تاريخ نهاية العقد: اتركه فارغًا للعقد غير محدد المدة',field='end')
    if end and end<start: raise core.Error('تاريخ نهاية العقد: يجب أن يكون بعد تاريخ البداية',field='end')
    if not ref or len(ref)>100: raise core.Error('رقم العقد: حقل مطلوب بحد أقصى 100 حرف',field='reference')
    if c.execute('SELECT 1 FROM contracts WHERE org=? AND employee=? AND start<=? AND (end IS NULL OR end>=?)',(u['org'],e['id'],end.isoformat() if end else '9999-12-31',start.isoformat())).fetchone(): raise core.Error('تواريخ العقد: يوجد عقد متداخل لهذا الموظف مع هذه التواريخ — غيّر تاريخي البداية والنهاية',field='start')
    i=c.execute('INSERT INTO contracts(org,employee,kind,start,end,reference) VALUES (?,?,?,?,?,?)',(u['org'],e['id'],kind,start.isoformat(),end.isoformat() if end else None,ref)).lastrowid;core.audit(c,u,'contract.created',{'id':i});return i

def attendance(c,u,d):
    core.require(u,'admin','hr');e=employee(c,u,d['employee'],True);day=core.date_value(d.get('day'),'day','التاريخ');arrival=core.time_value(d.get('arrival'),'arrival','الحضور');departure=core.time_value(d.get('departure'),'departure','الانصراف') if d.get('departure') else None
    if arrival.tzinfo or (departure and (departure.tzinfo or departure<=arrival)): raise core.Error('وقت الانصراف يجب أن يلي الحضور في اليوم نفسه')
    if day>dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).date(): raise core.Error('تاريخ الحضور: لا يمكن تسجيل حضور في المستقبل — اختر تاريخًا مضى أو اليوم',field='day')
    i=c.execute('INSERT INTO attendance(org,employee,day,arrival,departure) VALUES (?,?,?,?,?)',(u['org'],e['id'],day.isoformat(),arrival.isoformat(timespec='minutes'),departure.isoformat(timespec='minutes') if departure else None)).lastrowid;core.audit(c,u,'attendance.manual',{'id':i});return i

def snapshot(c,u):
    if u['role']=='finance':return {'contracts':[],'attendance':[],'employee_history':[]}
    own=' AND t.employee=?' if u['role']=='employee' else '';args=(u['org'],u['employee']) if own else (u['org'],)
    result={}
    for table in ('contracts','attendance','employee_history'):
        result[table]=[dict(r) for r in c.execute(f'SELECT t.*,e.name FROM {table} t JOIN employees e ON t.org=e.org AND t.employee=e.id WHERE t.org=?'+own+' ORDER BY t.id DESC',args)] if table!='employee_history' or not own else []
    return result

def _bulk_ids(d):
    ids = d.get('ids') if isinstance(d, dict) else None
    if not isinstance(ids, list) or not ids or len(ids) > 500 \
            or any(type(i) is not int for i in ids):
        raise core.Error('التحديد: حدّد من موظف واحد إلى 500 موظف',
                         field='ids')
    return list(dict.fromkeys(ids))


def bulk_archive(c, u, d):
    """Archive many selected employees; per-employee named outcome."""
    core.require(u, 'admin', 'hr')
    reason = str(d.get('reason') or '').strip()
    if not reason or len(reason) > 500:
        raise core.Error('سبب الأرشفة: حقل مطلوب بحد أقصى 500 حرف',
                         field='reason')
    done, failed = [], []
    for eid in _bulk_ids(d):
        row = c.execute('SELECT id,name,number FROM employees WHERE org=? '
                        'AND id=?', (u['org'], eid)).fetchone()
        name = row['name'] if row else f'#{eid}'
        if u['employee'] == eid:
            failed.append({'id': eid, 'name': name,
                           'reason': 'لا يمكنك أرشفة نفسك'})
            continue
        c.execute('SAVEPOINT bulk_archive_row')
        try:
            archive(c, u, {'id': eid, 'active': False, 'reason': reason})
            c.execute('RELEASE bulk_archive_row')
            done.append({'id': eid, 'name': name,
                         'number': row['number'] if row else ''})
        except Exception as exc:
            c.execute('ROLLBACK TO bulk_archive_row')
            c.execute('RELEASE bulk_archive_row')
            failed.append({'id': eid, 'name': name, 'reason': str(exc)})
    core.audit(c, u, 'employees.bulk_archive',
               {'archived': len(done), 'failed': len(failed)})
    return {'done': done, 'failed': failed}


def bulk_delete(c, u, d):
    """Hard-delete selected employees (admin only) when no history blocks
    it; anyone with linked records is refused by name — archive instead."""
    core.require(u, 'admin')
    reason = str(d.get('reason') or '').strip()
    if not reason or len(reason) > 500:
        raise core.Error('سبب الحذف: حقل مطلوب بحد أقصى 500 حرف',
                         field='reason')
    done, failed = [], []
    for eid in _bulk_ids(d):
        row = c.execute('SELECT id,name,number FROM employees WHERE org=? '
                        'AND id=?', (u['org'], eid)).fetchone()
        name = row['name'] if row else f'#{eid}'
        if not row:
            failed.append({'id': eid, 'name': name,
                           'reason': 'الموظف غير موجود'})
            continue
        if u['employee'] == eid:
            failed.append({'id': eid, 'name': name,
                           'reason': 'لا يمكنك حذف نفسك'})
            continue
        account = c.execute('SELECT id,role FROM users WHERE org=? AND '
                            'employee=?', (u['org'], eid)).fetchone()
        if account and account['role'] == 'admin' and not c.execute(
                "SELECT 1 FROM users a WHERE a.org=? AND a.role='admin' "
                "AND a.id!=? AND (a.employee IS NULL OR EXISTS(SELECT 1 "
                "FROM employees x WHERE x.org=a.org AND x.id=a.employee "
                "AND x.active=1))", (u['org'], account['id'])).fetchone():
            failed.append({'id': eid, 'name': name,
                           'reason': 'آخر مدير نظام نشط — أضف مديرًا '
                                     'مستقلًا أولًا'})
            continue
        c.execute('SAVEPOINT bulk_delete_row')
        try:
            if account:
                uid = account['id']
                for sql in (
                        'DELETE FROM sessions WHERE user_id=?',
                        'DELETE FROM activation_codes WHERE org=? '
                        'AND user_id=?',
                        'DELETE FROM account_controls WHERE org=? '
                        'AND user_id=?',
                        'DELETE FROM permission_grants WHERE org=? '
                        'AND user_id=?'):
                    try:
                        c.execute('SAVEPOINT bulk_delete_child')
                        c.execute(sql, (u['org'], uid) if 'org=?' in sql
                                  else (uid,))
                        c.execute('RELEASE bulk_delete_child')
                    except Exception:
                        c.execute('ROLLBACK TO bulk_delete_child')
                        c.execute('RELEASE bulk_delete_child')
                c.execute('DELETE FROM users WHERE org=? AND id=?',
                          (u['org'], uid))
            for table in ('employee_details', 'private_employee_fields',
                          'balances', 'org_assignments', 'portal_contacts'):
                try:
                    c.execute('SAVEPOINT bulk_delete_child')
                    c.execute(f'DELETE FROM {table} WHERE org=? AND '
                              'employee=?', (u['org'], eid))
                    c.execute('RELEASE bulk_delete_child')
                except Exception:
                    c.execute('ROLLBACK TO bulk_delete_child')
                    c.execute('RELEASE bulk_delete_child')
            c.execute('DELETE FROM employees WHERE org=? AND id=?',
                      (u['org'], eid))
            c.execute('RELEASE bulk_delete_row')
            core.audit(c, u, 'employee.deleted',
                       {'id': eid, 'number': row['number'],
                        'reason': reason})
            done.append({'id': eid, 'name': name, 'number': row['number']})
        except Exception:
            c.execute('ROLLBACK TO bulk_delete_row')
            c.execute('RELEASE bulk_delete_row')
            failed.append({'id': eid, 'name': name,
                           'reason': 'له سجلات مرتبطة (رواتب/حضور/طلبات/'
                                     'عقود) فلا يُحذف نهائيًا — استخدم '
                                     'الأرشفة'})
    core.audit(c, u, 'employees.bulk_delete',
               {'deleted': len(done), 'failed': len(failed)})
    return {'done': done, 'failed': failed}

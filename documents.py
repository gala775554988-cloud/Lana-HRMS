"""Private employee document registry, expiry cards and approved text letters."""
import datetime as dt, base64, binascii, re, zlib
import core, workforce
SCHEMA='''
CREATE TABLE IF NOT EXISTS documents(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,kind TEXT NOT NULL,reference TEXT NOT NULL,issued TEXT,expires TEXT,content BLOB NOT NULL,mime TEXT NOT NULL DEFAULT 'application/pdf',status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','superseded')),replaces INTEGER REFERENCES documents(id),created_by INTEGER NOT NULL REFERENCES users(id),decided_by INTEGER REFERENCES users(id),FOREIGN KEY(org,employee) REFERENCES employees(org,id));
CREATE TABLE IF NOT EXISTS letter_templates(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),title TEXT NOT NULL,body TEXT NOT NULL,UNIQUE(org,title),UNIQUE(org,id));
CREATE TABLE IF NOT EXISTS letters(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,employee INTEGER NOT NULL,template INTEGER NOT NULL,title TEXT NOT NULL,body TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),created_by INTEGER NOT NULL REFERENCES users(id),decided_by INTEGER REFERENCES users(id),FOREIGN KEY(org,employee) REFERENCES employees(org,id),FOREIGN KEY(org,template) REFERENCES letter_templates(org,id));
CREATE TABLE IF NOT EXISTS expiry_settings(org INTEGER PRIMARY KEY REFERENCES organizations(id),days INTEGER NOT NULL CHECK(days BETWEEN 1 AND 365));
'''
KINDS={'identity','residency','passport','certificate','license','other'}
MAX_FILE=1024*1024
# Employee documents accept a static PDF or a raster image. The type is
# sniffed from the bytes, never trusted from the client filename/mime.
FILE_TYPES={'application/pdf':'pdf','image/jpeg':'jpg','image/png':'png','image/webp':'webp'}
FILE_LABEL='الملف: اختر ملف PDF أو صورة JPG أو PNG أو WebP بحد أقصى 1 ميغابايت'

# Active-content markers refused at upload (documents and flexible-form
# attachments share decode_pdf). The scan normalizes PDF name hex escapes
# (#xx) and also scans FlateDecode streams it can inflate (bounded), so
# obfuscated or compressed active content is caught too. It is still
# defence in depth behind the attachment/nosniff download, not a full
# PDF parser/sanitizer.
ACTIVE_PDF_MARKERS=(b'/JavaScript',b'/JS',b'/OpenAction',b'/AA',b'/Launch',
                    b'/EmbeddedFile',b'/XFA',b'/RichMedia',b'/SubmitForm',
                    b'/AcroForm',b'/URI')
def _pdf_scan_bytes(b):
    def unescape(m):
        try:return bytes([int(m.group(1),16)])
        except ValueError:return m.group(0)
    parts=[re.sub(rb'#([0-9A-Fa-f]{2})',unescape,b)]
    for m in re.finditer(rb'stream\r?\n(.*?)endstream',b,re.S):
        raw=m.group(1).rstrip(b'\r\n')
        for candidate in (raw,raw.strip()):
            try:
                inflated=zlib.decompress(candidate)
            except zlib.error:
                continue
            if len(inflated)<=4*MAX_FILE:
                parts.append(re.sub(rb'#([0-9A-Fa-f]{2})',unescape,inflated))
            break
    return b'\n'.join(parts)
def _decode_base64(content,label):
    if not isinstance(content,str) or len(content)>4*((MAX_FILE+2)//3):
        raise core.Error(label,field='file')
    try:return base64.b64decode(content,validate=True)
    except (ValueError,TypeError,binascii.Error):
        raise core.Error(label,field='file')
def _check_pdf(b,label):
    if not 0<len(b)<=MAX_FILE or not b.startswith(b'%PDF-') or not b.rstrip().endswith(b'%%EOF'):
        raise core.Error(label,field='file')
    scan=_pdf_scan_bytes(b)
    if any(marker in scan for marker in ACTIVE_PDF_MARKERS):
        raise core.Error('الملف: ملف PDF يحتوي محتوى نشطًا (JavaScript/إجراءات تلقائية) وهو مرفوض؛ أرفق نسخة ثابتة',field='file')
    return b
def decode_pdf(content):
    """PDF-only decode kept for flexible-form attachments."""
    label='الملف: أرفق ملف PDF بحد أقصى 1 ميغابايت'
    return _check_pdf(_decode_base64(content,label),label)
def sniff_mime(b):
    """Mime from magic bytes/structure, or None when unrecognized."""
    if b.startswith(b'%PDF-') and b.rstrip().endswith(b'%%EOF'):
        return 'application/pdf'
    if len(b)>=4 and b[:3]==b'\xff\xd8\xff' and b.rstrip().endswith(b'\xff\xd9'):
        return 'image/jpeg'
    if (len(b)>=24 and b[:8]==b'\x89PNG\r\n\x1a\n' and b[12:16]==b'IHDR'
            and b.rstrip().endswith(b'IEND\xaeB`\x82')):
        return 'image/png'
    if (len(b)>=16 and b[:4]==b'RIFF' and b[8:12]==b'WEBP'
            and b[12:15]==b'VP8'
            and int.from_bytes(b[4:8],'little')+8<=len(b)):
        return 'image/webp'
    return None
def decode_file(content):
    """(bytes, mime) for an employee document: PDF/JPG/PNG/WebP, <=1MB."""
    b=_decode_base64(content,FILE_LABEL)
    if not 0<len(b)<=MAX_FILE:
        raise core.Error(FILE_LABEL,field='file')
    mime=sniff_mime(b)
    if mime is None:
        raise core.Error(FILE_LABEL,field='file')
    if mime=='application/pdf':
        _check_pdf(b,FILE_LABEL)
    return b,mime

def text(v,limit,field='title',label='النص'):
    if not isinstance(v,str) or not v.strip() or len(v)>limit:raise core.Error(f'{label}: حقل مطلوب بحد أقصى {limit} حرفًا',field=field)
    return v.strip()
def today():return dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).date()

def _persona(c,u):
    import role_scope
    return role_scope.persona(c,u)
def can_manage(c,u,employee):
    """Server authority over one employee's documents.

    admin/hr/hr_manager: every employee. employee: own documents only.
    supervisor: self + direct reports; manager: self + full subtree
    (role_scope.scope_employee_ids). A documents.manage grant widens
    exactly by its own/team/all scope. finance/payroll: never. A
    documents page hidden by the visibility matrix closes the section
    too, matching permissions.guard_page on the mutation routes.
    """
    if type(employee) is not int:
        return False
    persona=_persona(c,u)
    if persona in ('finance','payroll'):
        return False
    import permissions
    if not permissions.is_visible(c,u,'page:documents'):
        return False
    if persona in ('admin','hr','hr_manager'):
        return True
    import role_scope
    scope=role_scope.scope_employee_ids(c,u,_persona=persona,
                                        permission='documents.manage')
    return scope is None or employee in scope
def _require_manage(c,u,employee):
    if not can_manage(c,u,employee):
        raise core.Error('مستندات الموظف: هذا الموظف خارج نطاق صلاحيتك',
                         field='employee')
def list_for_employee(c,u,employee):
    """Only this employee's documents, metadata only (no content)."""
    _require_manage(c,u,employee)
    return [dict(r) for r in c.execute(
        'SELECT id,employee,kind,reference,issued,expires,status,mime,'
        'created_by,replaces FROM documents WHERE org=? AND employee=? '
        'ORDER BY id DESC',(u['org'],employee))]
def target(c,u,d):
    core.require(u,'admin','hr','employee');return workforce.employee(c,u,u['employee'] if u['role']=='employee' else d['employee'],True)
def _document_target(c,u,d):
    employee=d.get('employee')
    if employee is None:
        employee=u['employee']
    if not can_manage(c,u,employee):
        # Legacy self-service contract: a plain employee (no
        # documents.manage grant) always files under themself, whatever
        # employee id the payload carries. Supervisors, managers and
        # grant holders name their target and are refused by name when
        # it sits outside their scope.
        import permissions
        if (_persona(c,u)=='employee' and u['employee'] is not None
                and 'documents.manage' not in permissions.grants_for(c,u)):
            employee=u['employee']
        else:
            _require_manage(c,u,employee)
    # Archived employees keep a manageable document file (list/preview/
    # download/delete, and HR may still add a closing document).
    return workforce.employee(c,u,employee,False)
def upload(c,u,d):
    e=_document_target(c,u,d)
    k=d.get('kind')
    if k not in KINDS:
        raise core.Error('نوع المستند: اختر الهوية أو الإقامة أو جواز السفر أو شهادة أو رخصة أو أخرى',field='kind')
    ref=text(d.get('reference'),100,field='reference',label='اسم/مرجع المستند')
    issued=core.date_value(d['issued'],'issued','تاريخ الإصدار') if d.get('issued') else None
    # Expiry is genuinely optional for every kind, identity included:
    # an empty value stores NULL and raises no expiry alert.
    expires=core.date_value(d['expires'],'expires','تاريخ الانتهاء') if d.get('expires') else None
    if issued and expires and issued>expires:
        raise core.Error('تاريخ الانتهاء: يجب أن يكون بعد تاريخ الإصدار',field='expires')
    b,mime=decode_file(d.get('content'))
    prev=d.get('replaces')
    if prev is not None and not c.execute("SELECT 1 FROM documents WHERE org=? AND employee=? AND id=? AND kind=? AND status='approved'",(u['org'],e['id'],prev,k)).fetchone():raise core.Error('الوثيقة السابقة غير متاحة')
    if prev and c.execute("SELECT 1 FROM documents WHERE replaces=? AND status='pending'",(prev,)).fetchone():raise core.Error('يوجد تجديد معلق')
    i=c.execute('INSERT INTO documents(org,employee,kind,reference,issued,expires,content,mime,status,replaces,created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?)',(u['org'],e['id'],k,ref,str(issued) if issued else None,str(expires) if expires else None,b,mime,'pending',prev,u['id'])).lastrowid
    import data_crypto
    c.execute('UPDATE documents SET content=? WHERE org=? AND id=?',(data_crypto.seal(b,f'documents/{u["org"]}/{i}',required=True),u['org'],i))
    core.audit(c,u,'document.submitted',{'id':i});return i

def decide(c,u,d):
    core.require(u,'admin','hr');r=c.execute("SELECT * FROM documents WHERE org=? AND id=? AND status='pending'",(u['org'],d['id'])).fetchone();s=d['status']
    if not r or s not in ('approved','rejected') or r['created_by']==u['id'] or r['employee']==u['employee']:raise core.Error('القرار غير متاح أو يتطلب مراجعًا مستقلًا')
    if s=='approved' and r['replaces'] and c.execute("UPDATE documents SET status='superseded' WHERE org=? AND employee=? AND id=? AND status='approved'",(u['org'],r['employee'],r['replaces'])).rowcount!=1:raise core.Error('الوثيقة السابقة تغيرت')
    c.execute('UPDATE documents SET status=?,decided_by=? WHERE id=? AND org=?',(s,u['id'],r['id'],u['org']));core.audit(c,u,'document.'+s,{'id':r['id']});return r['id']

def delete(c,u,d):
    """Delete one employee document the caller may manage."""
    i=d.get('id') if isinstance(d,dict) else None
    if type(i) is not int:
        raise core.Error('المستند: اختر مستندًا من قائمة مستندات الموظف',field='id')
    r=c.execute('SELECT employee,reference FROM documents WHERE org=? AND id=?',
                (u['org'],i)).fetchone()
    if not r or not can_manage(c,u,r['employee']):
        raise core.Error('المستند غير متاح ضمن صلاحياتك')
    # A pending renewal pointing at this document becomes standalone
    # instead of blocking the delete on the replaces foreign key.
    c.execute('UPDATE documents SET replaces=NULL WHERE org=? AND replaces=?',
              (u['org'],i))
    c.execute('DELETE FROM documents WHERE org=? AND id=?',(u['org'],i))
    core.audit(c,u,'document.deleted',{'id':i,'employee':r['employee']})
    return i

def _read(c,u,i,event):
    if type(i) is not int:
        raise core.Error('الملف غير متاح')
    r=c.execute('SELECT employee,content,mime FROM documents WHERE org=? AND id=?',
                (u['org'],i)).fetchone()
    if not r or not can_manage(c,u,r['employee']):
        raise core.Error('الملف غير متاح')
    import data_crypto
    core.audit(c,u,event,{'id':i})
    b=data_crypto.open_envelope(r['content'],f'documents/{u["org"]}/{i}')
    # Stored mime is authoritative for new rows; sniffing covers rows
    # written before the column existed (PDF-only era, default value).
    mime=r['mime'] if r['mime'] in FILE_TYPES else sniff_mime(b)
    return b,mime or 'application/octet-stream'
def download_file(c,u,i):
    """(bytes, mime) for an attachment download."""
    return _read(c,u,i,'document.accessed')
def preview(c,u,i):
    """(bytes, mime) for in-system preview; same bytes as download."""
    return _read(c,u,i,'document.previewed')
def download(c,u,i):
    return download_file(c,u,i)[0]

def template(c,u,d):
    core.require(u,'admin','hr');title=text(d['title'],120);body=text(d['body'],4000)
    if set(re.findall(r'\{\{(.*?)\}\}',body))-{'name','number','department','organization','date'}:raise core.Error('متغير غير مدعوم')
    i=c.execute('INSERT INTO letter_templates(org,title,body) VALUES (?,?,?)',(u['org'],title,body)).lastrowid;core.audit(c,u,'letter.template',{'id':i});return i

def request(c,u,d):
    e=target(c,u,d);t=c.execute('SELECT * FROM letter_templates WHERE org=? AND id=?',(u['org'],d['template'])).fetchone()
    if not t:raise core.Error('القالب غير موجود')
    org=c.execute('SELECT name FROM organizations WHERE id=?',(u['org'],)).fetchone()[0];v={k:e[k] for k in ('name','number','department')};v.update(organization=org,date=str(today()));body=re.sub(r'\{\{(.*?)\}\}',lambda m:v[m[1]],t['body'])
    # Snapshot the authorized brand into NEW requests only. Historical approved
    # letters never change when company branding is edited later.
    import ui_workspace
    branding=ui_workspace.brand(c,u)
    if branding['letterhead']:body=branding['display_name']+'\n'+branding['letterhead']+'\n\n'+body
    i=c.execute('INSERT INTO letters(org,employee,template,title,body,created_by) VALUES (?,?,?,?,?,?)',(u['org'],e['id'],t['id'],t['title'],body,u['id'])).lastrowid;core.audit(c,u,'letter.requested',{'id':i});return i

def letter_decide(c,u,d):
    core.require(u,'admin','hr');r=c.execute("SELECT * FROM letters WHERE org=? AND id=? AND status='pending'",(u['org'],d['id'])).fetchone();s=d['status']
    if not r or s not in ('approved','rejected') or r['created_by']==u['id'] or r['employee']==u['employee']:raise core.Error('يتطلب القرار مراجعًا مستقلًا')
    c.execute('UPDATE letters SET status=?,decided_by=? WHERE org=? AND id=?',(s,u['id'],u['org'],r['id']));core.audit(c,u,'letter.'+s,{'id':r['id']});return r['id']

def letter_download(c,u,i):
    core.require(u,'admin','hr','employee');r=c.execute("SELECT employee,title,body FROM letters WHERE org=? AND id=? AND status='approved'",(u['org'],i)).fetchone()
    if not r or (u['role']=='employee' and r['employee']!=u['employee']):raise core.Error('الخطاب غير متاح')
    return (r['title']+'\n\n'+r['body']+'\n\nرقم الخطاب: '+str(i)).encode('utf-8')

def configure(c,u,d):
    core.require(u,'admin');days=d['days']
    if type(days) is not int or not 1<=days<=365:raise core.Error('عدد أيام التنبيه: بين 1 و365 يومًا',field='days')
    c.execute('INSERT INTO expiry_settings VALUES (?,?) ON CONFLICT(org) DO UPDATE SET days=excluded.days',(u['org'],days));core.audit(c,u,'expiry.configured',{'days':days});return days

def snapshot(c,u):
    out={'documents':[],'letter_templates':[],'letters':[],'expiry_alerts':[],'expiry_days':30,'document_user':u['id'],'document_employee':u['employee']}
    persona=_persona(c,u)
    if persona in ('finance','payroll') or u['role']=='finance':return out
    # Documents follow can_manage scope: admin/hr all, supervisor direct
    # reports, manager subtree, employee own, documents.manage grant by
    # its scope. Producers may run widened (hr proxy); role_scope
    # .filter_state then cuts rows to the same scope again.
    if persona in ('admin','hr','hr_manager'):
        doc_where,doc_args='',(u['org'],)
    else:
        import role_scope
        scope=role_scope.scope_employee_ids(c,u,_persona=persona,
                                            permission='documents.manage')
        if scope is None:
            doc_where,doc_args='',(u['org'],)
        elif scope:
            doc_where=' AND t.employee IN (%s)'%(','.join('?'*len(scope)))
            doc_args=(u['org'],*sorted(scope))
        else:
            doc_where,doc_args=' AND 1=0',(u['org'],)
    out['documents']=[dict(r) for r in c.execute('SELECT t.id,t.employee,t.kind,t.reference,t.issued,t.expires,t.status,t.mime,t.created_by,t.replaces,e.name FROM documents t JOIN employees e ON e.org=t.org AND e.id=t.employee WHERE t.org=?'+doc_where+' ORDER BY t.id DESC',doc_args)]
    own=' AND t.employee=?' if u['role']=='employee' else '';args=(u['org'],u['employee']) if own else (u['org'],)
    out['letters']=[dict(r) for r in c.execute('SELECT t.id,t.employee,t.title,t.status,t.created_by,e.name FROM letters t JOIN employees e ON e.org=t.org AND e.id=t.employee WHERE t.org=?'+own+' ORDER BY t.id DESC',args)]
    out['letter_templates']=[dict(r) for r in c.execute('SELECT id,title'+(',body' if not own else '')+' FROM letter_templates WHERE org=? ORDER BY id',(u['org'],))]
    r=c.execute('SELECT days FROM expiry_settings WHERE org=?',(u['org'],)).fetchone();out['expiry_days']=r[0] if r else 30
    contracts=[dict(r) for r in c.execute('SELECT t.id,t.employee,t.reference,t.end AS expires,e.name FROM contracts t JOIN employees e ON e.org=t.org AND e.id=t.employee WHERE t.org=? AND e.active=1 AND t.end IS NOT NULL'+own,args)]
    for d in [dict(x,kind='contract') for x in contracts]+[x for x in out['documents'] if x['status']=='approved' and x['expires']]:
        if not c.execute('SELECT 1 FROM employees WHERE org=? AND id=? AND active=1',(u['org'],d['employee'])).fetchone():continue
        days=(core.date_value(d.get('expires'),'expires','تاريخ الانتهاء')-today()).days
        if days<=out['expiry_days']:out['expiry_alerts'].append({**d,'days':days})
    out['expiry_alerts'].sort(key=lambda x:x['days']);return out

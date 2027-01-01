"""Versioned AES-256-GCM envelopes, bound to tenant/resource with associated data.
Keys are external JSON; old keys stay read-only until rotation and restore drills pass.
"""
import base64, json, os, re, secrets
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import core
PREFIX=b'MADAR-A256GCM-1:'

def keyring():
    try:
        raw=json.loads(os.environ['MADAR_DATA_KEYS']);active=os.environ['MADAR_DATA_ACTIVE_KEY']
        if not isinstance(raw,dict) or active not in raw:raise ValueError()
        keys={}
        for name,value in raw.items():
            if not re.fullmatch('[A-Za-z0-9_-]{1,32}',name):raise ValueError()
            key=base64.b64decode(value,validate=True)
            if len(key)!=32:raise ValueError()
            keys[name]=key
        return active,keys
    except (KeyError,ValueError,TypeError):raise core.Error('حلقة مفاتيح البيانات: إعداد خادم غير مكتمل — راجع مسؤول النظام')

def configured():return bool(os.environ.get('MADAR_DATA_KEYS'))
def seal(data,context,*,required=False):
    if not configured():
        if required or os.environ.get('MADAR_ENV')=='production':keyring()
        return bytes(data)
    active,keys=keyring();nonce=secrets.token_bytes(12)
    return PREFIX+active.encode()+b':'+nonce+AESGCM(keys[active]).encrypt(nonce,bytes(data),context.encode())

def open_envelope(data,context,*,required=False):
    data=bytes(data)
    if not data.startswith(PREFIX):
        if required or os.environ.get('MADAR_ENV')=='production':raise core.Error('البيانات القديمة تحتاج ترحيل التشفير قبل الإنتاج')
        return data
    try:
        name,payload=data[len(PREFIX):].split(b':',1);_,keys=keyring()
        return AESGCM(keys[name.decode()]).decrypt(payload[:12],payload[12:],context.encode())
    except core.Error:raise
    except Exception:raise core.Error('تعذر التحقق من تشفير البيانات أو مفتاحها')

def rotate(c):
    """Offline rewrap; caller owns transaction and must retain old backup keys."""
    changed=0
    for table in ('documents','flex_attachments'):
        for row in c.execute('SELECT * FROM '+table).fetchall():
            ctx=f'documents/{row["org"]}/{row["id"]}' if table=='documents' else f'flex/{row["org"]}/{row["request_id"]}/{row["field_key"]}'
            plain=open_envelope(row['content'],ctx)
            c.execute('UPDATE '+table+' SET content=? WHERE id=? AND org=?',(seal(plain,ctx,required=True),row['id'],row['org']));changed+=1
    for row in c.execute('SELECT * FROM private_employee_fields').fetchall():
        ctx=f'private/{row["org"]}/{row["employee"]}/{row["kind"]}'
        c.execute('UPDATE private_employee_fields SET cipher=? WHERE org=? AND employee=? AND kind=?',(seal(open_envelope(row['cipher'],ctx,required=True),ctx,required=True),row['org'],row['employee'],row['kind']));changed+=1
    for row in c.execute('SELECT * FROM employee_details').fetchall():
        for column,kind in (('identity_cipher','identity_number'),('passport_cipher','passport_number'),('iban_cipher','iban')):
            if row[column]:
                ctx=f'employee-details/{row["org"]}/{row["employee"]}/{kind}'
                c.execute(f'UPDATE employee_details SET {column}=? WHERE org=? AND employee=?',(seal(open_envelope(row[column],ctx,required=True),ctx,required=True),row['org'],row['employee']));changed+=1
    import banking
    for row in c.execute('SELECT * FROM bank_accounts').fetchall():
        ctx=f'bank/{row["org"]}/{row["employee"]}'
        old=row['iban_cipher'];plain=open_envelope(base64.b64decode(old[5:]),ctx,required=True) if old.startswith('a256:') else banking.cipher().decrypt(old.encode())
        encoded='a256:'+base64.b64encode(seal(plain,ctx,required=True)).decode()
        c.execute('UPDATE bank_accounts SET iban_cipher=? WHERE org=? AND id=?',(encoded,row['org'],row['id']));changed+=1
    return changed

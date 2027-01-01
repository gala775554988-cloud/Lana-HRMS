"""Authenticated integration inbox/outbox. No government or bank adapter is implied.
Inbound events are quarantined for review; no financial mutation is automatic.
"""
import hashlib,hmac,json,os,time,urllib.error,urllib.parse,urllib.request,secrets
import core,data_crypto,egress_guard
SCHEMA='''
CREATE TABLE IF NOT EXISTS integration_events(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),client TEXT NOT NULL,event_id TEXT NOT NULL,direction TEXT NOT NULL CHECK(direction IN ('in','out')),kind TEXT NOT NULL,payload BLOB NOT NULL,digest TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','delivered','failed')),attempts INTEGER NOT NULL DEFAULT 0,next_at INTEGER NOT NULL DEFAULT 0,last_error TEXT,created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(org,client,event_id,direction));
'''
def clients():
    if os.environ.get('MADAR_DEMO_MODE')=='1':return {}
    value=json.loads(os.environ.get('MADAR_INTEGRATION_CLIENTS','{}'))
    if not isinstance(value,dict):raise core.Error('إعداد التكاملات: إعداد خادم غير مكتمل — راجع مسؤول النظام')
    return value

def accept(c,client,event_id,timestamp,signature,body,*,now=None):
    now=int(time.time()) if now is None else now;p=clients().get(client)
    if p and sum(1 for q in clients().values() if q.get('secret_env')==p.get('secret_env'))>1:raise core.Error('إعداد التكامل غير آمن')
    if not p or not p.get('enabled') or len(body)>65536 or not isinstance(event_id,str) or not 1<=len(event_id)<=100:raise core.Error('حدث تكامل غير مقبول')
    try:stamp=int(timestamp);key=os.environ[p['secret_env']].encode()
    except (ValueError,KeyError,TypeError):raise core.Error('مصادقة التكامل: بيانات اعتماد التكامل مرفوضة')
    if len(key)<32 or abs(now-stamp)>300:raise core.Error('انتهت صلاحية التوقيع')
    expected=hmac.new(key,(client+'.'+str(p['org'])+'.').encode()+timestamp.encode()+b'.'+event_id.encode()+b'.'+body,hashlib.sha256).hexdigest()
    if not isinstance(signature,str) or not hmac.compare_digest(expected,signature):raise core.Error('توقيع التكامل: التوقيع لا يطابق محتوى الحدث')
    data=json.loads(body)
    if not isinstance(data,dict) or data.get('kind') not in p.get('inbound_kinds',[]):raise core.Error('نوع حدث غير مصرح به')
    core.set_context(c,org=p['org'])
    digest=hashlib.sha256(body).hexdigest();prior=c.execute("SELECT id,digest FROM integration_events WHERE org=? AND client=? AND event_id=? AND direction='in'",(p['org'],client,event_id)).fetchone()
    if prior:
        if prior['digest']!=digest:raise core.Error('معرف الحدث مستخدم بمحتوى مختلف')
        return {'id':prior['id'],'duplicate':True}
    payload=data_crypto.seal(body,f'integration/{p["org"]}/{client}/{event_id}/in',required=True)
    i=c.execute("INSERT INTO integration_events(org,client,event_id,direction,kind,payload,digest) VALUES (?,?,?,'in',?,?,?)",(p['org'],client,event_id,data['kind'],payload,digest)).lastrowid
    return {'id':i,'duplicate':False}
def enqueue(c,u,d):
    core.require(u,'admin');client=d.get('client');p=clients().get(client)
    if not p or not p.get('enabled') or p.get('org')!=u['org'] or not p.get('export_approved') or d.get('kind') not in p.get('outbound_kinds',[]):raise core.Error('التصدير غير مهيأ أو غير معتمد لهذا الغرض')
    event=secrets.token_hex(16);body=json.dumps({'kind':d['kind'],'data':d.get('data',{})},ensure_ascii=False,separators=(',',':')).encode()
    if len(body)>65536:raise core.Error('حجم الحدث يتجاوز الحد')
    blob=data_crypto.seal(body,f'integration/{u["org"]}/{client}/{event}/out',required=True)
    i=c.execute("INSERT INTO integration_events(org,client,event_id,direction,kind,payload,digest) VALUES (?,?,?,'out',?,?,?)",(u['org'],client,event,d['kind'],blob,hashlib.sha256(body).hexdigest())).lastrowid;core.audit(c,u,'integration.enqueued',{'id':i,'client':client,'kind':d['kind']});return i

def send(row,now):
    from sso import NoRedirect
    p=clients().get(row['client'],{})
    if not p.get('enabled') or not p.get('export_approved'):raise ValueError('disabled')
    url=p['url'];parsed=urllib.parse.urlsplit(url)
    if parsed.scheme!='https' or parsed.netloc not in p.get('allowed_hosts',[]) or parsed.username or parsed.fragment:raise ValueError('invalid destination')
    body=data_crypto.open_envelope(row['payload'],f'integration/{row["org"]}/{row["client"]}/{row["event_id"]}/out',required=True);stamp=str(now);key=os.environ[p['secret_env']].encode()
    if len(key)<32:raise ValueError('invalid key')
    signature=hmac.new(key,(row['client']+'.'+str(row['org'])+'.').encode()+stamp.encode()+b'.'+row['event_id'].encode()+b'.'+body,hashlib.sha256).hexdigest()
    # One stamp/signature/body/Idempotency-Key for every attempt: a retry
    # after a timeout is the same event, and the receiver deduplicates on
    # the key, so no financial effect can be applied twice.  Only transient
    # failures (timeout/connection/408/425/429/5xx) retry, with backoff;
    # the durable queue then applies its own longer backoff (finish()).
    def attempt():
        req=urllib.request.Request(url,data=body,headers={'Content-Type':'application/json','Idempotency-Key':row['event_id'],'X-Madar-Timestamp':stamp,'X-Madar-Signature':signature})
        with egress_guard.open_https(req,timeout=5,redirect_handler=NoRedirect()) as response:
            if 200<=response.status<300:return
            if egress_guard.is_transient_status(response.status):
                raise urllib.error.HTTPError(url,response.status,'transient',response.headers,None)
            raise ValueError('rejected')
    egress_guard.retry(attempt,attempts=3)

def finish(c,row,attempt,now,error,expected_attempt):
    status='delivered' if error is None else 'failed' if attempt>=8 else 'pending'
    return c.execute("UPDATE integration_events SET status=?,attempts=?,next_at=?,last_error=? WHERE id=? AND status='pending' AND attempts=?",(status,attempt,0 if error is None else now+min(86400,30*2**attempt),error,row['id'],expected_attempt)).rowcount

def deliver(c,*,now=None,batch=5,deadline_seconds=25):
    """Synchronous helper for explicit domain transactions/tests; worker uses leases.

    In-request draining is deliberately small (batch<=20, wall-clock
    deadline checked between events): there is no Vercel background
    worker, and one event can take ~3x5s of timeouts plus backoff.
    Undrained rows simply stay pending for the next attempt.
    """
    now=int(time.time()) if now is None else now;count=0
    batch=max(1,min(int(batch),20));deadline=time.monotonic()+max(1,deadline_seconds)
    rows=c.execute("SELECT * FROM integration_events WHERE direction='out' AND status='pending' AND next_at<=? ORDER BY id LIMIT ?",(now,batch)).fetchall()
    for index,row in enumerate(rows):
        if index and time.monotonic()>=deadline:break
        error=None
        try:send(row,now)
        except Exception as e:error=type(e).__name__
        if finish(c,row,row['attempts']+1,now,error,row['attempts']) and error is None:count+=1
    return count

def deliver_ready(path,*,now=None,batch=5,deadline_seconds=25):
    """Claim a short lease, commit, perform HTTP without a DB connection, finalize.
    At-least-once delivery: receiver must deduplicate the stable Idempotency-Key.
    Bounded like deliver(): small batch + deadline, safe inside one request
    when an operator triggers it; a scheduled external worker is an owner
    decision (no Vercel worker exists in this deployment).
    """
    fixed_now=now;count=0;batch=max(1,min(int(batch),20))
    deadline=time.monotonic()+max(1,deadline_seconds)
    for index in range(batch):
        if index and time.monotonic()>=deadline:break
        now=int(time.time()) if fixed_now is None else fixed_now
        with core.connect(path) as c:
            core.set_context(c,system=True);c.execute('BEGIN IMMEDIATE')
            c.execute("UPDATE integration_events SET status='failed',last_error='LeaseExpired' WHERE direction='out' AND status='pending' AND attempts>=8 AND next_at<=?",(now,))
            found=c.execute("SELECT * FROM integration_events WHERE direction='out' AND status='pending' AND attempts<8 AND next_at<=? ORDER BY id LIMIT 1",(now,)).fetchone()
            if not found:break
            row=dict(found);attempt=row['attempts']+1
            c.execute('UPDATE integration_events SET attempts=?,next_at=? WHERE id=? AND attempts=?',(attempt,now+60,row['id'],row['attempts']))
        error=None
        try:send(row,now)
        except Exception as e:error=type(e).__name__
        with core.connect(path) as c:
            core.set_context(c,org=row['org']);c.execute('BEGIN IMMEDIATE')
            if finish(c,row,attempt,int(time.time()) if fixed_now is None else fixed_now,error,attempt) and error is None:count+=1
    return count

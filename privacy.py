"""PDPL review records and data-subject request workflow, without legal certification."""
import core,custom_routes
SCHEMA='''
CREATE TABLE IF NOT EXISTS processing_activities(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),purpose TEXT NOT NULL,legal_basis TEXT NOT NULL,categories TEXT NOT NULL,retention_days INTEGER NOT NULL CHECK(retention_days BETWEEN 1 AND 36500),location TEXT NOT NULL,transfer_review TEXT NOT NULL,creator INTEGER NOT NULL REFERENCES users(id),reviewer INTEGER REFERENCES users(id),status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','reviewed')),created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS privacy_requests(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),requester INTEGER NOT NULL REFERENCES users(id),kind TEXT NOT NULL CHECK(kind IN ('access','correction','erasure','objection','incident')),note TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','resolved','rejected')),reviewer INTEGER REFERENCES users(id),resolution TEXT,created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
'''
def activity(c,u,d):
    core.require(u,'admin');fields=[d.get(k) for k in ('purpose','legal_basis','categories','location','transfer_review')];days=d.get('retention_days')
    if any(not isinstance(x,str) or not 1<=len(x.strip())<=1000 for x in fields) or type(days) is not int or not 1<=days<=36500:raise core.Error('سجل المعالجة غير مكتمل')
    i=c.execute('INSERT INTO processing_activities(org,purpose,legal_basis,categories,location,transfer_review,retention_days,creator) VALUES (?,?,?,?,?,?,?,?)',(u['org'],*fields,days,u['id'])).lastrowid;core.audit(c,u,'privacy.activity.proposed',{'id':i});return i
def review_activity(c,u,d):
    core.require(u,'admin');r=c.execute("SELECT * FROM processing_activities WHERE org=? AND id=? AND status='pending'",(u['org'],d['id'])).fetchone()
    creator=c.execute('SELECT * FROM users WHERE id=? AND org=?',(r['creator'],u['org'])).fetchone() if r else None
    if not r or custom_routes.identity(creator)==custom_routes.identity(u):raise core.Error('تتطلب المراجعة مسؤولًا مستقلًا')
    c.execute("UPDATE processing_activities SET status='reviewed',reviewer=? WHERE org=? AND id=?",(u['id'],u['org'],r['id']));core.audit(c,u,'privacy.activity.reviewed',{'id':r['id']});return r['id']
def request(c,u,d):
    kind=d.get('kind');note=d.get('note')
    if kind not in ('access','correction','erasure','objection','incident') or not isinstance(note,str) or not 1<=len(note)<=1000:raise core.Error('طلب الخصوصية: اختر نوع طلب صحيحًا وملاحظة من 1 إلى 1000 حرف',field='kind')
    i=c.execute('INSERT INTO privacy_requests(org,requester,kind,note) VALUES (?,?,?,?)',(u['org'],u['id'],kind,note)).lastrowid;core.audit(c,u,'privacy.request.created',{'id':i,'kind':kind});return i
def resolve(c,u,d):
    core.require(u,'admin','hr');r=c.execute("SELECT * FROM privacy_requests WHERE org=? AND id=? AND status='pending'",(u['org'],d['id'])).fetchone();resolution=d.get('resolution');status=d.get('status')
    if not r or r['requester']==u['id'] or status not in ('resolved','rejected') or not isinstance(resolution,str) or not 1<=len(resolution)<=1000:raise core.Error('قرار الخصوصية: اختر حل أو رفض مع نص قرار 1–1000 حرف ومراجع مستقل عن الطالب',field='status')
    c.execute('UPDATE privacy_requests SET status=?,reviewer=?,resolution=? WHERE org=? AND id=?',(status,u['id'],resolution,u['org'],r['id']));core.audit(c,u,'privacy.request.decided',{'id':r['id'],'status':status});return r['id']

"""Escalation alerts and dated, case-specific non-final reviewer substitutions."""
import datetime as dt, json
from zoneinfo import ZoneInfo
import core
SCHEMA='''
CREATE TABLE IF NOT EXISTS escalation_levels(org INTEGER NOT NULL REFERENCES organizations(id),level INTEGER NOT NULL CHECK(level BETWEEN 1 AND 5),days INTEGER NOT NULL CHECK(days BETWEEN 0 AND 365),recipient INTEGER NOT NULL REFERENCES users(id),PRIMARY KEY(org,level));
CREATE TABLE IF NOT EXISTS temporary_reviewers(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,case_id INTEGER NOT NULL,stage INTEGER NOT NULL,source INTEGER NOT NULL REFERENCES users(id),recipient INTEGER NOT NULL REFERENCES users(id),start TEXT NOT NULL,end TEXT NOT NULL,reason TEXT NOT NULL,revoked INTEGER NOT NULL DEFAULT 0,FOREIGN KEY(org,case_id) REFERENCES approval_cases(org,id));
'''
def today():return dt.datetime.now(ZoneInfo('Asia/Riyadh')).date().isoformat()
def admin(c,u):
    import access
    core.require(u,'admin')
    if access.profile(c,u):raise core.Error('لا تملك صلاحية إدارة التصعيد')
def people(c,org):
    import access,custom_routes
    return {x['id']:x for x in custom_routes.active_users(c,org) if not access.profile(c,{**x,'org':org})}
def levels(c,org):return [dict(r) for r in c.execute('SELECT level,days,recipient FROM escalation_levels WHERE org=? ORDER BY level',(org,))]
def configure(c,u,d):
    admin(c,u);ls=d.get('levels');ps=people(c,u['org'])
    if not isinstance(ls,list) or len(ls)>5:raise core.Error('اختر حتى خمسة مستويات')
    last=-1;clean=[]
    for i,l in enumerate(ls,1):
        if not isinstance(l,dict):raise core.Error('مستويات التصعيد: كل مستوى يحتاج مدة وجهة صحيحة',field='levels')
        days,uid=l.get('days'),l.get('recipient')
        if type(days) is not int or not last<days<=365 or type(uid) is not int or uid not in ps or ps[uid]['role']!='admin':raise core.Error('مستويات التصعيد: حدد مددًا متزايدة (كل مستوى أطول من سابقه وحتى 365 يومًا) ومستلمًا إداريًا نشطًا لكل مستوى',field='levels')
        clean.append((u['org'],i,days,uid));last=days
    c.execute('DELETE FROM escalation_levels WHERE org=?',(u['org'],));c.executemany('INSERT INTO escalation_levels VALUES (?,?,?,?)',clean)
    core.audit(c,u,'escalation.configured',{'levels':ls});return len(clean)
def candidate(c,r,source,dest,steps,current):
    import custom_routes
    ps=people(c,r['org']);a,b=ps.get(source),ps.get(dest)
    if not a or not b or source==dest or a['role']!=b['role'] or custom_routes.identity(a)==custom_routes.identity(b):return None
    creator=c.execute('SELECT employee FROM users WHERE org=? AND id=?',(r['org'],r['creator'])).fetchone()
    if dest==r['creator'] or b['employee']==r['employee'] or (b['employee'] is not None and creator and creator[0]==b['employee']):return None
    s=steps[current-1]
    if current>=len(steps) or s['type']!='user' or s['ids']!=[source]:return None
    proposed=[dict(x) for x in steps];proposed[current-1]={**s,'ids':[dest],'value':dest,'label':'مراجع مفوض مؤقتًا: '+b['username']}
    if not custom_routes.next_possible(c,r,proposed,current):return None
    return proposed

def effective(c,r,steps,current):
    if r['status']!='pending':return steps
    day=today();row=c.execute('SELECT * FROM temporary_reviewers WHERE org=? AND case_id=? AND stage=? AND revoked=0 AND start<=? AND end>=?',(r['org'],r['id'],current,day,day)).fetchone()
    if not row:return steps
    # Fail back to original reviewer when the substitute is no longer eligible.
    return candidate(c,r,row['source'],row['recipient'],steps,current) or steps

def schedule(c,u,d):
    import custom_routes,approvals
    admin(c,u);cid,stage,dest=(d.get(k) for k in ('id','stage','user'));reason=d.get('reason');start=d.get('start');end=d.get('end')
    try:
        if not all(isinstance(x,str) for x in (start,end)):raise ValueError()
        a,b=core.date_value(start,'start','من تاريخ'),core.date_value(end,'end','إلى تاريخ')
        if a.isoformat()!=start or b.isoformat()!=end or start<today() or not 0<=(b-a).days<=90:raise ValueError()
    except (ValueError,TypeError):raise core.Error('حدد فترة مستقبلية أو تبدأ اليوم ولا تتجاوز 91 يومًا')
    if any(type(x) is not int for x in (cid,stage,dest)) or not isinstance(reason,str) or not 1<=len(reason.strip())<=500:raise core.Error('الإنابة: اختر طلبًا ومرحلة وبديلًا صحيحين وسببًا حتى 500 حرف',field='reason')
    with approvals.atomic(c):
        r=c.execute("SELECT * FROM approval_cases WHERE org=? AND id=? AND status='pending'",(u['org'],cid)).fetchone()
        route=custom_routes.raw_case(c,r) if r else None
        if not route or route[1]!=stage or stage>=len(route[0]) or route[0][stage-1]['type']!='user':raise core.Error('الإنابة للمرحلة الحالية غير النهائية ذات المراجع المحدد فقط')
        if u['id']==r['creator'] or u['employee']==r['employee']:raise core.Error('لا يجوز تفويض طلبك الشخصي')
        steps,current=route;source=steps[current-1]['ids'][0]
        if not candidate(c,r,source,dest,steps,current):raise core.Error('المراجع البديل غير مستقل أو غير مخول')
        if c.execute('SELECT 1 FROM temporary_reviewers WHERE org=? AND case_id=? AND stage=? AND revoked=0 AND start<=? AND end>=?',(u['org'],cid,stage,end,start)).fetchone():raise core.Error('فترة الإنابة متداخلة')
        i=c.execute('INSERT INTO temporary_reviewers(org,case_id,stage,source,recipient,start,end,reason) VALUES (?,?,?,?,?,?,?,?)',(u['org'],cid,stage,source,dest,start,end,reason.strip())).lastrowid
        core.audit(c,u,'approval.temporary_scheduled',{'id':i,'case':cid,'stage':stage,'source':source,'recipient':dest,'start':start,'end':end});return i

def revoke(c,u,d):
    admin(c,u);i=d.get('id')
    if type(i) is not int or c.execute('UPDATE temporary_reviewers SET revoked=1 WHERE org=? AND id=? AND revoked=0',(u['org'],i)).rowcount!=1:raise core.Error('الإنابة غير متاحة')
    core.audit(c,u,'approval.temporary_revoked',{'id':i});return i

def blocks_transfer(c,r,stage):return bool(c.execute('SELECT 1 FROM temporary_reviewers WHERE org=? AND case_id=? AND stage=? AND revoked=0 AND end>=?',(r['org'],r['id'],stage,today())).fetchone())

def snapshot(c,u):
    if u['role']!='admin':return {}
    ps=people(c,u['org']);return {'escalation_levels':levels(c,u['org']),'escalation_admins':[{'id':p['id'],'username':p['username']} for p in ps.values() if p['role']=='admin'],'temporary_reviewers':[dict(r) for r in c.execute('SELECT id,case_id,stage,source,recipient,start,end,reason,revoked FROM temporary_reviewers WHERE org=? ORDER BY id DESC',(u['org'],))]}

"""Operator-only scheduled encrypted backup and off-site copy verification.
Tenant admins can see metadata; they cannot download the multi-tenant snapshot.
"""
import argparse, datetime as dt, hashlib, json, os, tempfile
from pathlib import Path
import core, backup, data_crypto
SCHEMA='''
CREATE TABLE IF NOT EXISTS backup_runs(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES organizations(id),tier TEXT NOT NULL,period TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('running','succeeded','failed')),started TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,finished TEXT,bytes INTEGER NOT NULL DEFAULT 0,digest TEXT,error_code TEXT,UNIQUE(org,tier,period));
'''

def periods(now):
    return [('daily',now.date().isoformat()),('weekly',f'{now.isocalendar().year}-W{now.isocalendar().week:02}'),('monthly',now.strftime('%Y-%m'))]
def run(path,username,local,offsite,*,now=None):
    now=now or dt.datetime.now(dt.timezone.utc);local=Path(local).resolve();offsite=Path(offsite).resolve()
    if local==offsite:raise ValueError('Backup destinations must be different')
    for root in (local,offsite):
        if not root.is_dir():raise ValueError('Backup destination must already be provisioned')
    backup.cipher();data_crypto.keyring();result=[]
    for tier,period in periods(now):
        with core.connect(path) as c:
            core.set_context(c,system=True);c.execute('BEGIN IMMEDIATE');u=c.execute("SELECT * FROM users WHERE username=? AND role='admin'",(username,)).fetchone()
            if not u:raise core.Error('Backup operator must be an explicitly configured administrator')
            existing=c.execute('SELECT status FROM backup_runs WHERE org=? AND tier=? AND period=?',(u['org'],tier,period)).fetchone()
            if existing:continue # Never overwrite or silently repeat a partial/failed job.
            i=c.execute("INSERT INTO backup_runs(org,tier,period,status) VALUES (?,?,?,'running')",(u['org'],tier,period)).lastrowid;org=u['org']
        try:
            with tempfile.TemporaryDirectory(prefix='madar-job-') as tmp:
                encrypted=Path(tmp)/'snapshot.enc'
                if str(path).startswith(('postgresql://','postgres://')):
                    import migrate_database
                    migrate_database.export_encrypted(path,encrypted)
                else:backup.encrypted_backup(path,encrypted)
                context=f'backup/{org}/{tier}/{period}'
                metadata=json.dumps({'context':context,'job':i,'tier':tier,'period':period},separators=(',',':')).encode()
                blob=b'MADAR-SCHEDULED-1\n'+metadata+b'\n'+data_crypto.seal(encrypted.read_bytes(),context,required=True)
                name=f'madar-{org}-{tier}-{period}-{i}.enc';primary=backup.write_private(local/name,blob)
                secondary=backup.write_private(offsite/name,primary.read_bytes())
                digest=hashlib.sha256(blob).hexdigest()
                if hashlib.sha256(secondary.read_bytes()).hexdigest()!=digest:raise ValueError('Off-site copy checksum mismatch')
            with core.connect(path) as c:
                core.set_context(c,org=org)
                c.execute("UPDATE backup_runs SET status='succeeded',finished=?,bytes=?,digest=? WHERE id=?",(now.isoformat(),len(blob),digest,i));core.audit(c,u,'backup.completed',{'id':i,'tier':tier,'digest':digest})
            result.append({'id':i,'status':'succeeded'})
        except Exception as e:
            # Error class only, never URLs, credentials, filesystem paths or SQL.
            with core.connect(path) as c:
                core.set_context(c,system=True);c.execute("UPDATE backup_runs SET status='failed',finished=?,error_code=? WHERE id=?",(now.isoformat(),type(e).__name__,i))
            result.append({'id':i,'status':'failed'})
    return result

def restore(source,destination):
    header,metadata,payload=Path(source).read_bytes().split(b'\n',2)
    if header!=b'MADAR-SCHEDULED-1':raise ValueError('Unsupported scheduled backup')
    meta=json.loads(metadata);plain=data_crypto.open_envelope(payload,meta['context'],required=True)
    with tempfile.TemporaryDirectory(prefix='madar-drill-') as tmp:
        encrypted=backup.write_private(Path(tmp)/'inner.enc',plain)
        return backup.encrypted_restore(encrypted,destination)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('operation',choices=['run','restore']);p.add_argument('--source');p.add_argument('--destination');a=p.parse_args()
    if a.operation=='restore':print(restore(a.source,a.destination))
    else:
        result=run(os.environ.get('DATABASE_URL') or os.environ['MADAR_DB'],os.environ['MADAR_BACKUP_OPERATOR'],os.environ['MADAR_BACKUP_LOCAL_DIR'],os.environ['MADAR_BACKUP_OFFSITE_DIR']);print(json.dumps(result));raise SystemExit(any(x['status']=='failed' for x in result))

def stale_running(c,*,now=None,hours=6,batch=50):
    """Mark long-stuck 'running' backup rows failed; return how many.

    A crashed operator job otherwise looks 'running' forever and, by the
    never-repeat-a-period rule in run(), silently blocks that tier.  This
    only records the truth (error_code='StaleRunning'); it does not rerun
    or overwrite anything -- rerunning a backup period stays an explicit
    operator decision, and scheduling backups at all needs an external
    worker/cron (owner decision; no Vercel worker, backups are far too
    heavy for an in-request slice).  Bounded per call; run it under a
    system/operator context.
    """
    now=now or dt.datetime.now(dt.timezone.utc)
    cutoff=(now-dt.timedelta(hours=max(1,hours))).strftime('%Y-%m-%d %H:%M:%S')
    batch=max(1,min(int(batch),500))
    rows=c.execute("SELECT id FROM backup_runs WHERE status='running' AND started<? ORDER BY id LIMIT ?",(cutoff,batch)).fetchall()
    for (row_id,) in rows:
        c.execute("UPDATE backup_runs SET status='failed',finished=?,error_code='StaleRunning' WHERE id=? AND status='running'",(now.strftime('%Y-%m-%d %H:%M:%S'),row_id))
    return len(rows)

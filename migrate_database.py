"""Offline, transactional SQLite -> PostgreSQL import; encrypted rollback export.
Run with application/workers stopped and a NEW, empty destination database.
Credentials are supplied as environment variables, never command arguments.
"""
import argparse, hashlib, json, os, sqlite3, tempfile
from pathlib import Path
import psycopg
from psycopg import sql
import core, backup, postgres
VOLATILE={'sessions','security_sessions','login_limits','sso_flows'}

def canonical(rows):
    def encode(v):return {'bytes':bytes(v).hex()} if isinstance(v,(bytes,memoryview)) else v
    lines=sorted(json.dumps([encode(v) for v in row],ensure_ascii=False,separators=(',',':')) for row in rows)
    return hashlib.sha256('\n'.join(lines).encode()).hexdigest()

def import_sqlite(source,url,*,dry_run=False):
    # snapshot validates source and never changes it; active sessions are stripped.
    with tempfile.TemporaryDirectory(prefix='madar-migrate-') as tmp:
        snapshot=backup.copy_database(source,Path(tmp)/'snapshot.db')
        postgres.initialize(url)
        with sqlite3.connect(snapshot) as src, psycopg.connect(str(url)) as dest:
            dest.execute("SELECT set_config('madar.system','1',false)")
            tables=[r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            dest.execute('SELECT pg_advisory_xact_lock(%s)',(postgres.WRITE_LOCK,))
            # postgres.initialize seeds inactive zero-price SaaS template
            # plans; they are release metadata, not destination data, and
            # the source rows replace them below.
            dest.execute("DELETE FROM saas_plans WHERE price_halalas=0 AND active=0")
            for table in tables:
                dest.execute(sql.SQL('LOCK TABLE {} IN ACCESS EXCLUSIVE MODE').format(sql.Identifier(table)))
                if table!='schema_migrations' and dest.execute(sql.SQL('SELECT 1 FROM {} LIMIT 1').format(sql.Identifier(table))).fetchone():raise ValueError('Destination must be empty; import is never an upsert')
            installed_versions=[r[0] for r in dest.execute('SELECT version FROM schema_migrations')]
            dest.execute('SET CONSTRAINTS ALL DEFERRED');dest.execute('DELETE FROM schema_migrations')
            evidence=[]
            for table in tables:
                columns=[r[1] for r in src.execute('PRAGMA table_info("'+table+'")')]
                rows=src.execute('SELECT * FROM "'+table+'"').fetchall()
                with dest.cursor().copy(sql.SQL('COPY {} ({}) FROM STDIN').format(sql.Identifier(table),sql.SQL(',').join(map(sql.Identifier,columns)))) as copy:
                    for row in rows:copy.write_row(row)
                actual=dest.execute(sql.SQL('SELECT {} FROM {}').format(sql.SQL(',').join(map(sql.Identifier,columns)),sql.Identifier(table))).fetchall()
                digest=canonical(rows)
                if len(actual)!=len(rows) or canonical(actual)!=digest:raise ValueError('Migration content mismatch: '+table)
                evidence.append({'table':table,'rows':len(rows),'sha256':digest})
                if table in postgres._identities.get(str(url),set()):
                    seq=dest.execute('SELECT pg_get_serial_sequence(%s,\'id\')',('"'+table+'"',)).fetchone()[0]
                    maximum=dest.execute(sql.SQL('SELECT max(id) FROM {}').format(sql.Identifier(table))).fetchone()[0]
                    dest.execute('SELECT setval(%s,%s,%s)',(seq,max(1,maximum or 1),maximum is not None))
            # Source rows/digests were verified above. Add only new release metadata,
            # preserving timestamps for historical versions copied from the source.
            for version in installed_versions:dest.execute('INSERT INTO schema_migrations(version) VALUES(%s) ON CONFLICT DO NOTHING',(version,))
            dest.execute('SET CONSTRAINTS ALL IMMEDIATE')
            if dry_run:dest.rollback()
            else:dest.commit()
    return {'backend':'postgresql','dry_run':dry_run,'tables':evidence,'sessions_imported':False,'verified':True}

def export_encrypted(url,destination):
    """Recovery copy, never an automatic production downgrade or overwrite."""
    backup.cipher() # Validate encryption configuration before exporting anything.
    with tempfile.TemporaryDirectory(prefix='madar-pg-export-') as tmp:
        target=Path(tmp)/'rollback.db';core.initialize(target)
        with psycopg.connect(str(url)) as src, sqlite3.connect(target) as dest:
            # SET TRANSACTION must precede any query; the RLS system
            # context is then transaction-local inside the snapshot.
            src.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            src.execute("SELECT set_config('madar.system','1',true)")
            tables=[r[0] for r in dest.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            dest.execute('PRAGMA foreign_keys=OFF')
            for table in tables:
                dest.execute('DELETE FROM "'+table+'"')
                if table in VOLATILE:continue
                cols=[r[1] for r in dest.execute('PRAGMA table_info("'+table+'")')]
                rows=src.execute(sql.SQL('SELECT {} FROM {}').format(sql.SQL(',').join(map(sql.Identifier,cols)),sql.Identifier(table))).fetchall()
                dest.executemany('INSERT INTO "'+table+'" VALUES ('+','.join('?' for _ in cols)+')',rows)
            dest.commit();backup.validate_database(dest)
        return backup.encrypted_backup(target,destination)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('operation',choices=['import','export']);p.add_argument('path');p.add_argument('--dry-run',action='store_true');p.add_argument('--evidence');a=p.parse_args()
    url=os.environ['DATABASE_URL']
    result=import_sqlite(a.path,url,dry_run=a.dry_run) if a.operation=='import' else {'encrypted_export':str(export_encrypted(url,a.path))}
    if a.evidence:
        backup.write_private(a.evidence,json.dumps(result,ensure_ascii=False,indent=2).encode())
    print(json.dumps({'verified':result.get('verified',True),'dry_run':result.get('dry_run',False),'tables':len(result.get('tables',[]))}))

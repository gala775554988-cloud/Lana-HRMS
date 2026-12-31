"""Operator-only SQLite snapshots. Never overwrite an existing database."""
import argparse, os, sqlite3, tempfile
from pathlib import Path
from contextlib import closing

def validate_database(c):
    """Check the stable pre-49 foundation without migrating or executing stored SQL."""
    import core, migrations
    if c.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view') OR upper(sql) LIKE '%CREATE VIRTUAL TABLE%'").fetchone():
        raise ValueError('Unsupported executable database schema')
    with closing(sqlite3.connect(':memory:')) as reference:
        reference.executescript(core.SCHEMA)
        for (table,) in reference.execute("SELECT name FROM sqlite_master WHERE type='table'"):
            if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
                raise ValueError('Missing MADAR foundation table: '+table)
            actual={row[1]:row[2:6] for row in c.execute('PRAGMA table_info("'+table+'")')}
            for row in reference.execute('PRAGMA table_info("'+table+'")'):
                if actual.get(row[1])!=row[2:6]:raise ValueError('Incompatible MADAR column: '+table+'.'+row[1])
            required={row[2:] for row in reference.execute('PRAGMA foreign_key_list("'+table+'")')}
            found={row[2:] for row in c.execute('PRAGMA foreign_key_list("'+table+'")')}
            if not required<=found:raise ValueError('Missing MADAR foreign key: '+table)
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'").fetchone():
        versions=[r[0] for r in c.execute('SELECT version FROM schema_migrations')]
        if not versions or any(type(v) is not int or not 49<=v<=migrations.CURRENT_VERSION for v in versions):
            raise ValueError('Unsupported MADAR migration version')
    if c.execute('PRAGMA integrity_check').fetchall()!=[('ok',)] or c.execute('PRAGMA foreign_key_check').fetchone():
        raise ValueError('Database validation failed')

def copy_database(source,dest):
    source=Path(source).resolve(strict=True);dest=Path(dest).absolute()
    if not source.is_file():raise ValueError('Source must be a database file')
    fd=os.open(dest,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
    try:
        with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as src:
            with closing(sqlite3.connect(dest)) as out:
                src.backup(out)
                out.execute('PRAGMA trusted_schema=OFF')
                out.execute('PRAGMA foreign_keys=ON')
                validate_database(out)
                out.execute('PRAGMA secure_delete=ON')
                for table in ('security_sessions','sessions','login_limits','sso_flows'):
                    if out.execute('SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=?',(table,)).fetchone():out.execute('DELETE FROM '+table)
                out.commit()
                # Rebuild only the snapshot: omit pre-existing free pages and deleted
                # session remnants even if the live source used secure_delete=OFF.
                out.execute('VACUUM')
                validate_database(out)
        with dest.open('rb') as snapshot:os.fsync(snapshot.fileno())
    except BaseException:
        dest.unlink(missing_ok=True);raise
    return dest

def cipher():
    from cryptography.fernet import Fernet
    key=os.environ.get('MADAR_BACKUP_KEY')
    if not key:raise ValueError('MADAR_BACKUP_KEY is required; keep it outside the repository')
    return Fernet(key.encode('ascii'))

def write_private(path,data):
    path=Path(path)
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(data);f.flush();os.fsync(f.fileno())
    except BaseException:
        path.unlink(missing_ok=True);raise
    return path

def encrypted_backup(source,dest):
    f=cipher()
    with tempfile.TemporaryDirectory(prefix='madar-backup-') as tmp:
        snapshot=copy_database(source,Path(tmp)/'snapshot.db')
        return write_private(dest,b'MADAR-BACKUP-1\n'+f.encrypt(snapshot.read_bytes()))

def encrypted_restore(source,dest):
    f=cipher();data=Path(source).read_bytes();header=b'MADAR-BACKUP-1\n'
    if not data.startswith(header):raise ValueError('Unsupported backup format')
    # Authenticate before writing any plaintext; validate schema/FKs and strip sessions.
    plaintext=f.decrypt(data[len(header):])
    with tempfile.TemporaryDirectory(prefix='madar-restore-') as tmp:
        snapshot=write_private(Path(tmp)/'snapshot.db',plaintext)
        return copy_database(snapshot,dest)

def inspect_database(path):
    """Counts-only evidence for a restore drill: tables, rows, schema version.

    Never returns row contents, so the output is safe to paste into a report.
    Validates integrity/FKs/foundation first (same gate as restore).
    """
    path=Path(path).resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as c:
        c.execute('PRAGMA trusted_schema=OFF')
        validate_database(c)
        tables=[r[0] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        rows={t:c.execute('SELECT count(*) FROM "'+t+'"').fetchone()[0] for t in tables}
        version=None
        if 'schema_migrations' in rows:
            version=c.execute('SELECT max(version) FROM schema_migrations').fetchone()[0]
        sessions=sum(rows.get(t,0) for t in
                     ('security_sessions','sessions','login_limits','sso_flows'))
    return {'tables':len(tables),'rows_total':sum(rows.values()),
            'schema_version':version,'session_rows':sessions,'rows':rows}

def verify_encrypted(source):
    """Decrypt+validate an encrypted backup in a temp dir; write nothing durable.

    Proves the key works and the snapshot is intact without producing a
    plaintext copy the operator then has to remember to delete.
    """
    with tempfile.TemporaryDirectory(prefix='madar-verify-') as tmp:
        restored=encrypted_restore(source,Path(tmp)/'restored.db')
        return inspect_database(restored)

if __name__=='__main__':
    import json
    p=argparse.ArgumentParser(description='Verified session-free backup/restore to NEW paths only.')
    p.add_argument('operation',choices=['backup','restore','encrypt','decrypt','verify','inspect'])
    p.add_argument('source');p.add_argument('destination',nargs='?');a=p.parse_args()
    if a.operation in ('verify','inspect'):
        fn=verify_encrypted if a.operation=='verify' else inspect_database
        print(json.dumps(fn(a.source),sort_keys=True))
    else:
        if not a.destination:p.error('destination is required')
        fn={'backup':copy_database,'restore':copy_database,'encrypt':encrypted_backup,'decrypt':encrypted_restore}[a.operation]
        print(fn(a.source,a.destination))

"""PostgreSQL execution for the existing, parameterized MADAR domain layer.
SQLite remains an explicit development/import backend. No credentials are logged.

Neon / serverless pooling notes (no connection string is ever printed):
- Point the application at Neon's *pooled* endpoint (the host with the
  `-pooler` suffix; PgBouncer in transaction mode), not the direct
  endpoint. Many short-lived serverless instances each holding a small
  pool would otherwise exhaust Neon's direct connection limit; the
  pooler multiplexes them onto few server connections.
- Use the direct (non-pooler) endpoint only for migrations/imports.
- Transaction pooling is safe here by design: RLS context is set with
  set_config(..., true) (transaction-local), the write lock is
  pg_advisory_xact_lock (transaction-level), and there is no LISTEN,
  session advisory lock, or temp-table state. Client-side prepared
  statements are disabled (prepare_threshold=None) because they are
  session state a transaction pooler may route to another server
  connection.
- Pool defaults are serverless-shaped: min_size=0 (no idle connection
  held per warm instance), max_size=8 (MADAR_POOL_SIZE), idle
  connections shrink after 60s, connections recycle after 30min
  (before Neon drops idle ones), one maintenance worker thread.
  MADAR_POOL_MIN / MADAR_POOL_TIMEOUT override min size / checkout
  wait seconds for a long-lived server deployment.
"""
import functools, os, re, sqlite3, threading
from decimal import Decimal
from contextlib import contextmanager
import psycopg
from psycopg_pool import ConnectionPool
import sqlglot
from sqlglot import exp

_pools={};_lock=threading.Lock();_identities={}
WRITE_LOCK=578104935420

def is_postgres(path):return str(path).startswith(('postgresql://','postgres://'))

def _env_int(name,default,low,high):
    try:value=int(os.environ.get(name,''))
    except (TypeError,ValueError):return default
    return max(low,min(high,value))

def pool_config():
    """ConnectionPool kwargs; pure/env-only so tests can assert the
    serverless shape without opening a connection."""
    max_size=_env_int('MADAR_POOL_SIZE',8,1,64)
    min_size=min(_env_int('MADAR_POOL_MIN',0,0,64),max_size)
    return {
        'min_size':min_size,
        'max_size':max_size,
        # Checkout wait: fail a request fast instead of queueing
        # behind a saturated pool until the platform timeout.
        'timeout':_env_int('MADAR_POOL_TIMEOUT',10,1,120),
        # Shrink to min_size after a minute idle (frozen/thawed
        # serverless instances must not pin Neon connections), and
        # recycle long-lived connections before the server or pooler
        # drops them silently.
        'max_idle':60.0,
        'max_lifetime':1800.0,
        # Bound reconnect storms after a Neon restart/scale-to-zero
        # wake; the psycopg_pool default is 300s.
        'reconnect_timeout':15.0,
        'num_workers':1,
        'kwargs':{'application_name':'madar-hr','connect_timeout':5,
                  # Session state; unsafe across a transaction pooler.
                  'prepare_threshold':None,
                  'keepalives':1,'keepalives_idle':30,
                  'keepalives_interval':10,'keepalives_count':3},
        'open':True,
    }

def pool(url):
    with _lock:
        if url not in _pools:
            _pools[url]=ConnectionPool(str(url),**pool_config())
        return _pools[url]
def close_pools():
    with _lock:
        for p in _pools.values():p.close()
        _pools.clear();_identities.clear()

class Row:
    def __init__(self,columns,values):self.columns=columns;self.values=tuple(bytes(x) if isinstance(x,memoryview) else int(x) if isinstance(x,Decimal) and x==x.to_integral_value() else x for x in values)
    def keys(self):return self.columns
    def __getitem__(self,key):return self.values[key if isinstance(key,(int,slice)) else self.columns.index(key)]
    def __iter__(self):return iter(self.values)
    def __len__(self):return len(self.values)
class Cursor:
    def __init__(self,rows=(),columns=(),rowcount=-1,lastrowid=None):self.rows=iter(rows);self.columns=tuple(columns);self.rowcount=rowcount;self.lastrowid=lastrowid
    def fetchone(self):
        value=next(self.rows,None);return Row(self.columns,value) if value is not None else None
    def fetchall(self):return list(self)
    def __iter__(self):
        while True:
            row=self.fetchone()
            if row is None:break
            yield row

@functools.lru_cache(maxsize=4096)
def translate(sql):
    if re.fullmatch(r'(SAVEPOINT|RELEASE(?: SAVEPOINT)?|ROLLBACK TO(?: SAVEPOINT)?) [a-z_]+',sql.strip(),re.I):return sql
    ignore=bool(re.match(r'\s*INSERT\s+OR\s+IGNORE\b',sql,re.I))
    sql=re.sub(r'\bINSERT\s+OR\s+IGNORE\b','INSERT',sql,flags=re.I)
    tree=sqlglot.parse_one(sql,read='sqlite')
    def transform(node):
        if isinstance(node,exp.OnConflict):node.set('conflict_keys',[x.this if isinstance(x,exp.Ordered) else x for x in node.args.get('conflict_keys') or []])
        if isinstance(node,(exp.JSONExtract,exp.JSONExtractScalar)):
            node.set('this',exp.Cast(this=node.this,to=exp.DataType.build('JSON')))
        return node
    tree=tree.transform(transform)
    rendered=tree.sql(dialect='postgres',identify=True)
    rendered=rendered.replace('CURRENT_TIMESTAMP',"(to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS'))")
    if ignore:rendered+=' ON CONFLICT DO NOTHING'
    return rendered

class Connection:
    def __init__(self,url):
        self.url=str(url);self.pool=pool(self.url);self.closed=False
        self.raw=None;self._context=None;self._context_applied=False
        try:
            self.raw=self.pool.getconn()
            if self.url not in _identities:
                _identities[self.url]={row[0] for row in self.raw.execute("SELECT table_name FROM information_schema.columns WHERE table_schema=current_schema() AND column_name='id' AND is_identity='YES'")}
                self.raw.rollback()
        except psycopg.Error as e:
            if self.raw is not None:
                try:self.raw.rollback()
                except psycopg.Error:pass
                finally:self.pool.putconn(self.raw)
            raise sqlite3.OperationalError('PostgreSQL connection unavailable') from e
    def set_context(self,org=None,user=None,system=False):
        # Transaction-local RLS context; never leaks across pooled checkouts
        # because commit/rollback clears it and close() rolls back.
        self._context=(org,user,bool(system));self._context_applied=False
        self._apply_context()
    def _apply_context(self):
        if self._context is None or self._context_applied:return
        org,user,system=self._context
        self.raw.execute("SELECT set_config('madar.org_id',%s,true),set_config('madar.user_id',%s,true),set_config('madar.system',%s,true)",
                         ('' if org is None else str(int(org)),'' if user is None else str(int(user)),'1' if system else '0'))
        self._context_applied=True
    def execute(self,sql,params=()):
        try:
            self._apply_context()
            if sql.strip().upper()=='BEGIN IMMEDIATE':
                self.raw.execute('SELECT pg_advisory_xact_lock(%s)',(WRITE_LOCK,));return Cursor()
            if sql.strip().upper().startswith('PRAGMA'):raise sqlite3.NotSupportedError('SQLite PRAGMA is not supported on PostgreSQL')
            rendered=translate(sql)
            insert=re.match(r'\s*INSERT\s+(?:OR\s+IGNORE\s+)?INTO\s+([a-z_]+)',sql,re.I)
            returning=bool(insert and insert[1] in _identities.get(self.url,set()) and 'RETURNING' not in rendered.upper())
            if returning:rendered+=' RETURNING "id"'
            # psycopg interprets literal percent signs when parameters are present.
            if params:rendered=rendered.replace('%','%%').replace('%%s','%s')
            write=bool(re.match(r'\s*(INSERT|UPDATE|DELETE)\b',sql,re.I))
            if write:self.raw.execute('SAVEPOINT madar_statement')
            try:cur=self.raw.execute(rendered,params or None)
            except psycopg.Error:
                if write:self.raw.execute('ROLLBACK TO SAVEPOINT madar_statement');self.raw.execute('RELEASE SAVEPOINT madar_statement')
                raise
            if write:self.raw.execute('RELEASE SAVEPOINT madar_statement')
            values=cur.fetchall() if cur.description else []
            return Cursor(values,[x.name for x in cur.description] if cur.description else (),cur.rowcount,values[0][0] if returning and values else None)
        except psycopg.IntegrityError as e:
            err=sqlite3.IntegrityError('PostgreSQL integrity constraint rejected the operation')
            err.sqlstate=e.sqlstate
            diag=getattr(e,'diag',None)
            err.constraint=getattr(diag,'constraint_name',None)
            err.column=getattr(diag,'column_name',None)
            err.table=getattr(diag,'table_name',None)
            raise err from e
        except psycopg.Error as e:
            err=sqlite3.OperationalError('PostgreSQL operation failed: '+e.sqlstate if e.sqlstate else 'PostgreSQL operation failed')
            err.sqlstate=e.sqlstate
            diag=getattr(e,'diag',None)
            err.constraint=getattr(diag,'constraint_name',None)
            err.column=getattr(diag,'column_name',None)
            err.table=getattr(diag,'table_name',None)
            raise err from e
    def executemany(self,sql,rows):
        count=0
        for row in rows:count+=max(0,self.execute(sql,row).rowcount)
        return Cursor(rowcount=count)
    def commit(self):
        self._context_applied=False
        try:self.raw.commit()
        except psycopg.Error as e:raise sqlite3.OperationalError('PostgreSQL commit unavailable; reconcile before retry') from e
    def rollback(self):
        self._context_applied=False
        try:self.raw.rollback()
        except psycopg.Error as e:raise sqlite3.OperationalError('PostgreSQL rollback unavailable') from e
    def close(self):
        if not self.closed:
            self.closed=True
            try:
                if not self.raw.closed:self.raw.rollback()
            except psycopg.Error:pass
            finally:self.pool.putconn(self.raw)
    def __enter__(self):return self
    def __exit__(self,typ,value,tb):
        try:self.rollback() if typ else self.commit()
        finally:self.close()

def connect(url):return Connection(url)

class SchemaNotReady(RuntimeError):
    """Schema missing/outdated for the restricted runtime role.

    Raised instead of attempting DDL at startup: migrations and grants
    are an out-of-band operation run with the migration/owner role
    (``python postgres_migrate.py``), never by the login that serves
    requests. The message names the cause and the external step and
    carries no connection details."""

# Tables/columns the runtime depends on beyond the version row: the
# additive v59-v63 objects plus the hospitals section. A version row
# alone must never let a half-migrated database start serving.
REQUIRED_TABLES=('organizations','users','employees','sessions',
    'schema_migrations','employee_details','permission_grants',
    'activation_codes','visibility_rules','problem_reports',
    'mutation_idempotency','hospitals','hospital_departments',
    'employee_hospital','hospital_transfers','hospital_scope_grants')
REQUIRED_COLUMNS={'users':('must_change_password','system_role'),
    'documents':('mime',),
    'requests':('decision_note',),'loans':('decision_note',),
    'salary_certificates':('decision_note',),
    'flex_forms':('name_en','icon','color','eligibility')}

def _migration_hint(found,expected):
    return (f'database schema is not ready (found version {found}, '
            f'requires {expected}); run the external migration with '
            'the migration/owner role before startup: '
            'MIGRATION_DATABASE_URL=<owner-url> python postgres_migrate.py '
            '(the runtime login must not run DDL or grants)')

def verify_schema(url):
    """Verify-only startup check for the restricted runtime login.

    Reads schema_migrations under the transaction-local system RLS
    context (it is a system-only table, so a NOBYPASSRLS login that
    inherits madar_app sees it only this way) and spot-checks the
    additive objects. Executes no DDL and no grants; any gap raises
    SchemaNotReady naming what is missing."""
    import migrations
    expected=migrations.CURRENT_VERSION
    with psycopg.connect(str(url)) as c:
        if not c.execute("SELECT to_regclass('schema_migrations')").fetchone()[0]:
            raise SchemaNotReady(_migration_hint('none',expected)+
                                 '; missing table: schema_migrations')
        c.execute("SELECT set_config('madar.system','1',true)")
        row=c.execute('SELECT max(version) FROM schema_migrations').fetchone()
        found=row[0] if row else None
        if found is None or found<expected:
            raise SchemaNotReady(_migration_hint(found,expected))
        tables={r[0] for r in c.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema=current_schema()")}
        missing=[t for t in REQUIRED_TABLES if t not in tables]
        if missing:
            raise SchemaNotReady(_migration_hint(found,expected)+
                                 '; missing tables: '+', '.join(missing))
        columns={}
        for table,column in c.execute(
                "SELECT table_name,column_name FROM information_schema.columns "
                "WHERE table_schema=current_schema()"):
            columns.setdefault(table,set()).add(column)
        missing_cols=[f'{t}.{col}' for t,cols in REQUIRED_COLUMNS.items()
                      for col in cols if col not in columns.get(t,set())]
        if missing_cols:
            raise SchemaNotReady(_migration_hint(found,expected)+
                                 '; missing columns: '+', '.join(missing_cols))
        _identities[str(url)]={row[0] for row in c.execute("SELECT table_name FROM information_schema.columns WHERE table_schema=current_schema() AND column_name='id' AND is_identity='YES'")}
    return found

def initialize(url):
    """Build schema from the real SQLite reference; defer FKs until every table exists.

    With MADAR_DB_AUTO_MIGRATE=0 (the only mode the Vercel runtime
    uses) this is verify-only: no DDL, no grants, safe for a
    NOBYPASSRLS login inheriting madar_app. The building path below
    is for the external migration role only."""
    if os.environ.get('MADAR_DB_AUTO_MIGRATE')=='0':
        verify_schema(url)
        return
    import core, tempfile
    with tempfile.TemporaryDirectory(prefix='madar-schema-') as tmp:
        path=os.path.join(tmp,'reference.db');core.initialize(path)
        with core.connect(path) as ref:
            tables=ref.execute("SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
            indexes=ref.execute("SELECT sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL").fetchall()
            versions=[r[0] for r in ref.execute('SELECT version FROM schema_migrations')]
    identities=set();foreign=[]
    with psycopg.connect(str(url)) as c:
        c.execute('SELECT pg_advisory_xact_lock(%s)',(WRITE_LOCK,))
        for table,ddl in tables:
            tree=sqlglot.parse_one(ddl,read='sqlite');tree.set('exists',True)
            parts=[]
            for item in tree.this.expressions:
                if isinstance(item,exp.ForeignKey):foreign.append((table,item));continue
                if isinstance(item,exp.ColumnDef):
                    constraints=[]
                    primary=False
                    for constraint in item.constraints:
                        if isinstance(constraint.kind,exp.Reference):
                            foreign.append((table,exp.ForeignKey(expressions=[item.this.copy()],reference=constraint.kind.copy())));continue
                        if isinstance(constraint.kind,exp.PrimaryKeyColumnConstraint):primary=True
                        constraints.append(constraint)
                    item.set('constraints',constraints)
                    typ=item.args.get('kind')
                    if typ and typ.this in (exp.DataType.Type.INT,exp.DataType.Type.BIGINT):
                        item.set('kind',exp.DataType.build('BIGINT'))
                        if primary and item.name=='id':
                            identities.add(table);item.append('constraints',exp.ColumnConstraint(kind=exp.GeneratedAsIdentityColumnConstraint(this=False)))
                    if typ and typ.this==exp.DataType.Type.BLOB:item.set('kind',exp.DataType.build('BYTEA'))
                parts.append(item)
            tree.this.set('expressions',parts)
            c.execute(tree.sql(dialect='postgres',identify=True).replace('CURRENT_TIMESTAMP',"(to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS'))"))
        # Composite tenant/user FKs may reference explicit UNIQUE indexes.
        # Install all indexes after tables but before validating references.
        for (ddl,) in indexes:
            tree=sqlglot.parse_one(ddl,read='sqlite');tree.set('exists',True);c.execute(tree.sql(dialect='postgres',identify=True).replace('CURRENT_TIMESTAMP',"(to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS'))"))
        for table,fk in foreign:
            name='fk_'+table+'_'+str(len(fk.expressions))+'_'+ '_'.join(x.name for x in fk.expressions)
            if not c.execute('SELECT 1 FROM pg_constraint WHERE conname=%s AND conrelid=%s::regclass',(name,'"'+table+'"')).fetchone():
                c.execute('ALTER TABLE "'+table+'" ADD CONSTRAINT "'+name+'" '+fk.sql(dialect='postgres',identify=True)+' DEFERRABLE INITIALLY IMMEDIATE')
        for version in versions:c.execute('INSERT INTO schema_migrations(version) VALUES(%s) ON CONFLICT DO NOTHING',(version,))
        c.execute('ALTER TABLE security_sessions ADD COLUMN IF NOT EXISTS last_seen BIGINT NOT NULL DEFAULT 0')
        c.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS must_change_password BIGINT NOT NULL DEFAULT 0')
        c.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS system_role TEXT')
        c.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS mime TEXT NOT NULL DEFAULT 'application/pdf'")
        c.execute('ALTER TABLE attendance ADD COLUMN IF NOT EXISTS site BIGINT')
        c.execute('ALTER TABLE attendance_imports ADD COLUMN IF NOT EXISTS device BIGINT')
        for _t in ('requests','loans','salary_certificates'):
            c.execute(f"ALTER TABLE {_t} ADD COLUMN IF NOT EXISTS decision_note TEXT NOT NULL DEFAULT ''")
        c.execute('UPDATE security_sessions SET last_seen=created WHERE last_seen=0')
        import postgres_rls
        postgres_rls.install(c)
        # Seed inactive zero-price SaaS template plans (RC59); SQLite schema
        # creation seeds them via saas.SCHEMA, PostgreSQL DDL build does not.
        import saas
        c.execute("SELECT set_config('madar.system','1',true)")
        for code,name,cycle,emp,branch,users,features,trial,grace in saas.TEMPLATE_PLANS:
            c.execute('INSERT INTO saas_plans(code,name,cycle,price_halalas,employee_limit,'
                      'branch_limit,user_limit,features,trial_days,grace_days,active) '
                      'VALUES(%s,%s,%s,0,%s,%s,%s,%s,%s,%s,0) ON CONFLICT(code) DO NOTHING',
                      (code,name,cycle,emp,branch,users,features,trial,grace))
    _identities[str(url)]=identities
    return len(tables)

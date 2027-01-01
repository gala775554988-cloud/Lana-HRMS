"""External PostgreSQL migration for Lana HR (migration/owner role only).

The Vercel runtime connects with a dedicated login that inherits the
NOLOGIN madar_app role (NOBYPASSRLS, no table ownership) and must
never run DDL or grants at cold start. Schema changes are applied
here, out of band, with the migration/owner connection:

    MIGRATION_DATABASE_URL=<owner-url> python postgres_migrate.py
    MIGRATION_DATABASE_URL=<owner-url> python postgres_migrate.py init

``init`` additionally builds the full schema + RLS policies on an
empty database (postgres.initialize) before the additive step.
Both forms end with postgres.verify_schema, the same verify-only
check the runtime performs at startup. The URL is read from the
environment only and is never printed.
"""
import os
import sys


def apply_additive_migration(url):
    """Schema v59-v63 additive changes, idempotent. External migration
    role only: the request-serving runtime never calls this.
    v60 adds the employee_details full-file table and v61 the
    problem_reports table, each with the same org RLS policy that
    postgres_rls.classify assigns to every org-carrying table. Existing
    employees are untouched (details rows are created on first save)."""
    if not url:
        raise ValueError('migration database URL is required')
    import psycopg
    with psycopg.connect(url) as c:
        c.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS '
                  'must_change_password BIGINT NOT NULL DEFAULT 0')
        c.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS '
                  'system_role TEXT')
        # Employee documents gained image types (2026-12-30); existing
        # rows were PDF-only, which is exactly the column default.
        c.execute('ALTER TABLE documents ADD COLUMN IF NOT EXISTS '
                  "mime TEXT NOT NULL DEFAULT 'application/pdf'")
        c.execute('INSERT INTO schema_migrations(version) VALUES(59) '
                  'ON CONFLICT DO NOTHING')
        c.execute(
            'CREATE TABLE IF NOT EXISTS employee_details('
            'org BIGINT NOT NULL,employee BIGINT NOT NULL,'
            "details TEXT NOT NULL DEFAULT '{}',identity_cipher BYTEA,"
            'identity_hmac TEXT,passport_cipher BYTEA,iban_cipher BYTEA,'
            'updated_by BIGINT NOT NULL REFERENCES users(id),'
            'updated_at TEXT NOT NULL DEFAULT '
            "(to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC',"
            "'YYYY-MM-DD HH24:MI:SS')),"
            'PRIMARY KEY(org,employee),'
            'FOREIGN KEY(org,employee) REFERENCES employees(org,id))')
        c.execute('CREATE INDEX IF NOT EXISTS users_org_employee '
                  'ON users(org,employee)')
        c.execute('CREATE INDEX IF NOT EXISTS employees_org_department '
                  'ON employees(org,department,id)')
        c.execute('CREATE INDEX IF NOT EXISTS employee_details_identity '
                  'ON employee_details(org,identity_hmac)')
        c.execute('ALTER TABLE employee_details '
                  'ENABLE ROW LEVEL SECURITY')
        c.execute('ALTER TABLE employee_details '
                  'FORCE ROW LEVEL SECURITY')
        c.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE "
            "tablename='employee_details' AND "
            "policyname='madar_tenant_isolation') THEN "
            'CREATE POLICY madar_tenant_isolation ON employee_details '
            'FOR ALL USING ('
            "current_setting('madar.system', true) = '1' OR "
            "org = NULLIF(current_setting('madar.org_id', true), '')"
            '::bigint) WITH CHECK ('
            "current_setting('madar.system', true) = '1' OR "
            "org = NULLIF(current_setting('madar.org_id', true), '')"
            '::bigint); END IF; END $$')
        c.execute(
            "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE "
            "rolname='madar_app') THEN GRANT SELECT, INSERT, UPDATE, "
            'DELETE ON employee_details TO madar_app; END IF; END $$')
        c.execute('INSERT INTO schema_migrations(version) VALUES(60) '
                  'ON CONFLICT DO NOTHING')
        # Rejection reasons (audit fix 2026-12-26): decision_note on the
        # direct-decision request tables; existing rows keep ''.
        for _table in ('requests', 'loans', 'salary_certificates'):
            c.execute(f'ALTER TABLE {_table} ADD COLUMN IF NOT EXISTS '
                      "decision_note TEXT NOT NULL DEFAULT ''")
        # Append-only audit for the runtime role (postgres_rls.install
        # does the same, but AUTO_MIGRATE=0 means install does not
        # re-run on the existing official database, so re-apply here).
        # Guarded so a connection without grantor rights cannot break
        # cold start; the migration-role install remains authoritative.
        c.execute(
            "DO $$ BEGIN "
            "IF EXISTS (SELECT 1 FROM pg_roles WHERE "
            "rolname='madar_app') THEN "
            "IF to_regclass('audit') IS NOT NULL THEN "
            'REVOKE UPDATE, DELETE ON audit FROM madar_app; END IF; '
            "IF to_regclass('audit_proofs') IS NOT NULL THEN "
            'REVOKE UPDATE, DELETE ON audit_proofs FROM madar_app; '
            'END IF; END IF; '
            'EXCEPTION WHEN insufficient_privilege THEN NULL; END $$')
        for col, ddl in (
                ('name_en', "TEXT NOT NULL DEFAULT ''"),
                ('icon', "TEXT NOT NULL DEFAULT 'file-text'"),
                ('color', "TEXT NOT NULL DEFAULT '#2563eb'"),
                ('eligibility', "TEXT NOT NULL DEFAULT '{}'")):
            c.execute('ALTER TABLE flex_forms ADD COLUMN IF NOT EXISTS '
                      f'{col} {ddl}')
        for table, ddl in (
            ('permission_grants',
             'CREATE TABLE IF NOT EXISTS permission_grants('
             'org BIGINT NOT NULL,user_id BIGINT NOT NULL '
             'REFERENCES users(id),permission TEXT NOT NULL,'
             "scope TEXT NOT NULL DEFAULT 'team',"
             'granted_by BIGINT NOT NULL REFERENCES users(id),'
             'created_at TEXT NOT NULL DEFAULT '
             "(to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC',"
             "'YYYY-MM-DD HH24:MI:SS')),"
             'PRIMARY KEY(org,user_id,permission))'),
            ('activation_codes',
             'CREATE TABLE IF NOT EXISTS activation_codes('
             'org BIGINT NOT NULL,user_id BIGINT NOT NULL '
             'REFERENCES users(id),cipher BYTEA,'
             'created_at TEXT NOT NULL DEFAULT '
             "(to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC',"
             "'YYYY-MM-DD HH24:MI:SS')),used_at TEXT,"
             'PRIMARY KEY(org,user_id))'),
            ('visibility_rules',
             'CREATE TABLE IF NOT EXISTS visibility_rules('
             'org BIGINT NOT NULL,role TEXT NOT NULL,key TEXT NOT NULL,'
             'visible BIGINT NOT NULL DEFAULT 1,'
             'updated_by BIGINT NOT NULL REFERENCES users(id),'
             'updated_at TEXT NOT NULL DEFAULT '
             "(to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC',"
             "'YYYY-MM-DD HH24:MI:SS')),"
             'PRIMARY KEY(org,role,key))'),
        ):
            c.execute(ddl)
            c.execute(f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY')
            c.execute(f'ALTER TABLE {table} FORCE ROW LEVEL SECURITY')
            c.execute(
                "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_policies "
                f"WHERE tablename='{table}' AND "
                "policyname='madar_tenant_isolation') THEN "
                f'CREATE POLICY madar_tenant_isolation ON {table} '
                'FOR ALL USING ('
                "current_setting('madar.system', true) = '1' OR "
                "org = NULLIF(current_setting('madar.org_id', true), '')"
                '::bigint) WITH CHECK ('
                "current_setting('madar.system', true) = '1' OR "
                "org = NULLIF(current_setting('madar.org_id', true), '')"
                '::bigint); END IF; END $$')
            c.execute(
                "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE "
                "rolname='madar_app') THEN GRANT SELECT, INSERT, UPDATE, "
                f'DELETE ON {table} TO madar_app; END IF; END $$')
        # v61: problem_reports, exactly problem_reports.SCHEMA (which
        # core.initialize executes) as postgres.initialize renders it:
        # INTEGER -> BIGINT, id PRIMARY KEY -> identity, and
        # CURRENT_TIMESTAMP defaults -> UTC text. Without this the
        # v60 production database fails the v61 version check and
        # every request 503s while AUTO_MIGRATE=0.
        c.execute(
            'CREATE TABLE IF NOT EXISTS problem_reports('
            'id BIGINT PRIMARY KEY GENERATED BY DEFAULT AS IDENTITY,'
            'org BIGINT NOT NULL REFERENCES organizations(id),'
            'user_id BIGINT NOT NULL REFERENCES users(id),'
            'employee BIGINT,'
            'role TEXT NOT NULL,'
            "page TEXT NOT NULL DEFAULT '',"
            "category TEXT NOT NULL DEFAULT 'other' CHECK(category IN "
            "('bug','slow','data','suggestion','other')),"
            'description TEXT NOT NULL CHECK(length(description) '
            'BETWEEN 1 AND 2000),'
            "status TEXT NOT NULL DEFAULT 'new' CHECK(status IN "
            "('new','in_progress','closed')),"
            'created_at TEXT NOT NULL DEFAULT '
            "(to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC',"
            "'YYYY-MM-DD HH24:MI:SS')),"
            'updated_at TEXT NOT NULL DEFAULT '
            "(to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC',"
            "'YYYY-MM-DD HH24:MI:SS')),"
            'UNIQUE(org,id),'
            'FOREIGN KEY(org,employee) REFERENCES employees(org,id))')
        c.execute('CREATE INDEX IF NOT EXISTS problem_reports_org_status '
                  'ON problem_reports(org,status,id)')
        c.execute('ALTER TABLE problem_reports '
                  'ENABLE ROW LEVEL SECURITY')
        c.execute('ALTER TABLE problem_reports '
                  'FORCE ROW LEVEL SECURITY')
        c.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE "
            "tablename='problem_reports' AND "
            "policyname='madar_tenant_isolation') THEN "
            'CREATE POLICY madar_tenant_isolation ON problem_reports '
            'FOR ALL USING ('
            "current_setting('madar.system', true) = '1' OR "
            "org = NULLIF(current_setting('madar.org_id', true), '')"
            '::bigint) WITH CHECK ('
            "current_setting('madar.system', true) = '1' OR "
            "org = NULLIF(current_setting('madar.org_id', true), '')"
            '::bigint); END IF; END $$')
        c.execute(
            "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE "
            "rolname='madar_app') THEN GRANT SELECT, INSERT, UPDATE, "
            'DELETE ON problem_reports TO madar_app; '
            "EXECUTE 'GRANT USAGE, SELECT ON SEQUENCE ' || "
            "pg_get_serial_sequence('problem_reports', 'id') || "
            "' TO madar_app'; END IF; END $$")
        c.execute('INSERT INTO schema_migrations(version) VALUES(61) '
                  'ON CONFLICT DO NOTHING')
        # v62: mutation_idempotency (double-click/retry safety), org RLS.
        c.execute(
            'CREATE TABLE IF NOT EXISTS mutation_idempotency('
            'org BIGINT NOT NULL REFERENCES organizations(id),'
            'user_id BIGINT NOT NULL REFERENCES users(id),'
            'path TEXT NOT NULL,idem_key TEXT NOT NULL,'
            'payload_hash TEXT NOT NULL,result TEXT NOT NULL,'
            'created_at TEXT NOT NULL DEFAULT '
            "(to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC',"
            "'YYYY-MM-DD HH24:MI:SS')),"
            'PRIMARY KEY(org,user_id,path,idem_key))')
        c.execute('ALTER TABLE mutation_idempotency '
                  'ENABLE ROW LEVEL SECURITY')
        c.execute('ALTER TABLE mutation_idempotency '
                  'FORCE ROW LEVEL SECURITY')
        c.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE "
            "tablename='mutation_idempotency' AND "
            "policyname='madar_tenant_isolation') THEN "
            'CREATE POLICY madar_tenant_isolation ON mutation_idempotency '
            'FOR ALL USING ('
            "current_setting('madar.system', true) = '1' OR "
            "org = NULLIF(current_setting('madar.org_id', true), '')"
            '::bigint) WITH CHECK ('
            "current_setting('madar.system', true) = '1' OR "
            "org = NULLIF(current_setting('madar.org_id', true), '')"
            '::bigint); END IF; END $$')
        c.execute(
            "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE "
            "rolname='madar_app') THEN GRANT SELECT, INSERT, UPDATE, "
            'DELETE ON mutation_idempotency TO madar_app; END IF; END $$')
        c.execute('INSERT INTO schema_migrations(version) VALUES(62) '
                  'ON CONFLICT DO NOTHING')
        # v63: scale-review indexes only (migrations.SCHEMA carries the
        # same CREATE INDEX IF NOT EXISTS statements for SQLite/PG).
        import migrations as _mig
        for _stmt in _mig.SCHEMA.split(';'):
            _stmt=_stmt.strip()
            if _stmt.upper().startswith('CREATE INDEX'):
                c.execute(_stmt)
        c.execute('INSERT INTO schema_migrations(version) VALUES(63) '
                  'ON CONFLICT DO NOTHING')


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv not in ([], ['init']):
        print('usage: python postgres_migrate.py [init]', file=sys.stderr)
        return 2
    url = (os.environ.get('MIGRATION_DATABASE_URL')
           or os.environ.get('DATABASE_URL'))
    if not url:
        print('MIGRATION_DATABASE_URL (migration/owner role) is required',
              file=sys.stderr)
        return 2
    os.environ.pop('MADAR_DB_AUTO_MIGRATE', None)
    import postgres
    if argv == ['init']:
        postgres.initialize(url)
    apply_additive_migration(url)
    version = postgres.verify_schema(url)
    print(f'schema ready: version {version}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

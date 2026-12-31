"""PostgreSQL Row Level Security installation for MADAR HR (RC56).

Classification (164 tables at schema 62; v62 adds mutation_idempotency with org):
- 153 tables carry ``org``      -> tenant policy on ``org`` (incl. 5 saas_*).
- ``saas_plans``                -> readable by tenant contexts, system-only writes.
- ``organizations``             -> tenant policy on ``id``.
- 4 tables carry ``user_id``    -> owner policy on ``user_id``
  (sessions, mfa_accounts, mfa_recovery, dashboard_preferences).
- ``security_sessions``         -> owner policy through its session row.
- ``attendance_import_rows``    -> tenant policy through its import batch.
- ``login_limits``, ``schema_migrations``, ``sso_flows`` are system-only
  (pre-authentication / migration state) and require the system context.

The application sets transaction-local context (``madar.org_id``,
``madar.user_id``, ``madar.system``) via ``postgres.Connection.set_context``.
``madar.system='1'`` is set only by server-internal pre-authentication and
operator/worker paths (login lookup, SSO flow, webhooks before tenant
resolution, automation/backup/migration workers); authenticated requests
always run with org+user context and system off. RLS is defence in depth
behind the existing application-level tenant scoping: a query that forgets
its ``org`` filter still cannot cross tenants.

The migration/owner role installs policies; the runtime should connect as
a login inheriting ``madar_app`` (NOLOGIN, NOSUPERUSER, NOBYPASSRLS).
FORCE ROW LEVEL SECURITY also binds the table owner, so connecting as the
owner does not silently bypass policies.
"""

POLICY = 'madar_tenant_isolation'
APP_ROLE = 'madar_app'
SYSTEM_ONLY = frozenset({'login_limits', 'schema_migrations', 'sso_flows'})
SPECIAL = frozenset({'organizations', 'security_sessions', 'attendance_import_rows', 'saas_plans'})

_ORG = ("current_setting('madar.system', true) = '1' OR "
        "org = NULLIF(current_setting('madar.org_id', true), '')::bigint")
_USER = ("current_setting('madar.system', true) = '1' OR "
         "user_id = NULLIF(current_setting('madar.user_id', true), '')::bigint")
_EXPRESSIONS = {
    'organizations': ("current_setting('madar.system', true) = '1' OR "
                      "id = NULLIF(current_setting('madar.org_id', true), '')::bigint"),
    'security_sessions': ("current_setting('madar.system', true) = '1' OR EXISTS "
                          "(SELECT 1 FROM sessions s WHERE s.token = security_sessions.token "
                          "AND s.user_id = NULLIF(current_setting('madar.user_id', true), '')::bigint)"),
    'attendance_import_rows': ("current_setting('madar.system', true) = '1' OR EXISTS "
                               "(SELECT 1 FROM attendance_imports b WHERE b.id = attendance_import_rows.batch "
                               "AND b.org = NULLIF(current_setting('madar.org_id', true), '')::bigint)"),
}
_SYSTEM = "current_setting('madar.system', true) = '1'"
# RC59: plan catalogue is readable by any authenticated tenant context so a
# tenant admin can see purchasable plans, but only the system/operator
# context may write it. Value is a (USING, WITH CHECK) pair.
_EXPRESSIONS['saas_plans'] = (
    "current_setting('madar.system', true) = '1' OR "
    "NULLIF(current_setting('madar.org_id', true), '') IS NOT NULL",
    _SYSTEM,
)


def classify(columns_by_table):
    """Return {table: policy-expression} for every table; fail closed.

    Unknown tables without org/user_id get the system-only policy so a new
    table can never silently become world-readable to tenant contexts.
    """
    result = {}
    for table, columns in sorted(columns_by_table.items()):
        if table in _EXPRESSIONS:
            result[table] = _EXPRESSIONS[table]
        elif table in SYSTEM_ONLY:
            result[table] = _SYSTEM
        elif 'org' in columns:
            result[table] = _ORG
        elif 'user_id' in columns:
            result[table] = _USER
        else:
            result[table] = _SYSTEM
    return result


def policy_sql(table, expression):
    using, check = expression if isinstance(expression, tuple) else (expression, expression)
    return [
        f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY',
        f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY',
        f'DROP POLICY IF EXISTS {POLICY} ON "{table}"',
        f'CREATE POLICY {POLICY} ON "{table}" FOR ALL '
        f'USING ({using}) WITH CHECK ({check})',
    ]


def install(c):
    """Install/refresh RLS on a raw psycopg connection (migration role)."""
    columns = {}
    for table, column in c.execute(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema()"):
        columns.setdefault(table, set()).add(column)
    policies = classify(columns)
    c.execute(
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'madar_app') "
        "THEN CREATE ROLE madar_app NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
        "NOREPLICATION NOBYPASSRLS; END IF; END $$")
    c.execute('ALTER ROLE madar_app NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS')
    c.execute('GRANT USAGE ON SCHEMA public TO madar_app')
    for table, expression in policies.items():
        for statement in policy_sql(table, expression):
            c.execute(statement)
    c.execute('GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO madar_app')
    # Audit trail is append-only for the runtime role: even a compromised
    # application process must not rewrite or erase its own audit rows or
    # their HMAC proofs. Revoke after the blanket grant above (default
    # privileges below only affect tables created later; audit tables
    # already exist here, and re-running install re-applies this revoke).
    for table in ('audit', 'audit_proofs'):
        if table in policies:
            c.execute(f'REVOKE UPDATE, DELETE ON "{table}" FROM madar_app')
    c.execute('GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO madar_app')
    c.execute('ALTER DEFAULT PRIVILEGES IN SCHEMA public '
              'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO madar_app')
    c.execute('ALTER DEFAULT PRIVILEGES IN SCHEMA public '
              'GRANT USAGE, SELECT ON SEQUENCES TO madar_app')
    return policies


def rollback_sql(tables):
    """Documented rollback: drop policies and disable RLS (operator-run)."""
    statements = []
    for table in sorted(tables):
        statements.append(f'DROP POLICY IF EXISTS {POLICY} ON "{table}"')
        statements.append(f'ALTER TABLE "{table}" NO FORCE ROW LEVEL SECURITY')
        statements.append(f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY')
    return statements

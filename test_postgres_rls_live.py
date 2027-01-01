"""Live cross-tenant PostgreSQL RLS proof (RC56).

Skipped without an isolated disposable test DSN, exactly like
test_postgres_migration: set MADAR_TEST_PG_URL to a database whose name
ends in ``_test``. The CI ``postgres`` job already provides that DSN and
runs ``python -m unittest test_postgres_migration``; that module imports
this test case so the live proof runs there without workflow changes.

The DSN role is the migration/owner role (superuser in CI). Every tenant
assertion runs after ``SET ROLE madar_app`` (NOLOGIN, NOSUPERUSER,
NOBYPASSRLS), mirroring a production login that inherits ``madar_app``;
a superuser would bypass RLS even with FORCE, so asserting as the DSN
role itself would prove nothing. All data is synthetic and the public
schema is dropped before and after the class.
"""
import os
import unittest
from contextlib import contextmanager

import psycopg
from psycopg.conninfo import conninfo_to_dict

import core
import postgres
import postgres_rls


@unittest.skipUnless(os.environ.get('MADAR_TEST_PG_URL'), 'isolated PostgreSQL not configured')
class PostgresRlsLiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url = os.environ['MADAR_TEST_PG_URL']
        if not conninfo_to_dict(cls.url).get('dbname', '').endswith('_test'):
            raise unittest.SkipTest('Disposable test database required')
        postgres.close_pools()
        with psycopg.connect(cls.url, autocommit=True) as c:
            c.execute('DROP SCHEMA public CASCADE')
            c.execute('CREATE SCHEMA public')
        # Production schema path: builds all tables and installs RLS.
        core.initialize(cls.url)
        cls._seed()

    @classmethod
    def tearDownClass(cls):
        postgres.close_pools()
        with psycopg.connect(cls.url, autocommit=True) as c:
            c.execute('DROP SCHEMA public CASCADE')
            c.execute('CREATE SCHEMA public')

    @classmethod
    @contextmanager
    def as_app(cls, org=None, user=None, system=False, set_values=True):
        """Raw connection as madar_app with transaction-local RLS context."""
        conn = psycopg.connect(cls.url)
        try:
            conn.execute('SET ROLE madar_app')
            if set_values:
                conn.execute(
                    "SELECT set_config('madar.org_id',%s,true),"
                    "set_config('madar.user_id',%s,true),"
                    "set_config('madar.system',%s,true)",
                    ('' if org is None else str(org),
                     '' if user is None else str(user),
                     '1' if system else '0'))
            yield conn
        finally:
            conn.rollback()
            conn.close()

    @classmethod
    def _seed(cls):
        with cls.as_app(system=True) as c:
            cls.org_a = c.execute(
                "INSERT INTO organizations(name) VALUES('Synthetic A') RETURNING id").fetchone()[0]
            cls.org_b = c.execute(
                "INSERT INTO organizations(name) VALUES('Synthetic B') RETURNING id").fetchone()[0]
            cls.user_a = c.execute(
                "INSERT INTO users(org,username,password,role) VALUES(%s,'rls-a','x','admin') RETURNING id",
                (cls.org_a,)).fetchone()[0]
            cls.user_b = c.execute(
                "INSERT INTO users(org,username,password,role) VALUES(%s,'rls-b','x','admin') RETURNING id",
                (cls.org_b,)).fetchone()[0]
            cls.emp_a = c.execute(
                "INSERT INTO employees(org,number,name,department,base) "
                "VALUES(%s,'A1','Synthetic A','HR',100) RETURNING id", (cls.org_a,)).fetchone()[0]
            cls.emp_b = c.execute(
                "INSERT INTO employees(org,number,name,department,base) "
                "VALUES(%s,'B1','Synthetic B','HR',200) RETURNING id", (cls.org_b,)).fetchone()[0]
            run_a = c.execute(
                "INSERT INTO payroll(org,period,created_by) VALUES(%s,'2026-11',%s) RETURNING id",
                (cls.org_a, cls.user_a)).fetchone()[0]
            run_b = c.execute(
                "INSERT INTO payroll(org,period,created_by) VALUES(%s,'2026-11',%s) RETURNING id",
                (cls.org_b, cls.user_b)).fetchone()[0]
            c.execute('INSERT INTO payroll_lines(org,run,employee,base,allowance,net) VALUES(%s,%s,%s,100,0,100)',
                      (cls.org_a, run_a, cls.emp_a))
            c.execute('INSERT INTO payroll_lines(org,run,employee,base,allowance,net) VALUES(%s,%s,%s,200,0,200)',
                      (cls.org_b, run_b, cls.emp_b))
            c.execute("INSERT INTO sessions(token,user_id,csrf,expires) VALUES('tok-a',%s,'csrf-a',9999999999)",
                      (cls.user_a,))
            c.execute("INSERT INTO sessions(token,user_id,csrf,expires) VALUES('tok-b',%s,'csrf-b',9999999999)",
                      (cls.user_b,))
            c.execute("INSERT INTO security_sessions(token,public_id,created,last_seen) "
                      "VALUES('tok-a','pub-a',1,1)")
            c.execute("INSERT INTO security_sessions(token,public_id,created,last_seen) "
                      "VALUES('tok-b','pub-b',1,1)")
            c.execute("INSERT INTO dashboard_preferences(user_id,widgets) VALUES(%s,'[]')", (cls.user_a,))
            c.execute("INSERT INTO dashboard_preferences(user_id,widgets) VALUES(%s,'[]')", (cls.user_b,))
            batch_a = c.execute(
                "INSERT INTO attendance_imports(org,actor,source) VALUES(%s,%s,'synthetic') RETURNING id",
                (cls.org_a, cls.user_a)).fetchone()[0]
            batch_b = c.execute(
                "INSERT INTO attendance_imports(org,actor,source) VALUES(%s,%s,'synthetic') RETURNING id",
                (cls.org_b, cls.user_b)).fetchone()[0]
            c.execute("INSERT INTO attendance_import_rows(batch,line,number,day,arrival,departure,status,reason) "
                      "VALUES(%s,1,'A1','2026-11-01','08:00','16:00','ok','')", (batch_a,))
            c.execute("INSERT INTO attendance_import_rows(batch,line,number,day,arrival,departure,status,reason) "
                      "VALUES(%s,1,'B1','2026-11-01','08:00','16:00','ok','')", (batch_b,))
            c.execute("INSERT INTO login_limits(bucket,failures,until) VALUES('synthetic',1,1)")
            c.commit()

    def test_all_tables_forced_rls_with_policy_and_app_role_cannot_bypass(self):
        with psycopg.connect(self.url) as c:
            tables = {r[0]: r[1:] for r in c.execute(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE relnamespace='public'::regnamespace AND relkind='r'")}
            self.assertEqual(len(tables), 164)
            columns = {}
            for table, column in c.execute(
                    "SELECT table_name, column_name FROM information_schema.columns "
                    "WHERE table_schema='public'"):
                columns.setdefault(table, set()).add(column)
            self.assertEqual(set(postgres_rls.classify(columns)), set(tables))
            for table, (enabled, forced) in tables.items():
                self.assertTrue(enabled, table)
                self.assertTrue(forced, table)
            policies = {r[0] for r in c.execute(
                "SELECT tablename FROM pg_policies WHERE schemaname='public' AND policyname=%s",
                (postgres_rls.POLICY,))}
            self.assertEqual(policies, set(tables))
            role = c.execute(
                "SELECT rolsuper, rolbypassrls, rolcanlogin FROM pg_roles WHERE rolname='madar_app'"
            ).fetchone()
            self.assertEqual(role, (False, False, False))

    def test_tenant_sees_only_own_rows(self):
        with self.as_app(org=self.org_a, user=self.user_a) as c:
            self.assertEqual([r[0] for r in c.execute('SELECT id FROM organizations')], [self.org_a])
            self.assertEqual([r[0] for r in c.execute('SELECT id FROM employees')], [self.emp_a])
            self.assertEqual(c.execute('SELECT org, net FROM payroll_lines').fetchall(),
                             [(self.org_a, 100)])
            self.assertEqual(c.execute('SELECT count(*) FROM users').fetchone()[0], 1)
            self.assertEqual(
                c.execute('SELECT count(*) FROM employees WHERE id=%s', (self.emp_b,)).fetchone()[0], 0)
            self.assertEqual([r[0] for r in c.execute('SELECT number FROM attendance_import_rows')], ['A1'])
        with self.as_app(org=self.org_b, user=self.user_b) as c:
            self.assertEqual([r[0] for r in c.execute('SELECT id FROM employees')], [self.emp_b])
            self.assertEqual([r[0] for r in c.execute('SELECT number FROM attendance_import_rows')], ['B1'])

    def test_tenant_cannot_update_or_delete_other_tenant(self):
        with self.as_app(org=self.org_a, user=self.user_a) as c:
            self.assertEqual(
                c.execute("UPDATE employees SET name='hacked' WHERE id=%s", (self.emp_b,)).rowcount, 0)
            self.assertEqual(
                c.execute('DELETE FROM employees WHERE id=%s', (self.emp_b,)).rowcount, 0)
            self.assertEqual(
                c.execute("UPDATE organizations SET name='hacked' WHERE id=%s", (self.org_b,)).rowcount, 0)
            # Own row is writable, proving the policy is not read-only.
            self.assertEqual(
                c.execute("UPDATE employees SET name='Synthetic A2' WHERE id=%s", (self.emp_a,)).rowcount, 1)
            c.rollback()
        with self.as_app(system=True) as c:
            self.assertEqual(
                c.execute('SELECT name FROM employees WHERE id=%s', (self.emp_b,)).fetchone()[0],
                'Synthetic B')

    def test_with_check_rejects_cross_tenant_insert_and_move(self):
        with self.as_app(org=self.org_a, user=self.user_a) as c:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                c.execute("INSERT INTO employees(org,number,name,department,base) "
                          "VALUES(%s,'X1','Cross','HR',1)", (self.org_b,))
            c.rollback()
            c.execute('SET ROLE madar_app')
            c.execute("SELECT set_config('madar.org_id',%s,true),set_config('madar.system','0',true)",
                      (str(self.org_a),))
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                c.execute('UPDATE employees SET org=%s WHERE id=%s', (self.org_b, self.emp_a))
            c.rollback()
            # Same-tenant insert passes WITH CHECK.
            c.execute('SET ROLE madar_app')
            c.execute("SELECT set_config('madar.org_id',%s,true),set_config('madar.system','0',true)",
                      (str(self.org_a),))
            c.execute("INSERT INTO employees(org,number,name,department,base) "
                      "VALUES(%s,'A2','Synthetic A2','HR',1)", (self.org_a,))
            c.rollback()

    def test_no_context_fails_closed(self):
        for kwargs in ({}, {'set_values': False}):
            with self.as_app(**kwargs) as c:
                for table in ('organizations', 'employees', 'users', 'payroll_lines',
                              'sessions', 'dashboard_preferences', 'attendance_import_rows',
                              'login_limits', 'schema_migrations'):
                    self.assertEqual(
                        c.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0], 0, (kwargs, table))
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    c.execute("INSERT INTO employees(org,number,name,department,base) "
                              "VALUES(%s,'X2','NoCtx','HR',1)", (self.org_a,))

    def test_user_scoped_tables_follow_user_context(self):
        with self.as_app(org=self.org_a, user=self.user_a) as c:
            self.assertEqual([r[0] for r in c.execute('SELECT token FROM sessions')], ['tok-a'])
            self.assertEqual([r[0] for r in c.execute('SELECT public_id FROM security_sessions')], ['pub-a'])
            self.assertEqual([r[0] for r in c.execute('SELECT user_id FROM dashboard_preferences')],
                             [self.user_a])
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                c.execute("INSERT INTO sessions(token,user_id,csrf,expires) "
                          "VALUES('tok-x',%s,'csrf-x',9999999999)", (self.user_b,))
        # Org context alone does not unlock another user's rows.
        with self.as_app(org=self.org_a) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM sessions').fetchone()[0], 0)
            self.assertEqual(c.execute('SELECT count(*) FROM dashboard_preferences').fetchone()[0], 0)

    def test_system_only_tables_require_system_context(self):
        with self.as_app(org=self.org_a, user=self.user_a) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM login_limits').fetchone()[0], 0)
            self.assertEqual(c.execute('SELECT count(*) FROM schema_migrations').fetchone()[0], 0)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                c.execute("INSERT INTO login_limits(bucket,failures,until) VALUES('x',1,1)")
        with self.as_app(system=True) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM login_limits').fetchone()[0], 1)
            self.assertGreater(c.execute('SELECT count(*) FROM schema_migrations').fetchone()[0], 0)
            # System context is the designed pre-auth/operator path: sees both tenants.
            self.assertEqual(c.execute('SELECT count(*) FROM employees').fetchone()[0], 2)
            self.assertEqual(c.execute('SELECT count(*) FROM organizations').fetchone()[0], 2)

    def test_context_does_not_leak_across_transactions_or_pool(self):
        # Raw connection: transaction-local settings die at commit.
        with self.as_app(org=self.org_a, user=self.user_a) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM employees').fetchone()[0], 1)
            c.commit()
            c.execute('SET ROLE madar_app')
            self.assertEqual(c.execute('SELECT count(*) FROM employees').fetchone()[0], 0)
            c.rollback()
        # Application pool: a checkout without context sees nothing after a
        # previous checkout ran as tenant A and returned its connection.
        # The pooled login must itself be bound by RLS, so wrap the DSN
        # role through SET ROLE via a dedicated app login inheriting madar_app.
        with psycopg.connect(self.url, autocommit=True) as c:
            if not c.execute("SELECT 1 FROM pg_roles WHERE rolname='madar_rls_live_app'").fetchone():
                c.execute('CREATE ROLE madar_rls_live_app LOGIN NOSUPERUSER NOBYPASSRLS')
            c.execute('GRANT madar_app TO madar_rls_live_app')
        # Rebuild a postgresql:// URI (core.connect dispatches on scheme)
        # with only the login swapped; passwordless trust auth in CI/local.
        from urllib.parse import urlsplit, urlunsplit
        split = urlsplit(self.url)
        host = split.hostname or ''
        netloc = 'madar_rls_live_app@' + host
        if split.port:
            netloc += f':{split.port}'
        app_url = urlunsplit((split.scheme, netloc, split.path, split.query, ''))
        postgres.close_pools()
        try:
            with core.connect(app_url) as c:
                core.set_context(c, org=self.org_a, user=self.user_a)
                self.assertEqual(c.execute('SELECT count(*) FROM employees').fetchone()[0], 1)
            with core.connect(app_url) as c:
                self.assertEqual(c.execute('SELECT count(*) FROM employees').fetchone()[0], 0)
                core.set_context(c, org=self.org_b, user=self.user_b)
                self.assertEqual(
                    [r[0] for r in c.execute('SELECT id FROM employees')], [self.emp_b])
            with core.connect(app_url) as c:
                self.assertEqual(c.execute('SELECT count(*) FROM employees').fetchone()[0], 0)
        finally:
            postgres.close_pools()


if __name__ == '__main__':
    unittest.main()

"""Restricted runtime login: verify-only startup, no cold-start DDL.

Unit part always runs. Live part runs only when MADAR_TEST_OWNER_URL
points at a disposable PostgreSQL database (owner role); it migrates
externally, provisions a login inheriting madar_app, and proves the
runtime path works under NOBYPASSRLS while DDL and RLS bypass fail.
"""
import os
import secrets
import unittest
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).parent


class VerifyOnlyStartup(unittest.TestCase):
    def test_entrypoint_runs_no_ddl(self):
        src = (ROOT / 'api/index.py').read_text(encoding='utf-8')
        self.assertNotIn('_apply_additive_migration', src)
        self.assertNotIn('ALTER TABLE', src)
        self.assertNotIn('CREATE TABLE', src)
        self.assertNotIn('GRANT ', src)
        # Verify-only is forced, not a platform-env suggestion.
        self.assertIn("os.environ['MADAR_DB_AUTO_MIGRATE'] = '0'", src)

    def test_external_migration_and_login_script_exist(self):
        migrate = (ROOT / 'postgres_migrate.py').read_text(encoding='utf-8')
        self.assertIn('def apply_additive_migration(url):', migrate)
        self.assertIn('MIGRATION_DATABASE_URL', migrate)
        login = (ROOT / 'deploy/postgres-runtime-login.sql').read_text(
            encoding='utf-8')
        self.assertIn('GRANT madar_app TO lana_hr_runtime', login)
        self.assertIn('NOBYPASSRLS', login)
        self.assertIn("PASSWORD :'runtime_password'", login)


@unittest.skipUnless(os.environ.get('MADAR_TEST_OWNER_URL'),
                     'MADAR_TEST_OWNER_URL not set (disposable PG only)')
class LiveRuntimeLogin(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.owner_url = os.environ['MADAR_TEST_OWNER_URL']
        os.environ.pop('MADAR_DB_AUTO_MIGRATE', None)
        import postgres_migrate
        postgres_migrate.apply_additive_migration  # noqa: B018 - import check
        import postgres
        postgres.initialize(self.owner_url)
        postgres_migrate.apply_additive_migration(self.owner_url)
        password = secrets.token_urlsafe(24)
        from psycopg import sql
        with psycopg.connect(self.owner_url) as c:
            c.execute('DROP ROLE IF EXISTS lana_hr_runtime')
            c.execute(sql.SQL(
                'CREATE ROLE lana_hr_runtime LOGIN NOSUPERUSER '
                'NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS '
                'PASSWORD {}').format(sql.Literal(password)))
            c.execute('GRANT madar_app TO lana_hr_runtime')
            c.execute('REVOKE CREATE ON SCHEMA public FROM PUBLIC')
        parts = urlsplit(self.owner_url)
        netloc = f'lana_hr_runtime:{password}@{parts.hostname}'
        if parts.port:
            netloc += f':{parts.port}'
        self.runtime_url = urlunsplit(
            (parts.scheme, netloc, parts.path, parts.query, ''))

    def test_verify_schema_under_restricted_login(self):
        import postgres
        import migrations
        self.assertEqual(postgres.verify_schema(self.runtime_url),
                         migrations.CURRENT_VERSION)

    def test_runtime_cannot_ddl_or_bypass_rls(self):
        import psycopg
        with psycopg.connect(self.runtime_url) as c:
            # schema_migrations is system-only: invisible without the
            # system context, proving RLS binds this login.
            self.assertEqual(c.execute(
                'SELECT count(*) FROM schema_migrations').fetchone()[0], 0)
            c.execute("SELECT set_config('madar.system','1',true)")
            self.assertGreater(c.execute(
                'SELECT count(*) FROM schema_migrations').fetchone()[0], 0)
            c.rollback()
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                c.execute('CREATE TABLE runtime_ddl_probe(id int)')
            c.rollback()
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                c.execute('ALTER TABLE users ADD COLUMN probe int')
            c.rollback()

    def test_outdated_schema_fails_named(self):
        import psycopg
        import postgres
        import migrations
        with psycopg.connect(self.owner_url) as c:
            c.execute("SELECT set_config('madar.system','1',true)")
            c.execute('DELETE FROM schema_migrations WHERE version=%s',
                      (migrations.CURRENT_VERSION,))
        try:
            with self.assertRaises(postgres.SchemaNotReady) as ctx:
                postgres.verify_schema(self.runtime_url)
            self.assertIn('postgres_migrate.py', str(ctx.exception))
            self.assertIn(str(migrations.CURRENT_VERSION),
                          str(ctx.exception))
        finally:
            with psycopg.connect(self.owner_url) as c:
                c.execute("SELECT set_config('madar.system','1',true)")
                c.execute('INSERT INTO schema_migrations(version) '
                          'VALUES(%s) ON CONFLICT DO NOTHING',
                          (migrations.CURRENT_VERSION,))


if __name__ == '__main__':
    unittest.main()

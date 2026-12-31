"""Real PostgreSQL migration/recovery tests. Skipped without isolated test DSN."""
import os,tempfile,unittest,base64
from pathlib import Path
from unittest.mock import patch
import psycopg
from psycopg.conninfo import conninfo_to_dict
import core,postgres,migrate_database as migration,backup
from test_enterprise_security import keys
# Live cross-tenant RLS proof; imported so the CI postgres job, which runs
# this module explicitly, executes it without workflow changes.
from test_postgres_rls_live import PostgresRlsLiveTest  # noqa: F401

@unittest.skipUnless(os.environ.get('MADAR_TEST_PG_URL'),'isolated PostgreSQL not configured')
class PostgresMigrationTest(unittest.TestCase):
 def setUp(self):
  self.url=os.environ['MADAR_TEST_PG_URL']
  if not conninfo_to_dict(self.url).get('dbname','').endswith('_test'):self.skipTest('Disposable test database required')
  postgres.close_pools()
  with psycopg.connect(self.url,autocommit=True) as c:c.execute('DROP SCHEMA public CASCADE');c.execute('CREATE SCHEMA public')
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.db=self.root/'source.db';self.env=patch.dict(os.environ,keys());self.env.start();self.addCleanup(self.env.stop);self.addCleanup(postgres.close_pools)
  core.bootstrap(self.db,'admin','synthetic-password')
  with core.connect(self.db) as c:
   u=c.execute('SELECT * FROM users').fetchone();self.org=u['org'];self.e=core.add_employee(c,u,{'number':'S1','name':'Synthetic only','department':'HR','base':9999999999,'allowance':7,'balance':30})
   self.run=core.draft(c,u,{'period':'2026-11'})
 def test_import_exact_money_and_reject_nonempty_destination(self):
  proof=migration.import_sqlite(self.db,self.url);self.assertTrue(proof['verified'])
  with core.connect(self.url) as c:self.assertEqual(c.execute('SELECT net FROM payroll_lines').fetchone()[0],10000000006)
  with self.assertRaises(ValueError):migration.import_sqlite(self.db,self.url)
 def test_dry_run_keeps_destination_data_empty(self):
  migration.import_sqlite(self.db,self.url,dry_run=True)
  with core.connect(self.url) as c:self.assertEqual(c.execute('SELECT count(*) FROM users').fetchone()[0],0)
 def test_authenticated_encrypted_rollback_round_trip(self):
  migration.import_sqlite(self.db,self.url);encrypted=self.root/'rollback.enc';migration.export_encrypted(self.url,encrypted);restored=self.root/'restored.db';backup.encrypted_restore(encrypted,restored)
  with core.connect(self.db) as a,core.connect(restored) as b:
   for table in ('users','employees','payroll','payroll_lines','audit','audit_proofs'):
    self.assertEqual(migration.canonical(a.execute('SELECT * FROM '+table).fetchall()),migration.canonical(b.execute('SELECT * FROM '+table).fetchall()))
 def test_corrupt_source_rejected_before_import(self):
  import sqlite3
  with sqlite3.connect(self.db) as c:c.execute('INSERT INTO sessions VALUES(?,?,?,?)',('synthetic',999999,'csrf',1))
  with self.assertRaises(ValueError):migration.import_sqlite(self.db,self.url)
 def test_sql_failure_rolls_back_transaction(self):
  migration.import_sqlite(self.db,self.url)
  with self.assertRaises(core.Error):
   with core.connect(self.url) as c:c.execute('UPDATE employees SET base=1');raise core.Error('rollback')
  with core.connect(self.url) as c:self.assertEqual(c.execute('SELECT base FROM employees').fetchone()[0],9999999999)
 def test_import_rc53_metadata_keeps_new_schema_ready(self):
  with core.connect(self.db) as c:c.execute('DELETE FROM schema_migrations WHERE version>52')
  migration.import_sqlite(self.db,self.url)
  with patch.dict(os.environ,{'MADAR_DB_AUTO_MIGRATE':'0'}):core.initialize(self.url)
  with core.connect(self.url) as c:self.assertEqual(c.execute('SELECT max(version) FROM schema_migrations').fetchone()[0],60)
 def test_cold_pool_discovers_identity_columns(self):
  migration.import_sqlite(self.db,self.url);postgres.close_pools()
  with core.connect(self.url) as c:
   u=c.execute('SELECT * FROM users').fetchone();i=core.add_employee(c,u,{'number':'S2','name':'Synthetic new process','department':'HR','base':100});self.assertIsInstance(i,int);self.assertGreater(i,1)
 def test_closed_connection_is_discarded_and_pool_recovers(self):
  import sqlite3
  migration.import_sqlite(self.db,self.url);c=core.connect(self.url);c.raw.close()
  with self.assertRaises(sqlite3.OperationalError):c.execute('SELECT 1')
  c.close()
  with core.connect(self.url) as fresh:self.assertEqual(fresh.execute('SELECT 1').fetchone()[0],1)
 def test_runtime_role_cannot_modify_or_delete_audit(self):
  # Uses the real runtime role installed by postgres_rls.install (via the
  # migration), not a hand-granted substitute: audit/audit_proofs must be
  # append-only for madar_app despite the blanket table grant.
  migration.import_sqlite(self.db,self.url)
  with psycopg.connect(self.url,autocommit=True) as c:
   c.execute('SET ROLE madar_app')
   c.execute("SELECT set_config('madar.system','1',false)")
   for query in ("UPDATE audit SET event='changed'",'DELETE FROM audit','TRUNCATE audit',"UPDATE audit_proofs SET digest='x'",'DELETE FROM audit_proofs','TRUNCATE audit_proofs'):
    with self.assertRaises(psycopg.errors.InsufficientPrivilege,msg=query):c.execute(query)
   # Append still works for the runtime role.
   c.execute("INSERT INTO audit(org,actor,event,details) VALUES (%s,1,'test.append','{}')",(self.org,))

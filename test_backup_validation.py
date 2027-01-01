"""Synthetic restore safety and physical snapshot privacy regressions."""
import os, sqlite3, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from cryptography.fernet import Fernet
import backup, core, migrations, security

class BackupValidationTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.db=self.root/'source.db';self.dest=self.root/'copy.db'
        core.bootstrap(self.db,'operator','synthetic-password')
    def alter(self,sql):
        with sqlite3.connect(self.db) as c:c.executescript(sql)
    def reject(self):
        with self.assertRaises((ValueError,sqlite3.DatabaseError)):backup.copy_database(self.db,self.dest)
        self.assertFalse(self.dest.exists())
    def test_unrelated_valid_sqlite_is_rejected(self):
        self.db=self.root/'other.db';self.alter('CREATE TABLE unrelated(value TEXT);');self.reject()
    def test_old_free_pages_do_not_leak_deleted_session_material(self):
        marker='synthetic-deleted-session-marker-37';payload=marker*600
        with core.connect(self.db) as c:
            c.execute('PRAGMA secure_delete=OFF');u=c.execute('SELECT * FROM users').fetchone()
            security.opened(c,u,'old-token',payload,100,'operator','127.0.0.1');c.commit()
            c.execute('DELETE FROM security_sessions');c.execute('DELETE FROM sessions');c.commit()
            c.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        self.assertTrue(marker.encode() in self.db.read_bytes(), 'Fixture must contain deleted material')
        before=self.db.read_bytes();backup.copy_database(self.db,self.dest)
        self.assertFalse(marker.encode() in self.dest.read_bytes(), 'Snapshot leaked deleted session material');self.assertTrue(self.db.read_bytes()==before)
    def test_future_migration_rejected(self):
        self.alter(f'INSERT INTO schema_migrations(version) VALUES({migrations.CURRENT_VERSION+1});');self.reject()
    def test_empty_migration_metadata_rejected(self):
        self.alter('DELETE FROM schema_migrations;');self.reject()
    def test_legacy_foundation_without_migration_metadata_is_supported(self):
        legacy=self.root/'legacy.db'
        with sqlite3.connect(legacy) as c:c.executescript(core.SCHEMA)
        backup.copy_database(legacy,self.dest);core.initialize(self.dest)
        with core.connect(self.dest) as c:self.assertEqual(c.execute('SELECT max(version) FROM schema_migrations').fetchone()[0],migrations.CURRENT_VERSION)
    def test_missing_foundation_table_rejected(self):
        self.alter('PRAGMA foreign_keys=OFF; DROP TABLE audit;');self.reject()
    def test_missing_column_rejected(self):
        self.alter('ALTER TABLE audit RENAME COLUMN details TO old_details;');self.reject()
    def test_executable_trigger_rejected_before_session_cleanup(self):
        self.alter("CREATE TRIGGER change_history AFTER DELETE ON sessions BEGIN DELETE FROM audit; END;")
        self.reject()
        with core.connect(self.db) as c:self.assertTrue(c.execute("SELECT 1 FROM sqlite_master WHERE name='change_history'").fetchone())
    def test_foreign_key_violation_rejected(self):
        self.alter("PRAGMA foreign_keys=OFF; INSERT INTO sessions VALUES('orphan',99999,'csrf',99999);");self.reject()
    def test_existing_destination_and_symlink_are_untouched(self):
        self.dest.write_bytes(b'keep me')
        with self.assertRaises(FileExistsError):backup.copy_database(self.db,self.dest)
        self.assertEqual(self.dest.read_bytes(),b'keep me')
        link=self.root/'link.db';link.symlink_to(self.dest)
        with self.assertRaises(FileExistsError):backup.copy_database(self.db,link)
        self.assertTrue(link.is_symlink());self.assertEqual(self.dest.read_bytes(),b'keep me')
    def test_authenticated_but_incompatible_encrypted_database_rejected(self):
        key=Fernet.generate_key();bad=self.root/'bad.db'
        with sqlite3.connect(bad) as c:c.execute('CREATE TABLE unrelated(value TEXT)')
        enc=self.root/'bad.enc';enc.write_bytes(b'MADAR-BACKUP-1\n'+Fernet(key).encrypt(bad.read_bytes()))
        with patch.dict(os.environ,{'MADAR_BACKUP_KEY':key.decode()}):
            with self.assertRaises(ValueError):backup.encrypted_restore(enc,self.dest)
        self.assertFalse(self.dest.exists())
    def test_active_sessions_removed_but_history_and_source_preserved(self):
        with core.connect(self.db) as c:
            u=c.execute('SELECT * FROM users').fetchone();security.opened(c,u,'live-token','live-csrf-marker',100,'operator','127.0.0.1');security.failed(c,'operator','127.0.0.1',100)
            before=[tuple(x) for x in c.execute('SELECT * FROM audit')]
        backup.copy_database(self.db,self.dest)
        self.assertEqual(self.dest.stat().st_mode&0o777,0o600)
        with core.connect(self.dest) as c:
            for table in ('sessions','security_sessions','login_limits'):self.assertEqual(c.execute('SELECT count(*) FROM '+table).fetchone()[0],0)
            self.assertEqual([tuple(x) for x in c.execute('SELECT * FROM audit')],before)
        with core.connect(self.db) as c:self.assertEqual(c.execute('SELECT count(*) FROM sessions').fetchone()[0],1)
        self.assertNotIn(b'live-csrf-marker',self.dest.read_bytes())

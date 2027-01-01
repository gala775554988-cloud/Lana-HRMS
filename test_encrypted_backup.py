import os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from cryptography.fernet import Fernet, InvalidToken
import core, backup, security

class EncryptedBackupTest(unittest.TestCase):
    def test_restore_authentication_no_overwrite_and_history(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'MADAR_BACKUP_KEY':Fernet.generate_key().decode()}):
            root=Path(tmp);db=root/'source.db';enc=root/'backup.enc';restored=root/'restored.db'
            core.bootstrap(db,'operator','synthetic-password')
            with core.connect(db) as c:
                u=c.execute('SELECT * FROM users').fetchone()
                security.opened(c,u,'hashed-session','csrf',100,'operator','127.0.0.1')
            backup.encrypted_backup(db,enc)
            self.assertNotIn(b'SQLite format',enc.read_bytes());self.assertEqual(enc.stat().st_mode&0o777,0o600)
            backup.encrypted_restore(enc,restored)
            core.initialize(restored) # Migration after restore is repeatable.
            with core.connect(restored) as c:
                self.assertEqual(c.execute('SELECT count(*) FROM users').fetchone()[0],1)
                self.assertEqual(c.execute('SELECT count(*) FROM audit').fetchone()[0],1)
                self.assertEqual(c.execute('SELECT count(*) FROM sessions').fetchone()[0],0)
                self.assertEqual(c.execute('PRAGMA foreign_key_check').fetchall(),[])
            with self.assertRaises(FileExistsError):backup.encrypted_restore(enc,db)
            broken=root/'broken.enc';data=bytearray(enc.read_bytes());data[-10]^=1;broken.write_bytes(data)
            with self.assertRaises(InvalidToken):backup.encrypted_restore(broken,root/'must-not-exist.db')
            self.assertFalse((root/'must-not-exist.db').exists())
            with patch.dict(os.environ,{'MADAR_BACKUP_KEY':Fernet.generate_key().decode()}):
                with self.assertRaises(InvalidToken):backup.encrypted_restore(enc,root/'wrong-key.db')
    def test_missing_key_fails_before_output(self):
        with patch.dict(os.environ,{},clear=True):
            with self.assertRaises(ValueError):backup.encrypted_backup('missing','unused')

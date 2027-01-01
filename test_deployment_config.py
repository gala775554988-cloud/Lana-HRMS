import os, tempfile, unittest
from pathlib import Path
from cryptography.fernet import Fernet
import core, automation
from scripts.generate_deployment_env import generate

class DeploymentTest(unittest.TestCase):
    def test_separate_private_keys_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=generate(Path(tmp)/'deployment.env');self.assertEqual(path.stat().st_mode&0o777,0o600)
            data=dict(line.split('=',1) for line in path.read_text().splitlines() if line and not line.startswith('#'))
            keys=[data[k] for k in ('MADAR_BANK_KEY','MADAR_MFA_KEY','MADAR_BACKUP_KEY')]
            self.assertEqual(len(set(keys)),3)
            for key in keys:self.assertEqual(Fernet(key.encode()).decrypt(Fernet(key.encode()).encrypt(b'probe')),b'probe')
            before=path.read_bytes()
            with self.assertRaises(FileExistsError):generate(path)
            self.assertEqual(path.read_bytes(),before)
    def test_worker_singleton_and_exception_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'db'
            with automation.worker_lock(path):
                with self.assertRaises(core.Error):
                    with automation.worker_lock(path):pass
            with self.assertRaises(RuntimeError):
                with automation.worker_lock(path):raise RuntimeError('synthetic crash')
            with automation.worker_lock(path):pass
            self.assertEqual(Path(str(path)+'.automation.lock').stat().st_mode&0o777,0o600)

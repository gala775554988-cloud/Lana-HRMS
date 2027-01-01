"""RC57 hosting package guards: no secrets, dry-run gate, HTTPS posture."""
import json, os, unittest
from pathlib import Path
os.environ.setdefault('MADAR_MFA_ENFORCEMENT', 'off')
ROOT = Path(__file__).parent

def read(rel):
    return (ROOT / rel).read_text()

class Rc57DeploymentTest(unittest.TestCase):
    def test_provision_is_dry_run_and_secret_free(self):
        script = read('deploy/gcp/provision.sh')
        self.assertIn('--apply', script)
        self.assertIn('DRY-RUN', script)
        self.assertIn('REPLACE_ME', script)
        self.assertNotIn('gcloud iam service-accounts keys create', script)
        self.assertIn('--enable-point-in-time-recovery', script)
        self.assertIn('--require-ssl', script)
        self.assertIn('--public-access-prevention', script)
        self.assertIn('--versioning', script)

    def test_cloudrun_yaml_uses_secret_refs_only(self):
        for rel in ('deploy/gcp/cloudrun-app.yaml',
                    'deploy/gcp/cloudrun-worker.yaml',
                    'deploy/gcp/cloudrun-backup-job.yaml'):
            text = read(rel)
            self.assertIn('secretKeyRef', text, rel)
            self.assertNotIn('password=', text.lower(), rel)
            self.assertNotIn('postgresql://', text, rel)
        app = read('deploy/gcp/cloudrun-app.yaml')
        self.assertIn('MADAR_SECURE_COOKIE', app)
        self.assertIn('MADAR_RELEASE_APPROVAL_FILE', app)
        self.assertIn('/healthz', app)

    def test_lifecycle_json_valid(self):
        data = json.loads(read('deploy/gcp/lifecycle.json'))
        rules = data['lifecycle']['rule']
        self.assertTrue(all(r['condition']['matchesPrefix'] == ['scheduled/']
                            for r in rules))

    def test_prometheus_authorization_indented_under_job(self):
        lines = read('deploy/prometheus.yml').splitlines()
        auth = [l for l in lines if l.strip() == 'authorization:']
        self.assertEqual(len(auth), 1)
        self.assertTrue(auth[0].startswith('    authorization:'))

    def test_caddy_https_and_hsts(self):
        caddy = read('deploy/Caddyfile')
        self.assertIn('Strict-Transport-Security', caddy)
        self.assertIn('tls1.2 tls1.3', caddy)

    def test_image_tags_are_rc57(self):
        self.assertNotIn(':rc54', read('compose.yaml'))
        self.assertNotIn(':rc54', read('deploy/compose.enterprise.yaml'))
        self.assertIn('MADAR_IMAGE_TAG=rc57', read('.env.example'))

    def test_env_example_has_no_secret_values(self):
        text = read('deploy/gcp/env.example')
        self.assertIn('REPLACE_ME', text)
        for line in text.splitlines():
            if 'KEY=' in line or 'PASSWORD' in line:
                self.fail('secret-looking assignment in env.example: ' + line)

if __name__ == '__main__':
    unittest.main()

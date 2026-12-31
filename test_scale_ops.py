"""Scale/ops track: Sentry-optional observability, health, backup verify,
load-test safety rails. Synthetic local data only; no network egress
(SENTRY_DSN is never set to a real host here)."""
import http.client
import importlib.util
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

os.environ.pop("SENTRY_DSN", None)
os.environ.setdefault("MADAR_MFA_ENFORCEMENT", "off")

import backup
import core
import observability
import server

ROOT = Path(__file__).parent


def load_script():
    spec = importlib.util.spec_from_file_location(
        "load_test", ROOT / "scripts" / "load_test.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SentryOptionalTests(unittest.TestCase):
    def test_off_by_default_no_egress(self):
        self.assertFalse(observability.sentry_configured())
        try:
            raise ValueError("identity 1234567890 must never leave")
        except ValueError as exc:
            entry = observability.capture_exception(exc, "api")
        self.assertEqual(entry["type"], "ValueError")
        self.assertNotIn("1234567890", json.dumps(entry))
        self.assertNotIn("must never leave", json.dumps(entry))

    def test_dsn_parsing_rejects_unsafe(self):
        parse = observability._parse_dsn
        self.assertIsNone(parse(""))
        self.assertIsNone(parse("http://abcdef123456@o1.ingest.sentry.io/42"))
        self.assertIsNone(parse("https://abcdef123456@o1.ingest.sentry.io/notnum"))
        self.assertIsNone(parse("https://abcdef123456@o1.ingest.sentry.io/42?x=1"))
        url, key = parse("https://abcdef123456@o1.ingest.sentry.io/42")
        self.assertEqual(url, "https://o1.ingest.sentry.io/api/42/envelope/")
        self.assertEqual(key, "abcdef123456")

    def test_envelope_is_scrubbed(self):
        try:
            raise RuntimeError("secret message with sql SELECT * FROM users")
        except RuntimeError as exc:
            entry = observability.capture_exception(exc, "db", send=False)
        envelope = observability._envelope(
            entry, "https://abcdef123456@o1.ingest.sentry.io/42").decode()
        self.assertNotIn("secret message", envelope)
        self.assertNotIn("SELECT", envelope)
        self.assertNotIn(str(ROOT), envelope)  # no absolute paths
        lines = envelope.strip().split("\n")
        self.assertEqual(len(lines), 3)
        event = json.loads(lines[2])
        self.assertEqual(event["exception"]["values"][0]["type"], "RuntimeError")

    def test_dedupe_and_rate_limit(self):
        entry = {"ts": "2026-01-01T00:00:00+00:00", "type": "X", "group": "api",
                 "frames": [], "fingerprint": "dedupe-test-fp"}
        env = {"SENTRY_DSN": "https://abcdef123456@o1.ingest.sentry.io/42"}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(observability, "_send_sentry") as send:
            self.assertTrue(observability._maybe_send_sentry(entry))
            self.assertFalse(observability._maybe_send_sentry(entry))  # dedupe
        # Exactly one send attempt (in its daemon thread) for two captures.
        for _ in range(50):
            if send.call_count:
                break
            threading.Event().wait(0.02)
        self.assertEqual(send.call_count, 1)


class HealthTests(unittest.TestCase):
    def test_snapshot_ready_and_secret_free(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "db")
            core.initialize(db)
            snap = observability.health_snapshot(db)
            self.assertEqual(snap["status"], "ready")
            self.assertEqual(snap["database"], "ok")
            self.assertEqual(snap["schema"], "ok")
            self.assertEqual(snap["schema_version"], snap["schema_expected"])
            self.assertIsNone(snap["backup_last_success_age_hours"])
            self.assertNotIn(tmp, json.dumps(snap))

    def test_snapshot_unavailable(self):
        snap = observability.health_snapshot("/nonexistent-dir-xyz/db")
        self.assertEqual(snap["status"], "unavailable")
        self.assertEqual(snap["database"], "unavailable")

    def test_http_healthz_is_liveness_readyz_is_readiness(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = server.DB
            server.DB = str(Path(tmp) / "missing" / "db")
            httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                def get(path):
                    conn = http.client.HTTPConnection(
                        "127.0.0.1", httpd.server_port, timeout=5)
                    conn.request("GET", path)
                    r = conn.getresponse()
                    return r.status, json.loads(r.read())
                self.assertEqual(get("/healthz"), (200, {"status": "ok"}))
                status, body = get("/readyz")
                self.assertEqual(status, 503)
                self.assertEqual(body["database"], "unavailable")
                core.initialize(str(Path(tmp) / "db"))
                server.DB = str(Path(tmp) / "db")
                status, body = get("/health")
                self.assertEqual(status, 200)
                self.assertEqual(body["status"], "ready")
                self.assertIn("uptime_seconds", body)
                self.assertIn("time", body)
            finally:
                httpd.shutdown()
                httpd.server_close()
                server.DB = old


class BackupVerifyTests(unittest.TestCase):
    def test_encrypted_roundtrip_and_verify(self):
        from cryptography.fernet import Fernet
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "src.db")
            core.initialize(db)
            core.bootstrap(db, "operator", "synthetic-password-1")
            with core.connect(db) as c:
                org = c.execute("SELECT org FROM users").fetchone()[0]
                c.execute(
                    "INSERT INTO employees(org,number,name,department,base,"
                    "allowance) VALUES (?,?,?,?,?,0)",
                    (org, "SYN-1", "اصطناعي", "قسم", 1000))
                c.commit()
            env = {"MADAR_BACKUP_KEY": Fernet.generate_key().decode()}
            with mock.patch.dict(os.environ, env):
                enc = Path(tmp) / "backup.enc"
                backup.encrypted_backup(db, enc)
                evidence = backup.verify_encrypted(enc)
                self.assertEqual(evidence["rows"]["employees"], 1)
                self.assertEqual(evidence["session_rows"], 0)
                self.assertIsNotNone(evidence["schema_version"])
                restored = Path(tmp) / "restored.db"
                backup.encrypted_restore(enc, restored)
                self.assertEqual(
                    backup.inspect_database(restored)["rows"]["users"], 1)
                with self.assertRaises(Exception):
                    backup.encrypted_restore(enc, restored)  # never overwrite


class LoadTestRailTests(unittest.TestCase):
    def test_percentile(self):
        module = load_script()
        values = [i / 1000 for i in range(1, 101)]
        self.assertEqual(module.percentile(values, 50), 50.0)
        self.assertEqual(module.percentile(values, 95), 95.0)
        self.assertIsNone(module.percentile([], 95))


if __name__ == "__main__":
    unittest.main()

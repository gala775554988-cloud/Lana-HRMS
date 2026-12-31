"""Scale services track (items 6/7/9/10/12/18): synthetic data, no network.

Covers server-side photo sanitizing (EXIF strip, dimension caps, WebP),
CDN cache policy, bounded in-request queue draining, transient-only retry
with a stable idempotency key, graceful degradation when a provider is
down, and retention that never touches audit/payroll/backup records.
"""
import base64
import datetime as dt
import json
import os
import struct
import tempfile
import time
import unittest
import urllib.error
import zlib
from pathlib import Path
from unittest.mock import patch

import backup_jobs
import core
import egress_guard
import integration_hub
import notify_channels
import scale_services
import static_assets
from test_employee_details import payload as employee_payload
from test_enterprise_security import keys


def jpeg(width=100, height=80, exif=True):
    def segment(marker, content):
        return b'\xff' + bytes([marker]) + struct.pack(
            '>H', len(content) + 2) + content
    parts = [b'\xff\xd8', segment(0xE0, b'JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00')]
    if exif:
        parts.append(segment(0xE1, b'Exif\x00\x00' + b'GPSDATA' * 4))
        parts.append(segment(0xE1, b'http://ns.adobe.com/xap/1.0/\x00<x/>'))
        parts.append(segment(0xFE, b'a comment'))
    sof = struct.pack('>BHHB', 8, height, width, 3) + b'\x01\x22\x00\x02\x11\x01\x03\x11\x01'
    parts.append(segment(0xC0, sof))
    parts.append(segment(0xDA, b'\x03\x01\x00\x02\x11\x03\x11\x00\x3f\x00'))
    parts.append(b'\x11\x22\xff\x00\x33' + b'\xff\xd9')
    return b''.join(parts)


def png(width=2, height=2, metadata=True):
    def chunk(kind, content):
        return (struct.pack('>I', len(content)) + kind + content
                + struct.pack('>I', zlib.crc32(kind + content) & 0xFFFFFFFF))
    ihdr = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    raw = b''.join(b'\x00' + b'\x10\x20\x30' * width for _ in range(height))
    parts = [b'\x89PNG\r\n\x1a\n', chunk(b'IHDR', ihdr)]
    if metadata:
        parts.append(chunk(b'tEXt', b'Comment\x00secret-location'))
        parts.append(chunk(b'eXIf', b'II*\x00gps'))
    parts.append(chunk(b'IDAT', zlib.compress(raw, 0)))  # stored: recompress wins
    parts.append(chunk(b'IEND', b''))
    return b''.join(parts)


def webp(width=64, height=48, exif=True):
    def chunk(kind, content):
        return (kind + struct.pack('<I', len(content)) + content
                + (b'\x00' if len(content) & 1 else b''))
    vp8x = bytes([0x0C, 0, 0, 0]) + (width - 1).to_bytes(3, 'little') \
        + (height - 1).to_bytes(3, 'little')
    body = chunk(b'VP8X', vp8x) + chunk(b'VP8L', b'\x2f' + b'\x00' * 8)
    if exif:
        body += chunk(b'EXIF', b'II*\x00gpsdata')
        body += chunk(b'XMP ', b'<x/>')
    return b'RIFF' + struct.pack('<I', 4 + len(body)) + b'WEBP' + body


class PhotoSanitizeTest(unittest.TestCase):
    def test_jpeg_exif_xmp_comment_stripped_jfif_kept(self):
        clean = scale_services.sanitize_photo('jpeg', jpeg())
        self.assertNotIn(b'Exif', clean)
        self.assertNotIn(b'GPSDATA', clean)
        self.assertNotIn(b'xap', clean)
        self.assertNotIn(b'a comment', clean)
        self.assertIn(b'JFIF', clean)
        self.assertTrue(clean.endswith(b'\xff\xd9'))
        self.assertLess(len(clean), len(jpeg()))

    def test_dimension_and_pixel_caps_all_formats(self):
        for kind, raw in (('jpeg', jpeg(2000, 10)), ('png', png(2000, 2)),
                          ('webp', webp(2000, 10)), ('jpeg', jpeg(1024, 1024))):
            with self.subTest(kind=kind):
                if kind == 'jpeg' and raw == jpeg(1024, 1024):
                    scale_services.sanitize_photo(kind, raw)  # at cap: allowed
                else:
                    with self.assertRaises(ValueError):
                        scale_services.sanitize_photo(kind, raw)

    def test_png_metadata_stripped_and_idat_recompressed(self):
        clean = scale_services.sanitize_photo('png', png(64, 64))
        self.assertNotIn(b'secret-location', clean)
        self.assertNotIn(b'eXIf', clean)
        self.assertLess(len(clean), len(png(64, 64)))
        # Still a structurally valid PNG our own sanitizer accepts.
        self.assertEqual(scale_services.sanitize_photo('png', clean), clean)

    def test_webp_exif_xmp_stripped_flags_cleared(self):
        clean = scale_services.sanitize_photo('webp', webp())
        self.assertNotIn(b'EXIF', clean)
        self.assertNotIn(b'gpsdata', clean)
        self.assertEqual(clean[20] & 0x0C, 0)
        self.assertEqual(struct.unpack('<I', clean[4:8])[0] + 8, len(clean))

    def test_rejects_garbage_oversize_and_wrong_kind(self):
        for kind, raw in (('jpeg', b'hello'), ('png', jpeg()),
                          ('webp', png()), ('gif', jpeg()),
                          ('jpeg', jpeg() + b'x' * 400_000)):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                scale_services.sanitize_photo(kind, raw)


class CachePolicyTest(unittest.TestCase):
    def test_fingerprinted_and_fonts_immutable(self):
        for path in ('/static/app.9f2ac41bd3.js', '/static/app-9f2ac41b.css',
                     '/static/fonts/ibm.woff2'):
            self.assertEqual(static_assets.cache_control(path),
                             'public, max-age=31536000, immutable')

    def test_unfingerprinted_revalidates_private_never_cached(self):
        self.assertEqual(static_assets.cache_control('/static/app.js'), 'no-cache')
        self.assertEqual(static_assets.cache_control('/sw.js'), 'no-cache')
        for path in ('/api/documents/download/3', '/api/ui/logo',
                     '/api/flex-attachments/download/1', '/'):
            self.assertEqual(static_assets.cache_control(path), 'no-store')


class RetryTest(unittest.TestCase):
    def test_transient_only_with_backoff(self):
        calls, sleeps = [], []

        def flaky():
            calls.append(1)
            if len(calls) < 3:
                raise TimeoutError('slow')
            return 'ok'

        self.assertEqual(egress_guard.retry(
            flaky, sleep=sleeps.append, rand=lambda a, b: 0), 'ok')
        self.assertEqual(sleeps, [0.5, 1.0])

    def test_permanent_errors_never_retried(self):
        for exc in (ValueError('rejected'),
                    egress_guard.EgressError('destination resolves to a '
                                             'non-public address'),
                    urllib.error.HTTPError('https://x.invalid', 400, 'bad',
                                           {}, None),
                    urllib.error.HTTPError('https://x.invalid', 403, 'no',
                                           {}, None)):
            calls = []

            def fail(exc=exc):
                calls.append(1)
                raise exc

            with self.subTest(exc=type(exc).__name__):
                with self.assertRaises(type(exc)):
                    egress_guard.retry(fail, sleep=lambda s: None)
                self.assertEqual(len(calls), 1)

    def test_transient_status_and_retry_after_cap(self):
        for status in (408, 425, 429, 500, 503):
            self.assertTrue(egress_guard.is_transient_status(status))
        for status in (200, 301, 400, 401, 404, 422):
            self.assertFalse(egress_guard.is_transient_status(status))
        sleeps = []
        calls = []

        def limited():
            calls.append(1)
            if len(calls) == 1:
                raise urllib.error.HTTPError(
                    'https://x.invalid', 429, 'slow down',
                    {'Retry-After': '3600'}, None)
            return 'ok'

        egress_guard.retry(limited, sleep=sleeps.append, rand=lambda a, b: 0)
        self.assertEqual(sleeps, [4.0])  # Retry-After honoured but capped


class ScaleDbTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'db'
        env = {**keys(), 'SYNTHETIC_WEBHOOK_KEY': 'synthetic-key-length-32-chars!!!',
               'MADAR_INTEGRATION_CLIENTS': json.dumps({'device': {
                   'org': 1, 'enabled': True,
                   'secret_env': 'SYNTHETIC_WEBHOOK_KEY',
                   'inbound_kinds': [], 'outbound_kinds': ['test.synthetic'],
                   'export_approved': True,
                   'url': 'https://receiver.example.invalid/events',
                   'allowed_hosts': ['receiver.example.invalid']}})}
        self.patch = patch.dict(os.environ, env)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        core.bootstrap(self.path, 'admin', 'synthetic-password')
        self.c = core.connect(self.path)
        self.addCleanup(self.c.close)
        self.admin = dict(self.c.execute(
            "SELECT * FROM users WHERE username='admin'").fetchone())
        uid = self.c.execute(
            "INSERT INTO users(org,username,password,role) VALUES (?,?,?,'hr')",
            (self.admin['org'], 'hr1', self.admin['password'])).lastrowid
        self.hr = dict(self.c.execute(
            'SELECT * FROM users WHERE id=?', (uid,)).fetchone())
        self.c.commit()

    def queue_notify(self, count):
        notify_channels.configure(self.c, self.admin,
                                  {'channel': 'email', 'enabled': True})
        return [notify_channels.queue(self.c, self.hr, {
            'channel': 'email', 'recipient': f'emp{i}@example.com',
            'template_code': 'approval_pending', 'values': {'name': 'موظف'}})
            for i in range(count)]

    # Item 6 through the real employee path.
    def test_employee_photo_stored_without_exif_and_webp_accepted(self):
        import employee_details
        photo = 'data:image/jpeg;base64,' + base64.b64encode(jpeg()).decode()
        made = employee_details.create(
            self.c, self.admin, employee_payload(photo=photo))
        self.c.commit()
        stored = employee_details.read(
            self.c, self.admin, {'id': made['id']})['details']['photo']
        self.assertNotIn(b'Exif', base64.b64decode(stored.split(',', 1)[1]))
        webp_photo = 'data:image/webp;base64,' + base64.b64encode(webp()).decode()
        employee_details.update(self.c, self.admin, employee_payload(
            id=made['id'], identity_number='', photo=webp_photo))
        self.c.commit()
        stored = employee_details.read(
            self.c, self.admin, {'id': made['id']})['details']['photo']
        self.assertTrue(stored.startswith('data:image/webp;base64,'))
        self.assertNotIn(b'gpsdata', base64.b64decode(stored.split(',', 1)[1]))
        with self.assertRaises(core.Error):  # oversize dimensions rejected
            employee_details.update(self.c, self.admin, employee_payload(
                id=made['id'], identity_number='',
                photo='data:image/jpeg;base64,'
                      + base64.b64encode(jpeg(4000, 10)).decode()))

    # Items 9+12: small batch, provider down -> queued, system unaffected.
    def test_notify_batch_bounded_and_provider_down_degrades(self):
        self.queue_notify(5)
        result = notify_channels.process(self.c, self.hr, {'batch': 2})
        self.assertEqual(result, {'sent': 2, 'failed': 0})
        self.assertEqual(self.c.execute(
            "SELECT count(*) FROM notify_outbox WHERE status='queued'"
        ).fetchone()[0], 3)

        def down(message):
            raise RuntimeError('provider secret https://key.example.invalid')

        result = notify_channels.process(self.c, self.hr, provider=down)
        self.assertEqual(result, {'sent': 0, 'failed': 3})
        rows = self.c.execute(
            "SELECT status,last_error FROM notify_outbox WHERE attempts=1 AND status='queued'"
        ).fetchall()
        self.assertTrue(all(r['status'] == 'queued' for r in rows))
        self.assertTrue(all(r['last_error'] == 'RuntimeError' for r in rows))
        # The rest of the system keeps working while the provider is down.
        self.assertEqual(scale_services.queue_summary(
            self.c, self.admin['org'])['notify_queued'], 3)
        self.queue_notify(1)

    def test_drain_queues_isolates_failures(self):
        self.queue_notify(2)

        def down(message):
            raise ConnectionError('down')

        result = scale_services.drain_queues(
            self.c, self.hr, notify_provider=down,
            include_integrations=True, integration_batch=2)
        self.assertEqual(result['notify'], {'status': 'ok', 'sent': 0,
                                            'failed': 2})
        self.assertEqual(result['integrations'],
                         {'status': 'ok', 'delivered': 0})

    # Items 10+12: retry inside send, stable key, queue stays pending.
    def test_integration_retry_same_idempotency_key_then_pending(self):
        event = integration_hub.enqueue(
            self.c, self.admin, {'client': 'device', 'kind': 'test.synthetic',
                                 'data': {'synthetic': True}})
        self.c.commit()
        seen = []

        class Response:
            status = 503
            headers = {}
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def fake_open(request, timeout=5, redirect_handler=None):
            seen.append((request.headers.get('Idempotency-key'),
                         request.headers.get('X-madar-signature'),
                         request.data))
            return Response()

        with patch('egress_guard.open_https', side_effect=fake_open), \
                patch('egress_guard._time.sleep', lambda s: None):
            self.assertEqual(integration_hub.deliver(self.c, batch=5), 0)
        self.assertEqual(len(seen), 3)                 # bounded retries
        self.assertEqual(len({key for key, _, _ in seen}), 1)   # same event
        self.assertEqual(len({sig for _, sig, _ in seen}), 1)
        self.assertEqual(len({body for _, _, body in seen}), 1)
        row = self.c.execute(
            'SELECT status,attempts,last_error,next_at FROM '
            'integration_events WHERE id=?', (event,)).fetchone()
        self.assertEqual((row['status'], row['attempts']), ('pending', 1))
        self.assertGreater(row['next_at'], int(time.time()))  # queue backoff
        # Enqueueing still works while the receiver is down.
        integration_hub.enqueue(
            self.c, self.admin, {'client': 'device', 'kind': 'test.synthetic'})

    def test_integration_permanent_rejection_not_retried(self):
        integration_hub.enqueue(
            self.c, self.admin, {'client': 'device', 'kind': 'test.synthetic'})
        calls = []

        class Response:
            status = 400
            headers = {}
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def fake_open(request, timeout=5, redirect_handler=None):
            calls.append(1)
            return Response()

        with patch('egress_guard.open_https', side_effect=fake_open):
            self.assertEqual(integration_hub.deliver(self.c), 0)
        self.assertEqual(len(calls), 1)

    # Item 18: retention bounds + protected tables untouched.
    def test_retention_cleanup_bounded_and_protected(self):
        now = int(time.time())
        old = dt.datetime.fromtimestamp(
            now - 200 * 86400, dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
        recent = dt.datetime.fromtimestamp(
            now - 86400, dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
        org, uid = self.admin['org'], self.admin['id']
        for i in range(3):
            self.c.execute(
                'INSERT INTO mutation_idempotency VALUES (?,?,?,?,?,?,?)',
                (org, uid, '/api/x', f'old-key-{i}', 'h', '{}', old))
        self.c.execute('INSERT INTO mutation_idempotency VALUES (?,?,?,?,?,?,?)',
                       (org, uid, '/api/x', 'new-key-1', 'h', '{}', recent))
        self.c.execute('INSERT INTO sessions VALUES (?,?,?,?)',
                       ('expired-token', uid, 'csrf', now - 10))
        self.c.execute('INSERT INTO sessions VALUES (?,?,?,?)',
                       ('live-token', uid, 'csrf', now + 3600))
        self.c.execute('INSERT INTO login_limits VALUES (?,?,?)',
                       ('old-bucket', 3, now - 10))
        self.c.execute(
            "INSERT INTO notify_outbox(org,channel,recipient,template_code,"
            "body,status,created_by,at) VALUES (?,?,?,?,?,?,?,?)",
            (org, 'email', 'a@example.com', 'x', 'body', 'sent_local', uid, old))
        self.c.execute(
            "INSERT INTO notify_outbox(org,channel,recipient,template_code,"
            "body,status,created_by,at) VALUES (?,?,?,?,?,?,?,?)",
            (org, 'email', 'a@example.com', 'x', 'body', 'queued', uid, old))
        self.c.execute(
            "INSERT INTO integration_events(org,client,event_id,direction,"
            "kind,payload,digest,status,created) VALUES (?,?,?,?,?,?,?,?,?)",
            (org, 'device', 'old-out', 'out', 'k', b'x', 'd', 'delivered', old))
        self.c.execute(
            "INSERT INTO integration_events(org,client,event_id,direction,"
            "kind,payload,digest,status,created) VALUES (?,?,?,?,?,?,?,?,?)",
            (org, 'device', 'old-in', 'in', 'k', b'x', 'd', 'pending', old))
        self.c.execute(
            "INSERT INTO backup_runs(org,tier,period,status,started) "
            "VALUES (?,?,?,?,?)", (org, 'daily', '2020-01-01', 'succeeded', old))
        audit_before = self.c.execute('SELECT count(*) FROM audit').fetchone()[0]
        self.c.commit()

        dry = scale_services.retention_cleanup(self.c, now=now, dry_run=True)
        self.assertEqual(dry['mutation_idempotency'], 3)
        counts = scale_services.retention_cleanup(self.c, now=now, batch=2)
        self.assertEqual(counts['mutation_idempotency'], 2)  # batch cap
        counts = scale_services.retention_cleanup(self.c, now=now, batch=2)
        self.assertEqual(counts['mutation_idempotency'], 1)
        self.assertEqual(counts['sessions'], 0)  # already cleaned first call
        remaining = {r[0] for r in self.c.execute(
            'SELECT idem_key FROM mutation_idempotency')}
        self.assertEqual(remaining, {'new-key-1'})
        self.assertEqual({r[0] for r in self.c.execute(
            'SELECT token FROM sessions')}, {'live-token'})
        self.assertEqual(self.c.execute(
            "SELECT count(*) FROM notify_outbox WHERE status='queued'"
        ).fetchone()[0], 1)
        self.assertEqual({r[0] for r in self.c.execute(
            'SELECT event_id FROM integration_events')}, {'old-in'})
        self.assertEqual(self.c.execute(
            'SELECT count(*) FROM backup_runs').fetchone()[0], 1)
        self.assertEqual(self.c.execute(
            'SELECT count(*) FROM audit').fetchone()[0], audit_before)

    def test_backup_stale_running_marked_not_rerun(self):
        org = self.admin['org']
        old = (dt.datetime.now(dt.timezone.utc)
               - dt.timedelta(hours=30)).strftime('%Y-%m-%d %H:%M:%S')
        fresh = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
        self.c.execute(
            "INSERT INTO backup_runs(org,tier,period,status,started) "
            "VALUES (?,?,?,?,?)", (org, 'daily', '2026-12-20', 'running', old))
        self.c.execute(
            "INSERT INTO backup_runs(org,tier,period,status,started) "
            "VALUES (?,?,?,?,?)", (org, 'weekly', '2026-W52', 'running', fresh))
        self.assertEqual(backup_jobs.stale_running(self.c), 1)
        rows = {r['tier']: (r['status'], r['error_code']) for r in self.c.execute(
            'SELECT tier,status,error_code FROM backup_runs')}
        self.assertEqual(rows['daily'], ('failed', 'StaleRunning'))
        self.assertEqual(rows['weekly'], ('running', None))
        self.assertEqual(backup_jobs.stale_running(self.c), 0)  # idempotent


if __name__ == '__main__':
    unittest.main()

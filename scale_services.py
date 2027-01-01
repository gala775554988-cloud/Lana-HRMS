"""Scale-review services track (items 6/9/12/18): no new external service.

Three bounded, dependency-free helpers shared by the allowed modules:

* ``sanitize_photo`` -- server-side image validation for employee photos.
  The browser already resizes/re-encodes (canvas, max 512px), which drops
  EXIF; the server must not trust that.  Without Pillow (not in production
  requirements; adding its native wheel for this alone is not justified --
  see the track report) we still enforce byte/dimension/pixel caps, strip
  metadata segments/chunks (JPEG APPn/COM incl. EXIF+XMP, PNG text/eXIf,
  WebP EXIF/XMP) and losslessly recompress PNG IDAT with zlib.  Server-side
  WebP *re-encoding*/resizing remains an owner decision (needs Pillow or a
  client-only guarantee); WebP uploads are validated and metadata-stripped.
  The company logo path (``ui_workspace.png_logo``, not touched here)
  already does the equivalent for PNG logos: <=1024x1024, <=1MiB, every
  ancillary chunk dropped.
* ``drain_queues`` -- in-request, small-batch draining of the existing
  durable queues.  There is no Vercel background worker; an external worker
  (cron/queue service) is an owner decision, so each request may only do a
  strictly bounded slice and a failing queue never breaks the request or
  the other queues (graceful degradation, item 12).
* ``retention_cleanup`` -- bounded deletion of expired/terminal operational
  rows only.  Audit, payroll, employee and backup-run records are never
  touched.  Scheduling it (startup/occasional request/operator cron) is an
  owner/parent wiring decision; this function is safe to call repeatedly.

All functions are synthetic-data friendly and perform no network I/O.
"""
import datetime as dt
import struct
import time
import zlib

# --- Item 6: image caps (frontend sends <=512px; headroom for direct API) ---
MAX_PHOTO_BYTES = 320_000
MAX_PHOTO_DIMENSION = 1024
MAX_PHOTO_PIXELS = 1024 * 1024


def _check_dimensions(width, height):
    if not (1 <= width <= MAX_PHOTO_DIMENSION
            and 1 <= height <= MAX_PHOTO_DIMENSION
            and width * height <= MAX_PHOTO_PIXELS):
        raise ValueError('image dimensions exceed limit')
    return width, height


def _sanitize_jpeg(raw):
    if not raw.startswith(b'\xff\xd8') or not raw.endswith(b'\xff\xd9'):
        raise ValueError('invalid jpeg')
    out = bytearray(b'\xff\xd8')
    pos, seen_sof = 2, False
    while pos < len(raw):
        if raw[pos] != 0xFF:
            raise ValueError('invalid jpeg marker')
        marker = raw[pos + 1] if pos + 1 < len(raw) else 0
        while marker == 0xFF:  # padding bytes before a marker
            pos += 1
            marker = raw[pos + 1] if pos + 1 < len(raw) else 0
        if marker == 0xD9:  # EOI
            out += b'\xff\xd9'
            return bytes(out)
        if marker == 0xDA:  # SOS: entropy-coded data follows verbatim to EOI
            if not seen_sof:
                raise ValueError('jpeg frame before scan missing')
            out += raw[pos:]
            return bytes(out)
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:  # standalone, no length
            out += raw[pos:pos + 2]
            pos += 2
            continue
        if pos + 4 > len(raw):
            raise ValueError('truncated jpeg segment')
        length = struct.unpack('>H', raw[pos + 2:pos + 4])[0]
        if length < 2 or pos + 2 + length > len(raw):
            # Malformed segment: reject.  Returning raw bytes here let
            # embedded APPn/COM payloads survive metadata stripping.
            raise ValueError('malformed jpeg segment')
        segment = raw[pos:pos + 2 + length]
        if marker in (0xC0, 0xC1, 0xC2):  # SOF0/1/2 carry the dimensions
            if length < 7:
                raise ValueError('invalid jpeg frame header')
            height, width = struct.unpack('>HH', segment[5:9])
            _check_dimensions(width, height)
            if seen_sof:
                raise ValueError('duplicate jpeg frame header')
            seen_sof = True
        # Drop every APPn except APP0 (JFIF) and comment segments: APP1 is
        # EXIF/XMP, APP2 ICC, APP13 Photoshop IRB, APP14 Adobe, etc.
        if not (0xE1 <= marker <= 0xEF or marker == 0xFE):
            out += segment
        pos += 2 + length
    raise ValueError('jpeg missing end marker')


_PNG_KEEP = {b'IHDR', b'PLTE', b'tRNS', b'IDAT', b'IEND', b'gAMA',
             b'cHRM', b'sRGB', b'iCCP'}


def _png_chunk(kind, content):
    return (struct.pack('>I', len(content)) + kind + content
            + struct.pack('>I', zlib.crc32(kind + content) & 0xFFFFFFFF))


def _sanitize_png(raw):
    if not raw.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('invalid png')
    pos, kept, idat, dimensions, ended = 8, [], [], None, False
    while pos < len(raw):
        if pos + 12 > len(raw):
            raise ValueError('truncated png chunk')
        size = struct.unpack('>I', raw[pos:pos + 4])[0]
        kind = raw[pos + 4:pos + 8]
        if size > MAX_PHOTO_BYTES or pos + 12 + size > len(raw):
            raise ValueError('invalid png chunk size')
        content = raw[pos + 8:pos + 8 + size]
        crc = struct.unpack('>I', raw[pos + 8 + size:pos + 12 + size])[0]
        if zlib.crc32(kind + content) & 0xFFFFFFFF != crc:
            raise ValueError('invalid png crc')
        if kind == b'IHDR':
            if dimensions or pos != 8 or size != 13:
                raise ValueError('invalid png header')
            width, height = struct.unpack('>II', content[:8])
            dimensions = _check_dimensions(width, height)
            kept.append((kind, content))
        elif kind == b'IDAT':
            if not dimensions:
                raise ValueError('png data before header')
            idat.append(content)
        elif kind == b'IEND':
            if size or pos + 12 != len(raw):
                raise ValueError('invalid png end')
            ended = True
        elif kind in _PNG_KEEP:
            kept.append((kind, content))
        # Unknown/ancillary chunks are dropped (allowlist, like logo).
        pos += 12 + size
    if not dimensions or not ended or not idat:
        raise ValueError('incomplete png')
    # Lossless recompression with the stdlib only; keep whichever is smaller.
    # The decompression cap (8MiB) bounds zip-bomb style IDAT payloads well
    # above any 1024x1024 RGBA frame (4MiB + filter bytes).
    try:
        inflater = zlib.decompressobj()
        plain = inflater.decompress(b''.join(idat), 8 * 1024 * 1024 + 1)
    except zlib.error:
        raise ValueError('invalid png compression')
    if len(plain) > 8 * 1024 * 1024 or not inflater.eof:
        raise ValueError('png pixel data too large or truncated')
    recompressed = zlib.compress(plain, 9)
    idat_chunks = ([(b'IDAT', recompressed)]
                   if len(recompressed) < sum(len(c) for c in idat)
                   else [(b'IDAT', c) for c in idat])
    # IDAT must stay after PLTE/tRNS and before IEND: rebuild in that order.
    head = [(k, c) for k, c in kept if k != b'IEND']
    return (b'\x89PNG\r\n\x1a\n'
            + b''.join(_png_chunk(k, c) for k, c in head + idat_chunks)
            + _png_chunk(b'IEND', b''))


def _webp_dimensions(kind, content):
    if kind == b'VP8X' and len(content) >= 10:
        width = int.from_bytes(content[4:7], 'little') + 1
        height = int.from_bytes(content[7:10], 'little') + 1
        return _check_dimensions(width, height)
    if kind == b'VP8 ' and len(content) >= 10:
        if content[3:6] != b'\x9d\x01\x2a':
            raise ValueError('invalid webp frame')
        width = struct.unpack('<H', content[6:8])[0] & 0x3FFF
        height = struct.unpack('<H', content[8:10])[0] & 0x3FFF
        return _check_dimensions(width, height)
    if kind == b'VP8L' and len(content) >= 5:
        if content[0] != 0x2F:
            raise ValueError('invalid webp lossless frame')
        bits = int.from_bytes(content[1:5], 'little')
        return _check_dimensions((bits & 0x3FFF) + 1,
                                 ((bits >> 14) & 0x3FFF) + 1)
    raise ValueError('unsupported webp layout')


def _sanitize_webp(raw):
    if len(raw) < 20 or raw[:4] != b'RIFF' or raw[8:12] != b'WEBP':
        raise ValueError('invalid webp')
    if struct.unpack('<I', raw[4:8])[0] + 8 != len(raw):
        raise ValueError('invalid webp size')
    pos, chunks, dimensions = 12, [], None
    while pos + 8 <= len(raw):
        kind = raw[pos:pos + 4]
        size = struct.unpack('<I', raw[pos + 4:pos + 8])[0]
        end = pos + 8 + size + (size & 1)
        if end > len(raw):
            raise ValueError('truncated webp chunk')
        content = raw[pos + 8:pos + 8 + size]
        if kind in (b'VP8X', b'VP8 ', b'VP8L'):
            frame = _webp_dimensions(kind, content)
            if dimensions is None:
                dimensions = frame
            if kind == b'VP8X':  # clear EXIF/XMP feature flags (bits 3/2)
                content = bytes([content[0] & ~0x0C]) + content[1:]
        if kind in (b'ANIM', b'ANMF'):
            raise ValueError('animated webp photo not accepted')
        if kind in (b'VP8X', b'VP8 ', b'VP8L', b'ALPH', b'ICCP'):
            chunks.append((kind, content))
        # EXIF/XMP and unknown chunks are dropped (allowlist).
        pos = end
    if pos != len(raw) or not dimensions:
        raise ValueError('incomplete webp')
    body = b''.join(kind + struct.pack('<I', len(content)) + content
                    + (b'\x00' if len(content) & 1 else b'')
                    for kind, content in chunks)
    return b'RIFF' + struct.pack('<I', 4 + len(body)) + b'WEBP' + body


def sanitize_photo(kind, raw):
    """Validate + metadata-strip one employee photo; returns stored bytes.

    ``kind`` is 'jpeg' | 'png' | 'webp'.  Raises ValueError on any cap or
    format violation.  Output is never larger than the input.
    """
    if not isinstance(raw, (bytes, bytearray)) or not raw \
            or len(raw) > MAX_PHOTO_BYTES:
        raise ValueError('photo size exceeds limit')
    raw = bytes(raw)
    if kind == 'jpeg':
        return _sanitize_jpeg(raw)
    if kind == 'png':
        return _sanitize_png(raw)
    if kind == 'webp':
        return _sanitize_webp(raw)
    raise ValueError('unsupported photo format')


# --- Items 9/12: bounded in-request queue draining, failure-isolated -------
def drain_queues(c, u, *, notify_provider=None, include_integrations=False,
                 notify_batch=20, integration_batch=5,
                 deadline_seconds=25):
    """Drain a small slice of the durable queues; never raise for a queue.

    Notifications are org-scoped and safe inside a tenant request.
    Integration delivery is system-wide (all orgs), so it only runs when an
    operator/system caller explicitly passes ``include_integrations=True``;
    on Vercel there is no worker, so the parent may call this from an
    operator-triggered request -- a real cron/worker is an owner decision.
    A down provider leaves its rows queued/pending for the next attempt;
    the rest of the system keeps working.
    """
    import integration_hub
    import notify_channels

    result = {}
    try:
        result['notify'] = {'status': 'ok', **notify_channels.process(
            c, u, {'batch': notify_batch}, provider=notify_provider)}
    except Exception as exc:  # degradation: report, do not break the caller
        result['notify'] = {'status': 'error', 'error': type(exc).__name__}
    if include_integrations:
        try:
            result['integrations'] = {
                'status': 'ok',
                'delivered': integration_hub.deliver(
                    c, batch=integration_batch,
                    deadline_seconds=deadline_seconds)}
        except Exception as exc:
            result['integrations'] = {'status': 'error',
                                       'error': type(exc).__name__}
    return result


def queue_summary(c, org):
    """Bounded operator view of queue depth (counts only, no payloads)."""
    def count(sql, params):
        return c.execute(sql, params).fetchone()[0]
    return {
        'notify_queued': count(
            "SELECT count(*) FROM notify_outbox WHERE org=? AND status='queued'",
            (org,)),
        'integration_pending': count(
            "SELECT count(*) FROM integration_events WHERE org=? "
            "AND direction='out' AND status='pending'", (org,)),
        'backup_running': count(
            "SELECT count(*) FROM backup_runs WHERE org=? AND status='running'",
            (org,)),
    }


# --- Item 18: retention of expired/terminal operational rows only ----------
# (table, key columns, condition, cutoff kind).  Conditions reference one
# bound parameter.  Deliberately absent -- never deleted here: audit,
# audit_proofs, payroll*, employees, documents, backup_runs (small metadata
# and restore evidence), integration 'in' events, pending/queued rows.
# Telemetry has no database table (in-memory counters + optional OTLP
# export), so there is nothing local to purge; OTLP-side retention belongs
# to whichever collector the owner configures.
RETENTION_POLICY = {
    'mutation_idempotency_days': 30,   # replay window is minutes; 30d is ample
    'notify_terminal_days': 90,        # sent_local/failed/cancelled bodies (PII)
    'integration_terminal_days': 180,  # delivered/failed outbound payloads
    'automation_read_notice_days': 90,
}
NEVER_PURGE = ('audit', 'audit_proofs', 'payroll_runs', 'payroll_lines',
               'employees', 'documents', 'backup_runs')


def _text_cutoff(now, days):
    return dt.datetime.fromtimestamp(
        now - days * 86400, dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def retention_cleanup(c, *, now=None, batch=500, dry_run=False):
    """Delete one bounded batch of expired rows per table; return counts.

    Must run under a system/operator context (rows span organizations).
    Idempotent and safe to repeat; ``batch`` caps each table per call so a
    request/startup hook can never turn into an unbounded delete.  Keys are
    selected first, then deleted by primary key, which keeps the SQL
    portable between SQLite and PostgreSQL (no DELETE ... LIMIT).
    """
    now = int(time.time()) if now is None else int(now)
    batch = max(1, min(int(batch), 1000))
    jobs = [
        ('mutation_idempotency', ('org', 'user_id', 'path', 'idem_key'),
         'created_at<?', _text_cutoff(
             now, RETENTION_POLICY['mutation_idempotency_days'])),
        ('sessions', ('token',), 'expires<=?', now),
        ('login_limits', ('bucket',), 'until<=?', now),
        ('notify_outbox', ('id',),
         "status IN ('sent_local','failed','cancelled') AND at<?",
         _text_cutoff(now, RETENTION_POLICY['notify_terminal_days'])),
        ('integration_events', ('id',),
         "direction='out' AND status IN ('delivered','failed') AND created<?",
         _text_cutoff(now, RETENTION_POLICY['integration_terminal_days'])),
        ('automation_notices', ('id',), 'read_at IS NOT NULL AND at<?',
         _text_cutoff(now, RETENTION_POLICY['automation_read_notice_days'])),
    ]
    counts = {}
    for table, keys, condition, cutoff in jobs:
        assert table not in NEVER_PURGE
        if dry_run:
            counts[table] = c.execute(
                f'SELECT count(*) FROM {table} WHERE {condition}',
                (cutoff,)).fetchone()[0]
            continue
        rows = c.execute(
            f"SELECT {','.join(keys)} FROM {table} WHERE {condition} LIMIT ?",
            (cutoff, batch)).fetchall()
        if rows:
            where = ' AND '.join(f'{key}=?' for key in keys)
            c.executemany(f'DELETE FROM {table} WHERE {where}',
                          [tuple(row) for row in rows])
        counts[table] = len(rows)
    return counts

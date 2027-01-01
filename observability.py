"""Bounded, secret-free observability: metrics, structured error log, health.

Item 11 (Sentry): OPTIONAL and OFF by default. Nothing leaves the process
unless the owner sets SENTRY_DSN in the environment (owner decision; no
account is created by this code). When set, a minimal stdlib envelope POST
is sent in a daemon thread -- no heavy SDK dependency. The payload is
scrubbed by construction: exception *type* only (never the message, which
can embed SQL/identities), stack frames as basename+function+line (never
locals, never absolute paths), coarse route group (never URL/query/body/
headers/username/IP). Rate-limited and de-duplicated so an error storm
cannot become a billing storm.

Internal alternative (always on, no account): a bounded in-memory ring of
the last 100 structured errors, exposed to admins via status() and counted
in /metrics. It is per-process and lost on restart -- that is exactly the
gap Sentry (or any external sink) would close.
"""
import collections
import datetime as dt
import hashlib
import json
import os
import re
import resource
import sqlite3
import threading
import time
import traceback
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlsplit

_lock = threading.Lock()
_totals = collections.Counter()
_errors = collections.deque(maxlen=100)
_error_counts = collections.Counter()
_sentry_sent = 0
_sentry_dropped = 0
_sentry_window = collections.deque()
_sentry_seen = {}
_duration = 0.0
_started = time.monotonic()
_started_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
RELEASE = os.environ.get("SENTRY_RELEASE") or "RC56-candidate"
_GROUPS = {"api", "health", "static", "db", "job", "other"}
SENTRY_MAX_PER_MINUTE = 30
SENTRY_DEDUPE_SECONDS = 60


def _group(path):
    clean = str(path or "").split("?", 1)[0]
    if clean.startswith("/api/"):
        return "api"
    if clean in ("/healthz", "/readyz", "/health", "/metrics"):
        return "health"
    return "static"


def observe(method, path, status, elapsed):
    global _duration
    group = _group(path)
    with _lock:
        _totals[(group, int(status) // 100)] += 1
        _duration += elapsed
    import telemetry
    try:
        telemetry.record(group, status, elapsed)
    except Exception:
        with _lock:
            _totals[("telemetry", 5)] += 1
    if int(status) >= 500:
        # Generic 5xx capture point (route group only). Richer typed capture
        # needs capture_exception() wired into server except-blocks, which is
        # outside this track's file scope -- flagged in the report.
        _maybe_send_sentry(_record_error("Http5xx", group, [], None))
    if os.environ.get("MADAR_LOG_JSON") == "1":
        print(json.dumps({
            "ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "event": "http", "group": group,
            "method": method if method in ("GET", "POST") else "OTHER",
            "status": int(status), "duration_ms": round(elapsed * 1000, 3),
        }), flush=True)


def _frames(exc):
    return [{"filename": Path(f.filename).name, "function": f.name,
             "lineno": f.lineno}
            for f in traceback.extract_tb(exc.__traceback__)[-12:]]


def _record_error(exc_type, group, frames, sqlstate):
    group = group if group in _GROUPS else "other"
    top = frames[-1] if frames else {}
    fingerprint = hashlib.sha256(
        f"{exc_type}|{top.get('filename','')}|{top.get('function','')}".encode()
    ).hexdigest()[:16]
    entry = {
        "ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "type": exc_type, "group": group, "frames": frames,
        "fingerprint": fingerprint,
    }
    if sqlstate and re.fullmatch(r"[A-Za-z0-9]{1,16}", str(sqlstate)):
        entry["sqlstate"] = str(sqlstate)
    with _lock:
        _errors.append(entry)
        _error_counts[(exc_type, group)] += 1
    if os.environ.get("MADAR_LOG_JSON") == "1":
        print(json.dumps({"event": "error", **entry}), flush=True)
    return entry


def capture_exception(exc, group="other", *, send=True):
    """Record internally; forward to Sentry only if the owner configured it.

    Message text is deliberately discarded: it can contain identities, SQL
    or constraint values. Type + frames + sqlstate locate the fault.
    """
    entry = _record_error(type(exc).__name__, group, _frames(exc),
                          getattr(exc, "sqlstate", None))
    if send:
        _maybe_send_sentry(entry)
    return entry


def recent_errors(limit=20):
    with _lock:
        return list(_errors)[-max(1, min(int(limit), 100)):]


def _parse_dsn(dsn):
    """Return (envelope_url, public_key) or None. HTTPS + numeric project only."""
    try:
        u = urlsplit((dsn or "").strip())
    except ValueError:
        return None
    parts = [p for p in u.path.split("/") if p]
    if not parts:
        return None
    project = parts[-1]
    if (u.scheme != "https" or not u.hostname or not u.username
            or u.query or u.fragment or not project.isdigit()
            or not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", u.username)):
        return None
    base = f"https://{u.hostname}" + (f":{u.port}" if u.port else "")
    if len(parts) > 1:
        base += "/" + "/".join(parts[:-1])
    return f"{base}/api/{project}/envelope/", u.username


def sentry_configured():
    return _parse_dsn(os.environ.get("SENTRY_DSN", "")) is not None


def _envelope(entry, dsn):
    event_id = uuid.uuid4().hex
    event = {
        "event_id": event_id, "timestamp": entry["ts"], "platform": "python",
        "level": "error", "logger": "madar.observability",
        "environment": os.environ.get("SENTRY_ENVIRONMENT", "production"),
        "release": RELEASE, "fingerprint": [entry["fingerprint"]],
        "tags": {"group": entry["group"]},
        "exception": {"values": [{
            "type": entry["type"],
            "value": ("sqlstate=" + entry["sqlstate"]) if "sqlstate" in entry else "",
            "stacktrace": {"frames": [
                {"filename": f["filename"], "function": f["function"],
                 "lineno": f["lineno"], "in_app": True}
                for f in entry["frames"]]},
        }]},
    }
    body = json.dumps(event, separators=(",", ":")).encode()
    header = json.dumps({"event_id": event_id, "dsn": dsn,
                         "sent_at": dt.datetime.now(dt.timezone.utc).isoformat()},
                        separators=(",", ":")).encode()
    item = json.dumps({"type": "event", "length": len(body)},
                      separators=(",", ":")).encode()
    return b"\n".join([header, item, body]) + b"\n"


def _send_sentry(entry, parsed, dsn):
    global _sentry_sent, _sentry_dropped
    url, key = parsed
    request = urllib.request.Request(
        url, data=_envelope(entry, dsn), method="POST",
        headers={"Content-Type": "application/x-sentry-envelope",
                 "X-Sentry-Auth": (f"Sentry sentry_version=7, "
                                   f"sentry_client=madar-stdlib/1.0, sentry_key={key}"),
                 "User-Agent": "madar-stdlib/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            response.read(1024)
        with _lock:
            _sentry_sent += 1
    except Exception:
        with _lock:
            _sentry_dropped += 1


def _maybe_send_sentry(entry):
    global _sentry_dropped
    dsn = os.environ.get("SENTRY_DSN", "")
    if not dsn:
        return False
    parsed = _parse_dsn(dsn)
    now = time.monotonic()
    with _lock:
        while _sentry_window and now - _sentry_window[0] > 60:
            _sentry_window.popleft()
        if (parsed is None or len(_sentry_window) >= SENTRY_MAX_PER_MINUTE
                or now - _sentry_seen.get(entry["fingerprint"], -1e9) < SENTRY_DEDUPE_SECONDS):
            _sentry_dropped += 1
            return False
        _sentry_window.append(now)
        _sentry_seen[entry["fingerprint"]] = now
        if len(_sentry_seen) > 512:
            _sentry_seen.clear()
    threading.Thread(target=_send_sentry, args=(entry, parsed, dsn),
                     daemon=True, name="sentry-send").start()
    return True


def metrics():
    with _lock:
        lines = ["# TYPE madar_http_requests_total counter"] + [
            f'madar_http_requests_total{{group="{g}",status_class="{s}xx"}} {n}'
            for (g, s), n in sorted(_totals.items())]
        lines += ["# TYPE madar_errors_total counter"] + [
            f'madar_errors_total{{type="{t}",group="{g}"}} {n}'
            for (t, g), n in sorted(_error_counts.items())]
        lines += [
            "# TYPE madar_http_duration_seconds_sum counter",
            f"madar_http_duration_seconds_sum {_duration}",
            f"madar_uptime_seconds {time.monotonic() - _started:.3f}",
            f"madar_threads {threading.active_count()}",
            f"madar_sentry_configured {1 if sentry_configured() else 0}",
            f"madar_sentry_sent_total {_sentry_sent}",
            f"madar_sentry_dropped_total {_sentry_dropped}",
            f"madar_error_ring_size {len(_errors)}",
        ]
    return "\n".join(lines) + "\n"


def database_metrics(path):
    import core
    up = failed = 0
    last = 0
    schema_version = 0
    try:
        with core.connect(path) as c:
            core.set_context(c, system=True)
            c.execute("SELECT 1").fetchone()
            up = 1
            failed = c.execute(
                "SELECT count(*) FROM backup_runs WHERE status='failed'").fetchone()[0]
            row = c.execute(
                "SELECT max(finished) FROM backup_runs WHERE status='succeeded'").fetchone()
            if row and row[0]:
                last = dt.datetime.fromisoformat(row[0]).replace(
                    tzinfo=dt.timezone.utc).timestamp()
            row = c.execute("SELECT max(version) FROM schema_migrations").fetchone()
            if row and row[0] is not None:
                schema_version = int(row[0])
    except sqlite3.Error:
        pass
    return (f"madar_database_up {up}\n"
            f"madar_backup_failed_runs {failed}\n"
            f"madar_backup_last_success_timestamp_seconds {last}\n"
            f"madar_schema_version {schema_version}\n")


def health_snapshot(path):
    """Coarse, secret-free health for /readyz and /health.

    Only: database up/down, schema version vs expected, probe time, uptime,
    last successful backup age. No DSN, path, people counts or error detail.
    """
    import core
    import migrations
    started = time.perf_counter()
    snapshot = {
        "status": "unavailable", "database": "unavailable",
        "schema": "unavailable", "schema_version": None,
        "schema_expected": migrations.CURRENT_VERSION, "probe_ms": None,
        "uptime_seconds": int(time.monotonic() - _started),
        "started_at": _started_at,
        "time": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "backup_last_success_age_hours": None, "release": RELEASE,
    }
    try:
        with core.connect(path) as c:
            core.set_context(c, system=True)
            c.execute("SELECT 1").fetchone()
            snapshot["database"] = "ok"
            row = c.execute("SELECT max(version) FROM schema_migrations").fetchone()
            version = int(row[0]) if row and row[0] is not None else None
            snapshot["schema_version"] = version
            snapshot["schema"] = ("ok" if version == migrations.CURRENT_VERSION
                                  else "outdated")
            try:
                row = c.execute(
                    "SELECT max(finished) FROM backup_runs "
                    "WHERE status='succeeded'").fetchone()
                if row and row[0]:
                    finished = dt.datetime.fromisoformat(row[0]).replace(
                        tzinfo=dt.timezone.utc)
                    age = dt.datetime.now(dt.timezone.utc) - finished
                    snapshot["backup_last_success_age_hours"] = round(
                        age.total_seconds() / 3600, 2)
            except sqlite3.Error:
                pass
    except sqlite3.Error as exc:
        capture_exception(exc, "health")
    snapshot["probe_ms"] = round((time.perf_counter() - started) * 1000, 3)
    if snapshot["database"] == "ok" and snapshot["schema"] == "ok":
        snapshot["status"] = "ready"
    return snapshot


def status(c, u, d=None):
    import core
    import enterprise_security
    import release_evidence
    core.require(u, "admin")
    start = time.perf_counter()
    c.execute("SELECT 1").fetchone()
    return {
        "release_evidence": release_evidence.status(),
        "release": RELEASE,
        "database": {
            "backend": "postgresql" if hasattr(c, "raw") else "sqlite",
            "probe_ms": round((time.perf_counter() - start) * 1000, 3),
            "pool_max": (int(os.environ.get("MADAR_POOL_SIZE", "8"))
                         if hasattr(c, "raw") else None),
        },
        "process": {
            "threads": threading.active_count(),
            "max_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "uptime_seconds": int(time.monotonic() - _started),
            "started_at": _started_at,
            "load": list(os.getloadavg()),
        },
        "observability": {
            "sentry_configured": sentry_configured(),
            "sentry_sent_total": _sentry_sent,
            "sentry_dropped_total": _sentry_dropped,
            "json_log_enabled": os.environ.get("MADAR_LOG_JSON") == "1",
            "recent_errors": recent_errors(20),
        },
        "audit": enterprise_security.verify_audit(c, u["org"]),
        "backup_runs": [dict(r) for r in c.execute(
            "SELECT id,tier,status,started,finished,bytes,error_code "
            "FROM backup_runs WHERE org=? ORDER BY id DESC LIMIT 20", (u["org"],))],
        "metrics_enabled": bool(os.environ.get("MADAR_METRICS_TOKEN")),
        "data_encryption_configured": bool(os.environ.get("MADAR_DATA_KEYS")),
        "production_approved": False,
        "current_user": u["id"],
        "accounts": [dict(r) for r in c.execute(
            "SELECT u.id,u.username,u.role,COALESCE(a.disabled,0) AS disabled "
            "FROM users u LEFT JOIN account_controls a "
            "ON a.org=u.org AND a.user_id=u.id WHERE u.org=? "
            "ORDER BY u.id DESC LIMIT 200", (u["org"],))],
    }

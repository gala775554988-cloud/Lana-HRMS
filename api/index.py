"""Vercel serverless entrypoint for MADAR HR V2 (staging trial or official).

Wraps the existing BaseHTTPRequestHandler logic in server.Handler behind a
WSGI ``app`` callable, so the same code that runs under Docker/locally also
runs on Vercel's Python runtime without forking behaviour.

Two explicit modes:
- staging/demo (default): synthetic trial, seeds trial accounts and
  aligns the trial admin credentials from the platform env.
- official (MADAR_ENV=official, MADAR_DEMO_MODE unset/0): no demo
  badge, no seeding, no credential sync from env, MFA enforcement
  forced on, and the HMAC audit chain is always sealed: when
  MADAR_AUDIT_KEYS/MADAR_AUDIT_ACTIVE_KEY are not set independently
  (preferred — independent high-entropy keys allow rotation without
  touching the other derived keys), they are derived from the official
  secret exactly like the other official keys, instead of silently
  leaving audit rows unsealed. Rows written before this derivation
  existed stay historically unsealed. This is NOT certified
  production: production_guard's
  independent-review attestation and key-ring/storage proofs are not
  fabricated here, so MADAR_ENV=production is still refused.
The background automation worker and scheduled backups do NOT run on
Vercel serverless; see DEPLOY_VERCEL.md.
"""
import base64
import hashlib
import io
import json
import os
import sys
from email.message import Message
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _fernet_from(secret, label):
    digest = hashlib.sha256((label + ':' + secret).encode()).digest()
    return base64.urlsafe_b64encode(digest).decode()


OFFICIAL = os.environ.get('MADAR_ENV') == 'official'


def _prepare_env():
    env = os.environ.get('MADAR_ENV', 'staging')
    if env == 'production':
        raise RuntimeError(
            'Vercel entrypoint refuses MADAR_ENV=production until the '
            'production_guard attestation gates are met; use official')
    if env not in ('staging', 'development', 'official'):
        raise RuntimeError('Vercel entrypoint requires MADAR_ENV=staging|official')
    os.environ['MADAR_ENV'] = env
    if OFFICIAL:
        if os.environ.get('MADAR_DEMO_MODE') == '1':
            raise RuntimeError('official mode refuses MADAR_DEMO_MODE=1')
        os.environ.pop('MADAR_DEMO_MODE', None)
        os.environ['MADAR_MFA_ENFORCEMENT'] = 'on'
        if not os.environ.get('DATABASE_URL'):
            raise RuntimeError('official mode requires DATABASE_URL')
    elif os.environ.get('MADAR_DEMO_MODE') != '1':
        raise RuntimeError('Vercel entrypoint requires MADAR_DEMO_MODE=1')
    secret = (os.environ.get('MADAR_OFFICIAL_SECRET') or os.environ.get('MADAR_STAGING_SECRET', ''))
    if len(secret) < 16:
        raise RuntimeError('MADAR_OFFICIAL_SECRET/MADAR_STAGING_SECRET (>=16 chars) is required')
    from cryptography.fernet import Fernet
    for name in ('MADAR_MFA_KEY', 'MADAR_BANK_KEY', 'MADAR_BACKUP_KEY'):
        value = os.environ.get(name, '')
        try:
            Fernet(value.encode())
        except Exception:
            os.environ[name] = _fernet_from(secret, name)
    if not os.environ.get('MADAR_DATA_KEYS'):
        os.environ['MADAR_DATA_KEYS'] = json.dumps(
            {'official': base64.b64encode(
                hashlib.sha256(('MADAR_DATA_KEY:' + secret).encode()).digest()
            ).decode()})
        os.environ.setdefault('MADAR_DATA_ACTIVE_KEY', 'official')
    if OFFICIAL:
        # Seal the audit chain (enterprise_security.record/verify_audit
        # expect MADAR_AUDIT_KEYS as JSON {key_id: base64(>=32 bytes)}
        # plus MADAR_AUDIT_ACTIVE_KEY naming one of them). Derive only
        # when absent; independently configured keys are kept as-is and
        # are preferred (see module docstring). A malformed independent
        # configuration refuses startup instead of failing mutations or
        # silently writing unsealed audit rows.
        if not os.environ.get('MADAR_AUDIT_KEYS'):
            os.environ['MADAR_AUDIT_KEYS'] = json.dumps(
                {'official': base64.b64encode(
                    hashlib.sha256(
                        ('MADAR_AUDIT_KEY:' + secret).encode()).digest()
                ).decode()})
            os.environ.setdefault('MADAR_AUDIT_ACTIVE_KEY', 'official')
        try:
            audit_keys = {
                k: base64.b64decode(v, validate=True)
                for k, v in json.loads(
                    os.environ['MADAR_AUDIT_KEYS']).items()}
            active = os.environ['MADAR_AUDIT_ACTIVE_KEY']
            if active not in audit_keys or any(
                    len(v) < 32 for v in audit_keys.values()):
                raise ValueError('active key missing or key too short')
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            raise RuntimeError(
                'official mode requires valid MADAR_AUDIT_KEYS '
                '(JSON {id: base64 of >=32 bytes}) and '
                'MADAR_AUDIT_ACTIVE_KEY naming one of them, or neither '
                'set so they can be derived') from exc
    os.environ['MADAR_SECURE_COOKIE'] = '1'  # official: never downgrade
    # Schema is migrated out-of-band with the migration/owner role
    # (postgres_migrate.py). The runtime login inherits madar_app
    # (NOBYPASSRLS, no ownership), so cold start is verify-only:
    # force AUTO_MIGRATE=0 even if the platform env says otherwise.
    if os.environ.get('DATABASE_URL'):
        os.environ['MADAR_DB_AUTO_MIGRATE'] = '0'
        # Vercel's sandbox has no ~/.postgresql/root.crt and its system
        # roots do not verify Neon's Let's Encrypt chain, so point libpq
        # at the bundled ISRG roots and keep sslmode=verify-full intact.
        ca = ROOT / 'neon-ca.pem'
        if ca.is_file():
            os.environ.setdefault('PGSSLROOTCERT', str(ca))
    else:
        os.environ.setdefault('MADAR_DB', '/tmp/madar-staging.db')


_prepare_env()

import core  # noqa: E402
import server  # noqa: E402

_DB = server.DB
_ready = False


def _trial_password_hash(password):
    """Hash the owner-chosen staging trial password.

    Narrow staging/demo exception only: this entrypoint already refuses
    MADAR_ENV=production and requires MADAR_DEMO_MODE=1, so a short
    owner-chosen trial password (>=6 chars) is allowed here while
    core.password_hash keeps enforcing >=12 everywhere else, including
    production. Same Argon2id parameters as core.password_hash."""
    from argon2 import PasswordHasher
    return PasswordHasher(time_cost=3, memory_cost=65536,
                          parallelism=1).hash(password)


def _official_ready():
    """Official mode: verify schema only (no DDL/grants at cold start;
    the runtime login inherits madar_app and cannot run them), never
    seed, never sync credentials from env. An outdated schema fails
    here with postgres.SchemaNotReady naming the external migration
    step. Optionally flag the existing admin for a forced
    strong-password change exactly once (audit-marked, so a completed
    forced change is never re-flagged on cold start)."""
    core.initialize(_DB)
    # Owner direction: employee username = identity number; accounts
    # still on the old temporary password get a random activation code.
    import activation
    with core.connect(_DB) as c:
        core.set_context(c, system=True)
        c.execute('BEGIN IMMEDIATE')
        activation.migrate_identity_usernames(c)
        c.commit()
    # Bounded retention sweep at cold start (expired sessions/keys and
    # terminal outbox rows only; never audit/payroll/records). Failure
    # here must never block startup.
    try:
        import scale_services
        with core.connect(_DB) as c:
            core.set_context(c, system=True)
            scale_services.retention_cleanup(c, batch=200)
            c.commit()
    except Exception:
        pass
    if os.environ.get('MADAR_REQUIRE_ADMIN_PASSWORD_CHANGE') != '1':
        return
    with core.connect(_DB) as c:
        core.set_context(c, system=True)
        admin = c.execute(
            "SELECT * FROM users WHERE role='admin' ORDER BY id LIMIT 1"
        ).fetchone()
        if admin is None or admin['must_change_password']:
            return
        required = c.execute(
            "SELECT max(id) AS i FROM audit WHERE actor=? AND "
            "event='security.password_change_required'",
            (admin['id'],)).fetchone()['i']
        changed = c.execute(
            "SELECT max(id) AS i FROM audit WHERE actor=? AND "
            "event='security.password_changed' AND details LIKE '%\"forced\": true%'",
            (admin['id'],)).fetchone()['i']
        if required and changed and changed > required:
            return
        c.execute('BEGIN IMMEDIATE')
        c.execute('UPDATE users SET must_change_password=1 WHERE id=?',
                  (admin['id'],))
        core.audit(c, admin, 'security.password_change_required',
                   {'source': 'official_mode'})
        c.commit()


def _ensure_ready():
    """Seed synthetic trial data / align the trial admin credentials
    once per cold start. Synthetic staging data only."""
    global _ready
    if _ready:
        return
    if OFFICIAL:
        _official_ready()
        _ready = True
        return
    # Staging on PostgreSQL is verify-only too: schema changes are an
    # external migration (postgres_migrate.py), never cold-start DDL.
    core.initialize(_DB)
    username = os.environ.get('MADAR_STAGING_ADMIN_USERNAME', 'admin')
    password = os.environ.get('MADAR_STAGING_ADMIN_PASSWORD', '')
    if len(password) < 6:
        raise RuntimeError(
            'MADAR_STAGING_ADMIN_PASSWORD (>=6 chars, staging trial '
            'only) is required')
    with core.connect(_DB) as c:
        core.set_context(c, system=True)
        row = c.execute('SELECT * FROM users WHERE username=?',
                        (username,)).fetchone()
        if row is None:
            # Owner renamed the trial admin in the platform env: the
            # existing admin account is renamed in place (same id, org
            # and role), never duplicated.
            row = c.execute(
                "SELECT * FROM users WHERE role='admin' ORDER BY id "
                'LIMIT 1').fetchone()
    if row is None:
        # Fresh synthetic database: bootstrap with a long placeholder
        # (core policy), then align to the trial credentials below.
        core.bootstrap(_DB, username, 'staging-placeholder-password')
        with core.connect(_DB) as c:
            core.set_context(c, system=True)
            admin = c.execute('SELECT * FROM users WHERE username=?',
                              (username,)).fetchone()
            for number, name, dept in (
                    ('T-001', 'موظف تجريبي ١', 'الموارد البشرية'),
                    ('T-002', 'موظف تجريبي ٢', 'المالية'),
                    ('T-003', 'موظف تجريبي ٣', 'العمليات')):
                core.add_employee(c, admin, {
                    'number': number, 'name': name, 'department': dept,
                    'base': 500000, 'allowance': 100000, 'balance': 21})
            c.commit()
        row = admin
    if row['username'] != username or not core.verify(password,
                                                       row['password']):
        # Owner rotated the trial username/password in the platform
        # env: align the same synthetic admin account in place and
        # revoke its old sessions.
        with core.connect(_DB) as c:
            core.set_context(c, system=True)
            c.execute('BEGIN IMMEDIATE')
            c.execute('UPDATE users SET username=?, password=? WHERE id=?',
                      (username, _trial_password_hash(password), row['id']))
            c.execute('DELETE FROM sessions WHERE user_id=?', (row['id'],))
            c.commit()
    _ensure_role_trial_accounts(row)
    _ready = True


# Synthetic staging accounts so the owner can sign in as each persona
# and see exactly what that role sees. Staging/demo only: this module
# refuses production, and these accounts hold no real data.
ROLE_TRIAL_ACCOUNTS = (
    # username, password, stored role, employee number, position, manager no.
    ('manager', None, 'employee', 'T-001', 'مدير', None),
    ('supervisor', None, 'employee', 'T-002', 'مشرف',
     'T-001'),
    ('employee', None, 'employee', 'T-003', 'موظف',
     'T-002'),
    ('hr', None, 'hr', None, None, None),
    ('finance', None, 'finance', None, None, None),
)


def _ensure_role_trial_accounts(admin):
    # Role trial passwords are never hard-coded: staging seeding needs
    # MADAR_TRIAL_ROLE_PASSWORD in the platform env, else it is skipped.
    trial_password = os.environ.get('MADAR_TRIAL_ROLE_PASSWORD', '')
    if len(trial_password) < 12:
        return
    import structure
    with core.connect(_DB) as c:
        core.set_context(c, system=True)
        org = admin['org']
        employees = {}
        for number, name, dept in (
                ('T-001', 'مدير تجريبي', 'الإدارة'),
                ('T-002', 'مشرف تجريبي', 'العمليات'),
                ('T-003', 'موظف تجريبي', 'العمليات')):
            row = c.execute(
                'SELECT * FROM employees WHERE org=? AND number=?',
                (org, number)).fetchone()
            if row is None:
                core.add_employee(c, admin, {
                    'number': number, 'name': name, 'department': dept,
                    'base': 500000, 'allowance': 100000, 'balance': 21})
                row = c.execute(
                    'SELECT * FROM employees WHERE org=? AND number=?',
                    (org, number)).fetchone()
            employees[number] = row
        # Org chain manager -> supervisor -> employee drives the
        # manager/supervisor/employee personas (role_scope.persona).
        branch = c.execute(
            "SELECT * FROM branches WHERE org=? AND code='MAIN'",
            (org,)).fetchone()
        if branch is None:
            structure.branch(c, admin, {
                'code': 'MAIN', 'name': 'الفرع الرئيسي',
                'city': 'الرياض'})
            branch = c.execute(
                "SELECT * FROM branches WHERE org=? AND code='MAIN'",
                (org,)).fetchone()
        dept = c.execute(
            'SELECT * FROM departments WHERE org=? AND branch=? AND '
            "name='العمليات'", (org, branch['id'])).fetchone()
        if dept is None:
            structure.department(c, admin, {
                'branch': branch['id'], 'name': 'العمليات'})
            dept = c.execute(
                'SELECT * FROM departments WHERE org=? AND branch=? AND '
                "name='العمليات'", (org, branch['id'])).fetchone()
        for (_user, _pw, _role, number, title,
             manager_number) in ROLE_TRIAL_ACCOUNTS:
            if number is None:
                continue
            position = c.execute(
                'SELECT * FROM positions WHERE org=? AND department=? '
                'AND title=?', (org, dept['id'], title)).fetchone()
            if position is None:
                structure.position(c, admin, {
                    'department': dept['id'], 'title': title})
                position = c.execute(
                    'SELECT * FROM positions WHERE org=? AND '
                    'department=? AND title=?',
                    (org, dept['id'], title)).fetchone()
            employee_id = employees[number]['id']
            manager_id = (employees[manager_number]['id']
                          if manager_number else None)
            current = c.execute(
                'SELECT position, manager FROM org_assignments WHERE '
                'org=? AND employee=?', (org, employee_id)).fetchone()
            if (current is None or current['position'] != position['id']
                    or current['manager'] != manager_id):
                structure.assign(c, admin, {
                    'employee': employee_id, 'position': position['id'],
                    'manager': manager_id})
        for username, _pw, role, number, _title, _mgr in \
                ROLE_TRIAL_ACCOUNTS:
            password = trial_password
            employee_id = employees[number]['id'] if number else None
            user = c.execute('SELECT * FROM users WHERE username=?',
                             (username,)).fetchone()
            if user is None:
                c.execute(
                    'INSERT INTO users(org,username,password,role,'
                    'employee) VALUES (?,?,?,?,?)',
                    (org, username, core.password_hash(password), role,
                     employee_id))
            elif (user['role'] != role
                  or user['employee'] != employee_id
                  or not core.verify(password, user['password'])):
                c.execute(
                    'UPDATE users SET role=?, employee=?, password=? '
                    'WHERE id=?',
                    (role, employee_id, core.password_hash(password),
                     user['id']))
                c.execute('DELETE FROM sessions WHERE user_id=?',
                          (user['id'],))
        c.commit()


class _Capture(io.BytesIO):
    pass


def _run_handler(method, path, headers, body, client_ip):
    handler = object.__new__(server.Handler)
    handler.command = method
    handler.path = path
    handler.request_version = 'HTTP/1.1'
    handler.headers = headers
    handler.rfile = io.BytesIO(body)
    handler.wfile = _Capture()
    handler.client_address = (client_ip or '127.0.0.1', 0)
    handler.response_status = None
    handler.requestline = f'{method} {path} HTTP/1.1'
    handler._headers_buffer = []
    if method == 'GET':
        handler.do_GET()
    elif method == 'POST':
        handler.do_POST()
    else:
        handler.respond(405, {'error': 'غير مسموح'})
    raw = handler.wfile.getvalue()
    head, _, payload = raw.partition(b'\r\n\r\n')
    lines = head.decode('iso-8859-1').split('\r\n')
    status_line = lines[0] if lines else 'HTTP/1.1 500 Internal Server Error'
    status = status_line.split(' ', 1)[1] if ' ' in status_line else '500'
    response_headers = []
    for line in lines[1:]:
        if ':' in line:
            key, value = line.split(':', 1)
            response_headers.append((key.strip(), value.strip()))
    return status, response_headers, payload


def app(environ, start_response):
    try:
        _ensure_ready()
        method = environ.get('REQUEST_METHOD', 'GET')
        path = environ.get('PATH_INFO', '/') or '/'
        query = environ.get('QUERY_STRING', '')
        if query:
            path = path + '?' + query
        headers = Message()
        for key, value in environ.items():
            if key.startswith('HTTP_'):
                headers[key[5:].replace('_', '-').title()] = value
        if environ.get('CONTENT_TYPE'):
            headers['Content-Type'] = environ['CONTENT_TYPE']
        length = int(environ.get('CONTENT_LENGTH') or 0)
        body = environ['wsgi.input'].read(length) if length else b''
        if length and 'Content-Length' not in headers:
            headers['Content-Length'] = str(length)
        status, response_headers, payload = _run_handler(
            method, path, headers, body, environ.get('REMOTE_ADDR'))
    except Exception as exc:
        # Log the exception type only: a full traceback can carry paths,
        # DSN fragments or values into platform logs. SchemaNotReady is
        # the one exception whose message is secret-free by construction
        # (versions/table names + the external migration step), so name
        # it in the log instead of a bare 503.
        if type(exc).__name__ == 'SchemaNotReady':
            print('schema_not_ready: ' + str(exc), flush=True)
        else:
            print('unhandled_error type=' + type(exc).__name__, flush=True)
        status = '503 Service Unavailable'
        payload = b'{"error":"\xd8\xa7\xd9\x84\xd8\xae\xd8\xaf\xd9\x85\xd8\xa9 \xd8\xba\xd9\x8a\xd8\xb1 \xd9\x85\xd8\xaa\xd8\xa7\xd8\xad\xd8\xa9"}'
        response_headers = [('Content-Type', 'application/json; charset=utf-8'),
                            ('Content-Length', str(len(payload)))]
    start_response(status, response_headers)
    return [payload]

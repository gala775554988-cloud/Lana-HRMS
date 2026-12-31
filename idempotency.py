"""Server-side idempotency for form mutations (double-click / retry safe).

The client sends a random ``_idem`` key with every bind/action submit.
The first execution stores its result under (org, user, path, key);
a repeat with the same key replays the stored result instead of running
the mutation again. Keys are scoped per user and path, so one user's key
can never replay another user's operation. Requests without a key keep
working (backwards compatibility); domain-level duplicate checks (e.g.
an identical pending loan) still guard those.
"""
import hashlib
import hmac
import json
import os
import re

import core

SCHEMA = '''
CREATE TABLE IF NOT EXISTS mutation_idempotency(
 org INTEGER NOT NULL REFERENCES organizations(id),
 user_id INTEGER NOT NULL REFERENCES users(id),
 path TEXT NOT NULL,
 idem_key TEXT NOT NULL,
 payload_hash TEXT NOT NULL,
 result TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(org,user_id,path,idem_key));
'''

# Read-only POST routes: never stored or replayed.
READ_ONLY = frozenset({
    '/api/ui/data', '/api/ui/search', '/api/ui/dashboard',
    '/api/employees/profile', '/api/roles/employees',
    '/api/visibility/preview', '/api/account-admin/info',
    '/api/it/status', '/api/it/openapi', '/api/problem-reports/list',
    '/api/reports/run',
})

_SENSITIVE = ('password', 'confirm_password', 'code', 'csrf', 'token',
              'secret', 'signature', 'content', 'iban', 'identity',
              'passport', 'value')
# Credential-bearing routes: results must never be persisted, even if a
# client sends an idempotency key (activation codes, private fields).
NEVER_STORE = frozenset({
    '/api/private-fields/read', '/api/private-fields/set',
    '/api/activation/reveal', '/api/activation/regenerate',
    '/api/account-admin/set-password', '/api/account/password',
    '/api/account/mfa/confirm', '/api/account/mfa/recovery',
})


def normalize_payload(value, key=''):
    """Arabic-Indic digits -> Latin in string values, recursively.

    Passwords/codes/tokens/file content are never rewritten.
    """
    if isinstance(value, dict):
        return {k: normalize_payload(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [normalize_payload(v, key) for v in value]
    if isinstance(value, str) and not any(s in key for s in _SENSITIVE):
        return core.normalize_digits(value)
    return value


def extract(data):
    """Pop and validate the client idempotency key, if present."""
    key = data.pop('_idem', None)
    if key is None:
        return None
    if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,80}', key):
        raise core.Error('مفتاح منع التكرار: حدّث الصفحة وحاول مجددًا')
    return key


def _redact(value, key=''):
    if isinstance(value, dict):
        return {k: _redact(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v, key) for v in value]
    if any(s in key for s in _SENSITIVE):
        return '<redacted>'
    return value


def _hash(data):
    # HMAC with a server-side key when configured, over a payload with
    # sensitive fields redacted: a leaked table must not become an
    # offline verifier for IBANs/passwords/codes in the payload.
    raw = json.dumps(_redact(data), ensure_ascii=False, sort_keys=True,
                     default=str).encode()
    key = os.environ.get('MADAR_IDEMPOTENCY_SECRET', '')
    if not key:
        try:
            import data_crypto
            active, keys = data_crypto.keyring()
            key = keys[active].hex()
        except Exception:
            key = ''
    if key:
        return hmac.new(key.encode(), raw, hashlib.sha256).hexdigest()
    return hashlib.sha256(raw).hexdigest()


def replay(c, u, path, key, data):
    """Stored result for this key, or None if it must execute now."""
    if not key or path in READ_ONLY or path in NEVER_STORE:
        return None
    row = c.execute(
        'SELECT payload_hash,result FROM mutation_idempotency '
        'WHERE org=? AND user_id=? AND path=? AND idem_key=?',
        (u['org'], u['id'], path, key)).fetchone()
    if not row:
        return None
    if row[0] != _hash(data):
        raise core.Error(
            'أُرسل الطلب نفسه ببيانات مختلفة؛ حدّث الصفحة وحاول مجددًا')
    return json.loads(row[1])


def store(c, u, path, key, data, result):
    if path in NEVER_STORE:
        try:
            c.execute('DELETE FROM mutation_idempotency WHERE path=?',
                      (path,))
        except Exception:
            pass
        return
    if not key or path in READ_ONLY:
        return
    result = _redact(result)
    c.execute(
        'INSERT INTO mutation_idempotency'
        '(org,user_id,path,idem_key,payload_hash,result) '
        'VALUES (?,?,?,?,?,?) ON CONFLICT(org,user_id,path,idem_key) DO NOTHING',
        (u['org'], u['id'], path, key, _hash(data),
         json.dumps(result, ensure_ascii=False, default=str)))

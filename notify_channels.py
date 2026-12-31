"""External notification channels with a local test provider only (RC60).

Email/SMS/WhatsApp channels are configurable per organization with Arabic
templates, a durable outbox, retry with backoff and a full send log. The
only provider implemented is ``local_test``: it records the message as
sent locally and performs NO network delivery, so no real keys are needed
and nothing leaves the system. Wiring a real provider later means adding
one provider function behind the same outbox contract.
"""
import datetime as dt
import re
import time

import core
import validation

SCHEMA = '''
CREATE TABLE IF NOT EXISTS notify_channels(org INTEGER NOT NULL REFERENCES organizations(id),channel TEXT NOT NULL CHECK(channel IN ('email','sms','whatsapp')),enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),provider TEXT NOT NULL DEFAULT 'local_test' CHECK(provider IN ('local_test')),sender TEXT NOT NULL DEFAULT '',updated_by INTEGER REFERENCES users(id),PRIMARY KEY(org,channel));
CREATE TABLE IF NOT EXISTS notify_templates(org INTEGER NOT NULL,channel TEXT NOT NULL CHECK(channel IN ('email','sms','whatsapp')),code TEXT NOT NULL,subject TEXT NOT NULL DEFAULT '',body TEXT NOT NULL,PRIMARY KEY(org,channel,code),FOREIGN KEY(org,channel) REFERENCES notify_channels(org,channel));
CREATE TABLE IF NOT EXISTS notify_outbox(id INTEGER PRIMARY KEY,org INTEGER NOT NULL,channel TEXT NOT NULL CHECK(channel IN ('email','sms','whatsapp')),recipient TEXT NOT NULL,template_code TEXT NOT NULL,subject TEXT NOT NULL DEFAULT '',body TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','sent_local','failed','cancelled')),attempts INTEGER NOT NULL DEFAULT 0,next_attempt_at TEXT,last_error TEXT NOT NULL DEFAULT '',created_by INTEGER NOT NULL REFERENCES users(id),at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,sent_at TEXT,UNIQUE(org,id));
'''

CHANNELS = ('email', 'sms', 'whatsapp')
MAX_ATTEMPTS = 3
DEFAULT_TEMPLATES = {
    'leave_decision': ('قرار طلب الإجازة',
                       'مرحبًا {name}، تم تحديث حالة طلب إجازتك إلى: {status}.'),
    'payslip_ready': ('كشف الراتب جاهز',
                      'مرحبًا {name}، كشف راتب شهر {period} متاح الآن في الخدمة الذاتية.'),
    'approval_pending': ('طلب بانتظار المراجعة',
                         'مرحبًا {name}، يوجد طلب بانتظار مراجعتك في نظام لانا HR.'),
}
_EMAIL = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
_PHONE = re.compile(r'^\+[1-9]\d{7,14}$')
_PLACEHOLDER = re.compile(r'\{(\w+)\}')


def configure(c, u, d):
    core.require(u, 'admin')
    d = validation.payload(d)
    channel = validation.choice(d, 'channel', CHANNELS)
    enabled = int(validation.boolean(d, 'enabled'))
    sender = validation.text(d, 'sender', limit=100, required=False)
    c.execute(
        'INSERT INTO notify_channels(org,channel,enabled,provider,sender,updated_by) '
        "VALUES (?,?,?,'local_test',?,?) ON CONFLICT(org,channel) DO UPDATE SET "
        'enabled=excluded.enabled,sender=excluded.sender,updated_by=excluded.updated_by',
        (u['org'], channel, enabled, sender, u['id']))
    for code, (subject, body) in DEFAULT_TEMPLATES.items():
        c.execute('INSERT OR IGNORE INTO notify_templates VALUES (?,?,?,?,?)',
                  (u['org'], channel, code, subject, body))
    core.audit(c, u, 'notify.channel_configured', {'channel': channel,
                                                   'enabled': enabled})
    return channel


def save_template(c, u, d):
    core.require(u, 'admin')
    d = validation.payload(d)
    channel = validation.choice(d, 'channel', CHANNELS)
    if not c.execute('SELECT 1 FROM notify_channels WHERE org=? AND channel=?',
                     (u['org'], channel)).fetchone():
        raise core.Error('هيّئ القناة أولًا')
    code = validation.text(d, 'code', limit=50)
    if not re.fullmatch(r'[a-z][a-z0-9_]*', code):
        raise core.Error('رمز القالب: اختر قالبًا معروفًا',field='template')
    c.execute(
        'INSERT INTO notify_templates VALUES (?,?,?,?,?) '
        'ON CONFLICT(org,channel,code) DO UPDATE SET subject=excluded.subject,'
        'body=excluded.body',
        (u['org'], channel, code,
         validation.text(d, 'subject', limit=200, required=False),
         validation.text(d, 'body', limit=1000)))
    core.audit(c, u, 'notify.template_saved', {'channel': channel, 'code': code})
    return code


def _recipient(channel, value):
    if not isinstance(value, str):
        raise core.Error('المستلم: اختر مستلمًا صحيحًا',field='recipient')
    value = value.strip()
    if channel == 'email':
        if len(value) > 254 or not _EMAIL.match(value):
            raise core.Error('بريد المستلم: أدخل بريدًا إلكترونيًا صحيحًا',field='recipient')
    elif not _PHONE.match(value.replace(' ', '')):
        raise core.Error('رقم الجوال يجب أن يكون بصيغة دولية مثل +9665xxxxxxxx')
    else:
        value = value.replace(' ', '')
    return value


def _render(text, values):
    def replace(match):
        key = match.group(1)
        if key not in values:
            raise core.Error('متغير قالب غير معروف: ' + key)
        return str(values[key])[:200]
    return _PLACEHOLDER.sub(replace, text)


def queue(c, u, d):
    core.require(u, 'admin', 'hr')
    d = validation.payload(d)
    channel = validation.choice(d, 'channel', CHANNELS)
    cfg = c.execute('SELECT * FROM notify_channels WHERE org=? AND channel=? AND enabled=1',
                    (u['org'], channel)).fetchone()
    if not cfg:
        raise core.Error('القناة: هذه القناة غير مفعّلة — فعّلها أولًا من قنوات الإشعار الخارجية ثم أعد الإرسال',field='channel')
    code = validation.text(d, 'template_code', limit=50)
    template = c.execute('SELECT * FROM notify_templates WHERE org=? AND channel=? AND code=?',
                         (u['org'], channel, code)).fetchone()
    if not template:
        raise core.Error('القالب غير موجود')
    values = d.get('values') or {}
    if not isinstance(values, dict) or any(
            not isinstance(k, str) or not isinstance(v, (str, int))
            for k, v in values.items()):
        raise core.Error('قيم القالب: أكمل كل متغيرات القالب بقيم صحيحة',field='values')
    recipient = _recipient(channel, d.get('recipient'))
    i = c.execute(
        'INSERT INTO notify_outbox(org,channel,recipient,template_code,subject,body,'
        'created_by) VALUES (?,?,?,?,?,?,?)',
        (u['org'], channel, recipient, code,
         _render(template['subject'], values), _render(template['body'], values),
         u['id'])).lastrowid
    core.audit(c, u, 'notify.queued', {'id': i, 'channel': channel})
    return i


def _local_test_provider(message):
    """Records delivery locally; performs no network send. Always succeeds."""
    return True


PROVIDERS = {'local_test': _local_test_provider}


def process(c, u, d=None, provider=None, now=None, batch=None,
            deadline_seconds=20):
    """Attempt due queued messages; retry with backoff up to MAX_ATTEMPTS.

    In-request draining is bounded (default batch 20, hard cap 50, wall
    clock deadline between messages): there is no Vercel background
    worker, so one request must never try to empty a large outbox.
    Messages past the batch/deadline stay 'queued' untouched -- a down
    provider degrades to delay, never to a failed request.
    """
    core.require(u, 'admin', 'hr')
    if batch is None and isinstance(d, dict):
        batch = d.get('batch', 20)
    try:
        batch = max(1, min(int(batch if batch is not None else 20), 50))
    except (TypeError, ValueError):
        raise core.Error('حجم دفعة الإشعارات: قيمة ضمن الحد المسموح',field='batch')
    now = now or dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    send = provider or _local_test_provider
    sent = failed = 0
    rows = c.execute(
        "SELECT * FROM notify_outbox WHERE org=? AND status='queued' "
        'AND (next_attempt_at IS NULL OR next_attempt_at<=?) '
        'ORDER BY id LIMIT ?',
        (u['org'], now.isoformat(timespec='seconds'), batch)).fetchall()
    deadline = time.monotonic() + max(1, deadline_seconds)
    for index, row in enumerate(rows):
        if index and time.monotonic() >= deadline:
            break
        attempts = row['attempts'] + 1
        try:
            send(dict(row))
        except Exception as exc:  # provider failure: schedule retry or give up
            failed += 1
            if attempts >= MAX_ATTEMPTS:
                c.execute("UPDATE notify_outbox SET status='failed',attempts=?,"
                          'last_error=? WHERE org=? AND id=?',
                          (attempts, type(exc).__name__, u['org'], row['id']))
            else:
                nxt = now + dt.timedelta(minutes=5 * attempts)
                c.execute('UPDATE notify_outbox SET attempts=?,next_attempt_at=?,'
                          'last_error=? WHERE org=? AND id=?',
                          (attempts, nxt.isoformat(timespec='seconds'),
                           type(exc).__name__, u['org'], row['id']))
        else:
            sent += 1
            c.execute("UPDATE notify_outbox SET status='sent_local',attempts=?,"
                      'sent_at=?,last_error=? WHERE org=? AND id=?',
                      (attempts, now.isoformat(timespec='seconds'), '',
                       u['org'], row['id']))
    core.audit(c, u, 'notify.processed', {'sent': sent, 'failed': failed})
    return {'sent': sent, 'failed': failed}


def cancel(c, u, d):
    core.require(u, 'admin', 'hr')
    d = validation.payload(d)
    rid = validation.identifier(d)
    changed = c.execute("UPDATE notify_outbox SET status='cancelled' "
                        "WHERE org=? AND id=? AND status='queued'",
                        (u['org'], rid)).rowcount
    if changed != 1:
        raise core.Error('الرسالة غير متاحة للإلغاء')
    core.audit(c, u, 'notify.cancelled', {'id': rid})
    return rid


def snapshot(c, u):
    result = {'notify_channels': [], 'notify_templates': [], 'notify_outbox': []}
    if u['role'] not in ('admin', 'hr'):
        return result
    configured = {r['channel']: dict(r) for r in c.execute(
        'SELECT * FROM notify_channels WHERE org=?', (u['org'],))}
    result['notify_channels'] = [
        configured.get(ch, {'channel': ch, 'enabled': 0, 'provider': 'local_test',
                            'sender': ''}) for ch in CHANNELS]
    result['notify_templates'] = [dict(r) for r in c.execute(
        'SELECT * FROM notify_templates WHERE org=? ORDER BY channel,code', (u['org'],))]
    result['notify_outbox'] = [dict(r) for r in c.execute(
        'SELECT * FROM notify_outbox WHERE org=? ORDER BY id DESC LIMIT 100',
        (u['org'],))]
    return result

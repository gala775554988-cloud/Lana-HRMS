"""Per-employee activation codes.

Owner direction: an employee's username IS their identity number, so each
identity opens only its own file. The first password is NOT the identity
(that would make username == password); it is a random code issued for
that one account only, shown inside the system to the system admin alone
so he can hand it secretly to its owner. It stops working after the
forced first-login password change.
"""
import secrets

import core
import data_crypto
import validation

SCHEMA = '''
CREATE TABLE IF NOT EXISTS activation_codes(org INTEGER NOT NULL,user_id INTEGER NOT NULL REFERENCES users(id),cipher BLOB,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,used_at TEXT,PRIMARY KEY(org,user_id));
'''

_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'


def _code():
    # Owner direction: short and easy to type — 6 characters, letters and
    # digits, no look-alikes (alphabet excludes I/L/O/0/1). Still per-account,
    # single-use (stops at the forced password change) and login attempts
    # are rate-limited/locked, which bounds guessing.
    return ''.join(secrets.choice(_ALPHABET) for _ in range(6))


def _ctx(org, user_id):
    return f'activation/{org}/{user_id}'


def identity_of(c, org, employee):
    """Decrypted identity number for an employee, or ''."""
    try:
        c.execute('SAVEPOINT madar_act')
        try:
            row = c.execute(
                'SELECT identity_cipher FROM employee_details '
                'WHERE org=? AND employee=?', (org, employee)).fetchone()
        except Exception:
            c.execute('ROLLBACK TO madar_act')
            c.execute('RELEASE madar_act')
            return ''
        c.execute('RELEASE madar_act')
    except Exception:
        return ''
    if row and row[0]:
        try:
            return data_crypto.open_envelope(
                bytes(row[0]),
                f'employee-details/{org}/{employee}/identity_number'
            ).decode()
        except Exception:
            pass
    # Imported employees keep identity in private_employee_fields.
    for kind in ('national_id', 'residency_id'):
        try:
            c.execute('SAVEPOINT madar_act_p')
            try:
                prow = c.execute(
                    'SELECT cipher FROM private_employee_fields '
                    'WHERE org=? AND employee=? AND kind=?',
                    (org, employee, kind)).fetchone()
            except Exception:
                c.execute('ROLLBACK TO madar_act_p')
                c.execute('RELEASE madar_act_p')
                continue
            c.execute('RELEASE madar_act_p')
        except Exception:
            continue
        if prow and prow[0]:
            for ctx in (f'private/{org}/{employee}/{kind}',
                        f'private/{org}/{employee}/national_id',
                        f'private/{org}/{employee}/residency_id',
                        f'employee-details/{org}/{employee}/identity_number'):
                try:
                    return data_crypto.open_envelope(
                        bytes(prow[0]), ctx).decode()
                except Exception:
                    continue
    return ''


def issue(c, actor, user):
    """Set a fresh random first password for one account; return the code."""
    code = _code()
    c.execute('UPDATE users SET password=?,must_change_password=1 WHERE id=?',
              (core.activation_code_hash(code), user['id']))
    c.execute('DELETE FROM sessions WHERE user_id=?', (user['id'],))
    cipher = data_crypto.seal(code.encode(), _ctx(user['org'], user['id']))
    c.execute(
        'INSERT INTO activation_codes(org,user_id,cipher) VALUES (?,?,?) '
        'ON CONFLICT(org,user_id) DO UPDATE SET cipher=excluded.cipher,'
        'created_at=CURRENT_TIMESTAMP,used_at=NULL',
        (user['org'], user['id'], cipher))
    if actor is not None:
        core.audit(c, actor, 'user.activation_issued', {'id': user['id']})
    return code


def mark_used(c, user):
    try:
        c.execute('SAVEPOINT madar_act_used')
        try:
            c.execute('UPDATE activation_codes SET cipher=NULL,'
                      'used_at=CURRENT_TIMESTAMP WHERE org=? AND user_id=?',
                      (user['org'], user['id']))
        except Exception:
            c.execute('ROLLBACK TO madar_act_used')
        c.execute('RELEASE madar_act_used')
    except Exception:
        pass


def can_manage(c, actor):
    if actor['role'] == 'admin':
        return True
    import permissions
    return permissions.has(c, actor, 'accounts.manage')


def _scope_allows(c, actor, employee):
    """accounts.manage grant scope is enforced, not just its presence."""
    if actor['role'] == 'admin':
        return True
    import permissions
    scope = permissions.grants_for(c, actor).get('accounts.manage')
    if scope == 'all':
        return True
    if scope == 'own':
        return actor['employee'] == employee
    if scope == 'team':
        import role_scope
        ids = role_scope.scope_employee_ids(c, actor, permission='accounts.manage')
        return ids is None or employee in ids
    return False


def _target(c, actor, d):
    if not can_manage(c, actor):
        raise core.Error('لا تملك الصلاحية')
    employee = validation.identifier(validation.payload(d))
    if not _scope_allows(c, actor, employee):
        raise core.Error('هذا الموظف خارج نطاق صلاحية بيانات الحسابات')
    user = c.execute('SELECT * FROM users WHERE org=? AND employee=?',
                     (actor['org'], employee)).fetchone()
    if not user:
        raise core.Error('لا يوجد حساب دخول لهذا الموظف بعد')
    if actor['role'] != 'admin':
        # A scoped accounts.manage grantee must never reset/reveal the
        # credentials of a higher-privilege account (admin/hr_manager).
        target_role = user['system_role'] if 'system_role' in user.keys() else None
        if target_role in ('admin', 'hr_manager') or user['role'] == 'admin':
            raise core.Error('بيانات حسابات الإدارة العليا لمدير النظام فقط')
    return user


def _reauth(c, actor, d):
    """Activation codes are credentials: reveal/regenerate re-confirm
    the actor's own password and MFA factor, like set_password."""
    if not core.verify(d.get('confirm_password') or '', actor['password']):
        raise core.Error('أعد تأكيد كلمة سرك الحالية قبل عرض الرمز أو إصداره')
    import mfa
    if not mfa.verify_factor(c, actor, d.get('code')):
        raise core.Error('رمز المصادقة غير صحيح')


def reveal(c, actor, d):
    """Pending code for one employee account (admin / scoped grantee)."""
    user = _target(c, actor, d)
    _reauth(c, actor, d)
    row = c.execute('SELECT cipher,used_at FROM activation_codes '
                    'WHERE org=? AND user_id=?',
                    (actor['org'], user['id'])).fetchone()
    if row and row[0] and not row[1]:
        code = data_crypto.open_envelope(
            row[0], _ctx(actor['org'], user['id'])).decode()
        core.audit(c, actor, 'user.activation_revealed', {'id': user['id']})
        return {'code': code, 'pending': True}
    return {'code': '', 'pending': False,
            'note': 'فعّل حسابه وغيّر كلمة السر؛ لا يوجد رمز معلّق. '
                    'استخدم «إصدار رمز جديد» عند الحاجة لإعادة التفعيل.'}


def regenerate(c, actor, d):
    """Invalidate the old code/password, issue a new one (reauth required)."""
    user = _target(c, actor, d)
    _reauth(c, actor, d)
    code = issue(c, actor, user)
    return {'code': code, 'pending': True}


def migrate_identity_usernames(c):
    """Rename employee accounts to their identity number.

    Accounts still on their temporary password (must_change_password=1)
    also get a fresh random activation code, because the old temporary
    password was the identity itself. Accounts that already chose their
    own password keep it; only the username changes. Idempotent.
    Returns (renamed, reissued).
    """
    renamed = reissued = 0
    skipped = {'unreadable': 0, 'clash': 0, 'digit_lengths': {}}
    rows = c.execute(
        'SELECT * FROM users WHERE employee IS NOT NULL').fetchall()
    for user in rows:
        identity = identity_of(c, user['org'], user['employee']).strip()
        digits = ''.join(ch for ch in identity if ch.isdigit())
        if len(digits) == 9 and len(identity) == 9:
            identity = '0' + identity  # owner: complete 9-digit IDs
        if not identity or len(identity) < 8:
            skipped['unreadable'] += 1
            key = str(len(identity))
            skipped['digit_lengths'][key] = \
                skipped['digit_lengths'].get(key, 0) + 1
            continue
        if user['username'] != identity:
            clash = c.execute(
                'SELECT id FROM users WHERE username=? AND id<>?',
                (identity, user['id'])).fetchone()
            if clash:
                skipped['clash'] += 1
                continue
            c.execute('UPDATE users SET username=? WHERE id=?',
                      (identity, user['id']))
            c.execute('DELETE FROM sessions WHERE user_id=?', (user['id'],))
            renamed += 1
            user = c.execute('SELECT * FROM users WHERE id=?',
                             (user['id'],)).fetchone()
        pending = c.execute(
            'SELECT 1 FROM activation_codes WHERE org=? AND user_id=? '
            'AND cipher IS NOT NULL AND used_at IS NULL',
            (user['org'], user['id'])).fetchone()
        if user['must_change_password'] and not pending:
            issue(c, None, user)
            reissued += 1
    if renamed or reissued or skipped['unreadable'] or skipped['clash']:
        admin = c.execute(
            "SELECT * FROM users WHERE role='admin' ORDER BY id LIMIT 1"
        ).fetchone()
        if admin:
            core.audit(c, admin, 'user.identity_username_migration',
                       {'renamed': renamed, 'reissued': reissued,
                        'skipped': skipped})
    return renamed, reissued


def account_info(c, actor, employee_id):
    """Account section for the employee file (admin / accounts.manage)."""
    if not can_manage(c, actor) or not _scope_allows(c, actor, employee_id):
        return None
    user = c.execute('SELECT * FROM users WHERE org=? AND employee=?',
                     (actor['org'], employee_id)).fetchone()
    if not user:
        return {'exists': False}
    if actor['role'] != 'admin':
        target_role = user['system_role'] if 'system_role' in user.keys() else None
        if target_role in ('admin', 'hr_manager') or user['role'] == 'admin':
            return None
    pending = c.execute(
        'SELECT 1 FROM activation_codes WHERE org=? AND user_id=? '
        'AND cipher IS NOT NULL AND used_at IS NULL',
        (actor['org'], user['id'])).fetchone()
    disabled = c.execute(
        'SELECT disabled FROM account_controls WHERE org=? AND user_id=?',
        (actor['org'], user['id'])).fetchone()
    core.audit(c, actor, 'user.account_viewed', {'id': user['id']})
    return {'exists': True, 'username': user['username'],
            'must_change_password': bool(user['must_change_password']),
            'activation_pending': bool(pending),
            'disabled': bool(disabled and disabled[0])}


def info(c, actor, d):
    employee = validation.identifier(validation.payload(d))
    result = account_info(c, actor, employee)
    if result is None:
        raise core.Error('لا تملك الصلاحية')
    return result


def set_password(c, actor, d):
    """Admin/grantee sets a new password for an employee account.

    The current password can never be shown (stored hashed); setting a
    new one requires re-confirming the actor's own password (and MFA
    code when enabled), ends the employee's sessions, and forces a
    change at next login so only the owner keeps the final password.
    """
    user = _target(c, actor, d)
    if user['id'] == actor['id']:
        raise core.Error('غيّر كلمة سرك من إعدادات حسابك')
    if not core.verify(d.get('confirm_password') or '', actor['password']):
        raise core.Error('أعد تأكيد كلمة سرك الحالية قبل التعديل')
    import mfa
    if not mfa.verify_factor(c, actor, d.get('code')):
        raise core.Error('رمز المصادقة غير صحيح')
    new = d.get('new_password')
    if not isinstance(new, str) or not 12 <= len(new) <= 1024:
        raise core.Error('كلمة المرور الجديدة من 12 حرفًا على الأقل')
    if new == user['username']:
        raise core.Error('لا تجعل كلمة السر هي رقم الهوية نفسه')
    c.execute('UPDATE users SET password=?,must_change_password=1 WHERE id=?',
              (core.password_hash(new), user['id']))
    c.execute('DELETE FROM sessions WHERE user_id=?', (user['id'],))
    mark_used(c, user)
    core.audit(c, actor, 'user.password_set_by_admin', {'id': user['id']})
    return {'ok': True}

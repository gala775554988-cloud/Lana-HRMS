"""بذرة بيانات اصطناعية محلية للانا HR الجديد — لا بيانات حقيقية.

الاستخدام:
  MADAR_DB=/tmp/lana-hr.db python seed_synthetic.py /tmp/lana-hr-credentials.txt
كلمات المرور تولَّد عشوائيًا وتُكتب في ملف بصلاحية 600 خارج المستودع؛
لا تُطبع في السجلات. إعادة التوليد: احذف قاعدة البيانات المحلية وملف
الاعتماد ثم أعد التشغيل.
"""
import os
import secrets
import sys

import core
import hospitals

ROLES = [('admin', 'admin', None), ('hr-manager', 'hr_manager', None),
         ('hr', 'hr', None), ('finance', 'finance', None),
         ('payroll', 'payroll', None)]


def main():
    cred_path = sys.argv[1] if len(sys.argv) > 1 else \
        '/tmp/lana-hr-credentials.txt'
    db = os.environ.get('MADAR_DB', '/tmp/lana-hr-synthetic.db')
    passwords = {name: secrets.token_urlsafe(18) for name, _, _ in ROLES}
    passwords['manager-a'] = secrets.token_urlsafe(18)
    passwords['employee-a'] = secrets.token_urlsafe(18)
    core.bootstrap(db, 'admin', passwords['admin'])
    with core.connect(db) as c:
        core.set_context(c, system=True)
        admin = c.execute("SELECT * FROM users WHERE username='admin'") \
            .fetchone()
        c.execute('UPDATE organizations SET name=? WHERE id=?',
                  ('لانا HR', admin['org']))
        emp = {}
        for key, name in [('mgr_a', 'مدير مستشفى أ الوهمي'),
                          ('emp_a', 'موظف أ الوهمي'),
                          ('mgr_b', 'مدير مستشفى ب الوهمي'),
                          ('emp_b', 'موظف ب الوهمي')]:
            emp[key] = core.add_employee(c, admin, {
                'number': key.upper(), 'name': name,
                'department': 'التمريض', 'base': 600000})
        ha = hospitals.create(c, admin, {
            'code': 'HOSP-A', 'name': 'مستشفى وهمي أ', 'city': 'الرياض',
            'manager_employee': emp['mgr_a'], 'beds': 40, 'capacity': 60,
            'odoo_branch_ref': 'ODOO-BRANCH-A'})['id']
        hb = hospitals.create(c, admin, {
            'code': 'HOSP-B', 'name': 'مستشفى وهمي ب', 'city': 'جدة',
            'manager_employee': emp['mgr_b'], 'beds': 25})['id']
        da = hospitals.department_create(c, admin, {
            'hospital': ha, 'name': 'غسيل الكلى'})['id']
        hospitals.department_create(c, admin, {
            'hospital': ha, 'name': 'التمريض'})
        db_ = hospitals.department_create(c, admin, {
            'hospital': hb, 'name': 'الطوارئ'})['id']
        for key in ('mgr_a', 'emp_a'):
            hospitals.assign(c, admin, {'employee': emp[key],
                                        'hospital': ha,
                                        'hospital_department': da})
        for key in ('mgr_b', 'emp_b'):
            hospitals.assign(c, admin, {'employee': emp[key],
                                        'hospital': hb,
                                        'hospital_department': db_})
        for username, role, _ in ROLES[1:]:
            core.add_user(c, admin, {'username': username,
                                     'password': passwords[username],
                                     'role': role})
        core.add_user(c, admin, {'username': 'manager-a',
                                 'password': passwords['manager-a'],
                                 'role': 'manager',
                                 'employee': emp['mgr_a']})
        core.add_user(c, admin, {'username': 'employee-a',
                                 'password': passwords['employee-a'],
                                 'role': 'employee',
                                 'employee': emp['emp_a']})
        # حسابات اصطناعية محلية فقط: بلا بوابة تغيير أول دخول للتجربة
        c.execute('UPDATE users SET must_change_password=0')
        c.commit()
    fd = os.open(cred_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        for name, password in passwords.items():
            f.write(f'{name}\t{password}\n')
    print(f'زرعت بيانات اصطناعية: مستشفيان وهميان، 4 موظفين وهميين، '
          f'{len(passwords)} حسابات أدوار. الاعتماد في {cred_path} (600)')


if __name__ == '__main__':
    main()

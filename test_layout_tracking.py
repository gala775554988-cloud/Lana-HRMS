import tempfile, unittest
from pathlib import Path
import core, approvals

ROOT = Path(__file__).parent

class LayoutTrackingTest(unittest.TestCase):
    def test_no_nested_grid_in_loan_cell_and_stable_columns(self):
        app = (ROOT / 'static/app.js').read_text()
        self.assertIn('data-loan-schedule', app)
        self.assertNotIn('<details><summary>عرض', app)
        self.assertIn('أين يقف الطلب', app)
        self.assertIn('requestTrack', app)
        css = (ROOT / 'static/app.css').read_text()
        self.assertIn('.grid-cell{overflow-wrap:break-word;word-break:normal}', css)
        self.assertIn('.grid-cell .data-grid .grid-row', css)
        ui = (ROOT / 'static/ui.js').read_text()
        self.assertIn('minmax(7.5rem,1fr)', ui)

    def test_tracking_names_current_and_next_holder(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / 'db'
        core.bootstrap(path, 'admin', 'very-long-password')
        c = core.connect(path)
        admin = c.execute('SELECT * FROM users').fetchone()
        # Minimal org employees/users for a routed loan case.
        org = admin['org']
        ids = {}
        for name in ('الموظف', 'المدير', 'المالية'):
            ids[name] = c.execute(
                "INSERT INTO employees(org,number,name,department,base,allowance) VALUES (?,?,?,?,0,0)",
                (org, name, name, 'قسم')).lastrowid
        def user(username, role, emp):
            return c.execute(
                "INSERT INTO users(org,username,password,role,employee) VALUES (?,?,?,?,?)",
                (org, username, 'x', role, emp)).lastrowid
        emp_u = user('emp1', 'employee', ids['الموظف'])
        mgr_u = user('mgr1', 'employee', ids['المدير'])
        fin_u = user('fin1', 'finance', ids['المالية'])
        loan = c.execute(
            "INSERT INTO loans(org,employee,principal,months,first_period,reason,status,created_by) VALUES (?,?,?,?,?,?,'pending',?)",
            (org, ids['الموظف'], 500000, 5, '2026-12', 'ضروريه', emp_u)).lastrowid
        c.execute("INSERT INTO org_assignments(org,employee,position,manager) VALUES (?,?,NULL,?)",
                  (org, ids['الموظف'], ids['المدير'])) if False else None
        # org_assignments may require position; insert case directly instead.
        case = c.execute(
            "INSERT INTO approval_cases(org,kind,target,employee,creator,manager) VALUES (?,'loan',?,?,?,?)",
            (org, loan, ids['الموظف'], emp_u, ids['المدير'])).lastrowid
        c.commit()
        me = c.execute('SELECT * FROM users WHERE id=?', (emp_u,)).fetchone()
        snap = approvals.snapshot(c, me)
        item = next(x for x in snap['approval_cases'] if x['id'] == case)
        self.assertIn('المدير', item['tracking']['current_holder'])
        self.assertEqual(item['tracking']['next_holder'], 'المالية')
        self.assertEqual(item['tracking']['steps'][0]['state'], 'current')
        self.assertEqual(item['tracking']['creator_name'], 'الموظف')

if __name__ == '__main__':
    unittest.main()

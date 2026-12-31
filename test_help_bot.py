"""Help bot: Arabic KB search, scope refusal, permission-aware answers."""
import json
import pathlib
import shutil
import subprocess
import unittest

import role_scope

ROOT = pathlib.Path(__file__).parent


@unittest.skipUnless(shutil.which("node"), "node required")
class HelpBotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        script = """
const B = require('./static/help-bot.js');
const all = %s;
const employee = %s;
const ask = (q, pages) => { const a = B.answer(q, pages || all);
  return {kind: a.kind, id: a.entry && a.entry.id, page: a.entry && a.entry.page,
          canOpen: !!a.canOpen, owner: a.entry && a.entry.owner}; };
console.log(JSON.stringify({
  entries: B.KB.length,
  pages: [...new Set(B.KB.map(e => e.page))],
  add: ask('كيف اضيف موظف'),
  role: ask('ابي اغير دور موظف'),
  payroll: ask('وين الرواتب'),
  leave: ask('شلون اطلب اجازه'),
  hide: ask('كيف اخفي صفحه عن الموظفين'),
  grant: ask('ابي امنح صلاحيه بصمه لموظف'),
  custom: ask('كيف انشئ طلب مخصص'),
  password: ask('نسيت كلمة السر'),
  mfa: ask('كيف افعل المصادقة الثنائية والباركود'),
  iban: ask('وين ايبان الموظف'),
  approve: ask('كيف اعتمد طلب'),
  supervisor: ask('ماذا يرى المشرف'),
  weather: ask('وش الطقس اليوم'),
  cooking: ask('كيف اطبخ كبسه'),
  nonsense: ask('xyzabc'),
  employeePayroll: ask('كيف احضر مسير الرواتب', employee),
  employeeLeave: ask('كيف اطلب اجازة', employee),
  suggestions: Object.keys(B.SUGGESTIONS),
}));
""" % (json.dumps(list(role_scope.ALL_PAGES)),
       json.dumps(list(role_scope.PERSONA_PAGES["employee"])))
        out = subprocess.run(["node", "-e", script], cwd=ROOT,
                             capture_output=True, text=True, timeout=60)
        assert out.returncode == 0, out.stderr
        cls.r = json.loads(out.stdout)

    def test_kb_covers_every_page(self):
        self.assertGreaterEqual(self.r["entries"], 60)
        self.assertEqual(set(role_scope.ALL_PAGES), set(self.r["pages"]))

    def test_dialect_questions(self):
        cases = {"add": "add-employee", "role": "set-role",
                 "payroll": "payroll-run", "leave": "leave",
                 "hide": "visibility-matrix", "grant": "grants",
                 "custom": "custom-request-create",
                 "password": "change-password", "mfa": "mfa",
                 "iban": "banking", "approve": "approvals",
                 "supervisor": "role-visibility"}
        for key, expected in cases.items():
            with self.subTest(key=key):
                self.assertEqual("answer", self.r[key]["kind"])
                self.assertEqual(expected, self.r[key]["id"])
                self.assertTrue(self.r[key]["canOpen"])

    def test_out_of_scope_refused(self):
        self.assertEqual("offtopic", self.r["weather"]["kind"])
        self.assertEqual("offtopic", self.r["cooking"]["kind"])
        self.assertEqual("unknown", self.r["nonsense"]["kind"])

    def test_permission_aware(self):
        self.assertEqual("answer", self.r["employeePayroll"]["kind"])
        self.assertFalse(self.r["employeePayroll"]["canOpen"])
        self.assertIn("المالية", self.r["employeePayroll"]["owner"])
        self.assertTrue(self.r["employeeLeave"]["canOpen"])

    def test_suggestions_per_role(self):
        self.assertEqual(
            {"employee", "supervisor", "manager", "hr", "finance",
             "payroll", "admin"},
            set(self.r["suggestions"]))

    def test_wired_into_guide_dialog(self):
        ui = (ROOT / "static" / "ui.js").read_text()
        index = (ROOT / "index.html").read_text()
        self.assertIn("MadarHelpBot", ui)
        self.assertIn("خذني هناك", ui)
        # Speed: help bot loads lazily on first open, not on login page.
        self.assertNotIn('<script src="/static/help-bot.js', index)
        self.assertIn('ensureHelpBot', (ROOT / "static" / "ui.js").read_text())


if __name__ == "__main__":
    unittest.main()

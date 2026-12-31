"""Add-employee feedback: inline validation, server-error mapping, success.

Static contract checks on the shipped JS plus the server behaviours the
form relies on (duplicate identity is refused with a field-mappable
message; a full create returns number + account flag). Synthetic only.
"""
import os
import tempfile
from unittest.mock import patch
import unittest
from pathlib import Path

import core
import employee_details
from test_employee_details import KEYS, payload

ROOT = Path(__file__).parent


class AddFeedbackStaticTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.form = (ROOT / "static/employee-form.js").read_text()
        cls.app = (ROOT / "static/app.js").read_text()
        cls.css = (ROOT / "static/app.css").read_text()

    def test_form_has_inline_validation_and_summary(self):
        for needle in ("novalidate", "data-form-errors", "function validate",
                       "function showErrors", "field-invalid", "field-error",
                       "scrollIntoView", "section.open = true"):
            self.assertIn(needle, self.form)

    def test_validation_is_bilingual_and_mirrors_server(self):
        for needle in ("Arabic name is required", "Department is required",
                       "must be 10 digits", "Invalid Saudi IBAN",
                       "الاسم بالعربية مطلوب", "القسم مطلوب"):
            self.assertIn(needle, self.form)

    def test_server_errors_map_to_fields(self):
        self.assertIn("function serverError", self.form)
        self.assertIn("مسجل لموظف آخر", self.form)
        self.assertIn("EmployeeForm.serverError(form,err)", self.app)

    def test_busy_state_and_success_banner(self):
        self.assertIn("جارٍ الحفظ…", self.form)
        self.assertIn("Saving…", self.form)
        for needle in ("showEmployeeAdded", "تمت إضافة الموظف بنجاح",
                       "Employee added successfully", "عرض ملف الموظف",
                       "إضافة موظف آخر", "activation/reveal"):
            self.assertIn(needle, self.app)
        self.assertIn(".employee-added-banner", self.css)
        self.assertIn(".form-error-summary", self.css)


class AddFeedbackServerTest(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, KEYS); self.env.start(); self.addCleanup(self.env.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.db"
        core.bootstrap(self.path, "admin-x", "synthetic-password-only")
        self.c = core.connect(self.path)
        self.addCleanup(self.c.close)
        self.addCleanup(self.tmp.cleanup)
        self.admin = self.c.execute("SELECT * FROM users").fetchone()

    def test_create_returns_number_and_account(self):
        r = employee_details.create(self.c, self.admin, payload())
        self.assertTrue(r["number"])
        self.assertTrue(r["account_created"])

    def test_duplicate_identity_message_is_field_mappable(self):
        employee_details.create(self.c, self.admin, payload())
        with self.assertRaises(core.Error) as ctx:
            employee_details.create(self.c, self.admin, payload())
        self.assertIn("مسجل لموظف آخر", str(ctx.exception))

    def test_missing_name_or_department_refused(self):
        bad = payload()
        bad["name_ar"] = ""
        bad["department"] = ""
        with self.assertRaises(core.Error):
            employee_details.create(self.c, self.admin, bad)


if __name__ == "__main__":
    unittest.main()

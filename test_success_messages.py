"""Item 14: a named success message after every operation.

Static contract over the shipped JS: every bind()/action() mutation path
(app + on-demand views, including the dynamic training/discipline and
documents-decide expansions) must resolve through the central
successMessages map in static/app.js to an Arabic message naming the
operation, each with an English entry in the i18n dictionary, and no
generic "saved/status updated" message may come back. Direct (non
bind/action) mutations keep their own named messages, pinned below.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).parent
STATIC = ROOT / "static"
VIEW_FILES = sorted((STATIC / "views").glob("*.js"))
MUTATION_FILES = [STATIC / "app.js", *VIEW_FILES]

# Paths built dynamically at the call site; each expansion is a real
# mutation and must carry its own named message in the map.
DYNAMIC_PATHS = {
    "training/close", "training/decide", "training/complete",
    "training/plan_review", "training/enroll", "training/submit",
    "training/plan_submit",
    "discipline/respond", "discipline/propose", "discipline/review",
    "documents/decide", "documents/letter/decide",
}
DYNAMIC_PREFIXES = {"training/", "discipline/"}


def read(path):
    return path.read_text(encoding="utf-8")


class SuccessMessagesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = read(STATIC / "app.js")
        block = cls.app.split("/*success-messages-start*/")[1]
        cls.block = block.split("/*success-messages-end*/")[0]
        cls.map_keys = set(re.findall(r"'([a-z][a-z0-9/_-]*)':", cls.block))
        cls.messages = [
            m for m in re.findall(r"'([^']+)'", cls.block)
            if re.search(r"[\u0600-\u06ff]", m)
        ]
        cls.dictionary = "".join(
            read(STATIC / name)
            for name in ("ui-data.js", "i18n-1.js", "i18n-2.js", "i18n-3.js")
        )

    def test_bind_and_action_resolve_named_messages(self):
        self.assertIn("msg(success||successMessage(path,data))", self.app)
        self.assertEqual(
            self.app.count("msg(success||successMessage(path,data))"), 2,
            "both bind() and action() must announce the named message",
        )
        # Errors stay specific: the catch paths still show the server text.
        self.assertIn("catch(e){msg(e.message)}", self.app)

    def test_every_mutation_path_is_mapped(self):
        used = set()
        calls = 0
        for path in MUTATION_FILES:
            text = read(path)
            binds = re.findall(
                r"\bbind\('[^']+'(?:\+[^,]+)?\s*,\s*'([^']+)'", text)
            actions = re.findall(r"\baction\('([^']+)'", text)
            calls += len(binds) + len(actions)
            used |= set(binds) | set(actions)
        self.assertGreaterEqual(calls, 170, "mutation call sites audited")
        missing = used - DYNAMIC_PREFIXES - self.map_keys
        self.assertEqual(missing, set(),
                         f"mutation paths without a named success message: {missing}")
        self.assertTrue(DYNAMIC_PATHS <= self.map_keys,
                        f"dynamic expansions unmapped: {DYNAMIC_PATHS - self.map_keys}")
        self.assertGreaterEqual(len(self.map_keys), 170)

    def test_dynamic_call_sites_still_exist(self):
        people = read(STATIC / "views" / "people.js")
        self.assertIn("action('training/'+", people)
        self.assertIn("action('discipline/'+path", people)
        self.assertIn("'documents/decide'", self.app)
        self.assertIn("'documents/letter/decide'", self.app)

    def test_messages_name_the_operation_and_are_translated(self):
        self.assertGreaterEqual(len(self.messages), 200)
        for message in self.messages:
            # msg() styles ^(تم|حُفظ) as success; every message must qualify
            # and name its operation rather than a bare generic confirmation.
            self.assertTrue(message.startswith("تم"), message)
            self.assertGreaterEqual(len(message.split()), 3, message)
            self.assertIn(f'"{message}"', self.dictionary,
                          f"no English i18n entry for: {message}")

    def test_no_generic_success_messages(self):
        for path in [STATIC / "app.js", STATIC / "ui.js", *VIEW_FILES]:
            text = read(path)
            for generic in ("تم الحفظ بنجاح", "تم تحديث الحالة",
                            "تم تحديث أمان الحساب"):
                self.assertNotIn(generic, text, f"{generic} back in {path.name}")

    def test_direct_mutations_keep_named_messages(self):
        pinned = {
            "app.js": [
                "تمت إضافة الموظف بنجاح",          # employee-added banner
                "تم إرسال الوثيقة للمراجعة",        # documents/upload
                "تم حفظ ملف الموظف",               # employees/update
                "تمت إضافة العمل الإضافي",          # overtime override
                "تم بدء إعداد المصادقة الثنائية",   # account/mfa/start
                "تم تفعيل المصادقة الثنائية",       # account/mfa/confirm
                "تم تجديد رموز الاسترداد",          # account/mfa/recovery
                "تم تغيير كلمة المرور",             # account/password
                "تم إنهاء الجلسات الأخرى",          # account/sessions/revoke
            ],
            "ui.js": [
                "تم حفظ تفضيلات العرض",             # ui/preferences form
                "حُفظت تفضيلات العرض",              # queued preferences announce
                "تم حفظ هوية المنشأة",              # ui/brand
                "تم تغيير اللغة",                   # language toggle
                "تم تصدير البيانات إلى Excel",      # ui/export download
                'notify(text("تم إرسال بلاغك"))',   # problem-reports/submit
                "تم تعيين كلمة المرور؛ سيغيّرها الموظف أول دخول",
            ],
            "views/reports.js": ["تم تنزيل تقرير Excel"],
            "views/workflows.js": ["تمت المعاينة، راجع السجلات قبل الاعتماد"],
            "views/administration.js": [
                "تم تحديث حالة الحساب؛ الجلسات السابقة لا تُستعاد",
                "تم تطبيق الدور على",               # bulk roles/set with count
            ],
        }
        for name, needles in pinned.items():
            text = read(STATIC / name)
            for needle in needles:
                self.assertIn(needle, text, f"{needle} missing from {name}")
                # The employee-added banner is bilingual inline and the
                # bulk-role message carries a count, so neither can be an
                # exact dictionary key; both are pinned above as-is.
                exempt = {"تمت إضافة الموظف بنجاح", "تم تطبيق الدور على"}
                if needle not in exempt and len(needle.split()) >= 3 \
                        and not needle.startswith("notify("):
                    self.assertIn(f'"{needle}"', self.dictionary,
                                  f"no English i18n entry for: {needle}")


if __name__ == "__main__":
    unittest.main()

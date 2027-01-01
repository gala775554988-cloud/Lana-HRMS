"""Regression tests for the 2026-12-26 audit fixes (security + UI).

Covers S1 (append-only audit grants), S2 (official-mode audit sealing),
S7 (active-content PDF rejection), S8 (CSV formula injection), UI3
(finance/payroll personal-field masking), UI5 (saas menu flag) and
static checks for UI1/UI2/UI8/UI10 plus mandatory rejection reasons.
Live PostgreSQL proof lives in test_postgres_migration /
test_postgres_rls_live (skipped without a disposable DSN).
"""
import base64
import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import core
import documents
import employee_details
import postgres_rls
import role_scope
import statutory_exports
from test_employee_details import payload

ROOT = Path(__file__).resolve().parent
KEYS = {'MADAR_DATA_KEYS': '{"t1":"%s"}' % base64.b64encode(
    b'0123456789abcdef0123456789abcdef').decode(),
    'MADAR_DATA_ACTIVE_KEY': 't1'}


class AuditGrantsInstall(unittest.TestCase):
    """S1: install() revokes UPDATE/DELETE on audit tables after the
    blanket grant, only for tables that exist."""

    def install_statements(self, tables):
        statements = []

        class FakeConnection:
            def execute(self, sql, *args):
                statements.append(sql)
                if 'information_schema.columns' in sql:
                    return [(t, 'org') for t in tables]
                return []

        postgres_rls.install(FakeConnection())
        return statements

    def test_revoke_after_blanket_grant(self):
        statements = self.install_statements(
            ['audit', 'audit_proofs', 'employees'])
        grant = statements.index(
            'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN '
            'SCHEMA public TO madar_app')
        for table in ('audit', 'audit_proofs'):
            revoke = statements.index(
                f'REVOKE UPDATE, DELETE ON "{table}" FROM madar_app')
            self.assertGreater(revoke, grant, table)

    def test_missing_audit_proofs_is_skipped(self):
        statements = self.install_statements(['audit', 'employees'])
        self.assertIn('REVOKE UPDATE, DELETE ON "audit" FROM madar_app',
                      statements)
        self.assertFalse(any('audit_proofs' in s and 'REVOKE' in s
                             for s in statements))


class OfficialAuditSealing(unittest.TestCase):
    """S2: official mode without configured audit keys derives them and
    actually seals audit rows; malformed independent keys refuse."""

    def run_official(self, extra_env, script):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith('MADAR_')}
        env.update({
            'MADAR_ENV': 'official',
            'MADAR_OFFICIAL_SECRET': 'synthetic-official-secret-2026',
            'DATABASE_URL': 'postgresql://unused.invalid/db',
        })
        env.update(extra_env)
        return subprocess.run(
            [sys.executable, '-c', script], cwd=ROOT, env=env,
            capture_output=True, text=True, timeout=120)

    def test_official_without_keys_seals_audit(self):
        script = (
            "import tempfile, os, json\n"
            "import api.index\n"  # _prepare_env derives audit keys
            "assert os.environ.get('MADAR_AUDIT_KEYS')\n"
            "assert os.environ.get('MADAR_AUDIT_ACTIVE_KEY')\n"
            "import core, enterprise_security\n"
            "tmp = tempfile.mkdtemp()\n"
            "db = os.path.join(tmp, 't.db')\n"
            "core.initialize(db)\n"
            "core.bootstrap(db, 'admin', 'initial-long-password')\n"
            "c = core.connect(db)\n"
            "u = c.execute('SELECT * FROM users').fetchone()\n"
            "core.audit(c, u, 'test.official_seal', {'ok': True})\n"
            "c.commit()\n"
            "print(json.dumps(enterprise_security.verify_audit(c, u['org'])))\n"
        )
        result = self.run_official({}, script)
        self.assertEqual(result.returncode, 0, result.stderr)
        verdict = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertTrue(verdict['enabled'], verdict)
        self.assertTrue(verdict['valid'], verdict)
        self.assertEqual(verdict['unsealed'], 0, verdict)
        self.assertGreaterEqual(verdict['verified'], 1, verdict)

    def test_official_malformed_keys_refuse_startup(self):
        result = self.run_official(
            {'MADAR_AUDIT_KEYS': '{"x":"aGk="}',
             'MADAR_AUDIT_ACTIVE_KEY': 'missing'},
            "import api.index\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('MADAR_AUDIT_KEYS', result.stderr)

    def test_official_independent_keys_kept(self):
        key = base64.b64encode(b'k' * 32).decode()
        script = (
            "import os, json\n"
            "import api.index\n"
            "print(os.environ['MADAR_AUDIT_ACTIVE_KEY'])\n"
            "print(sorted(json.loads(os.environ['MADAR_AUDIT_KEYS'])))\n"
        )
        result = self.run_official(
            {'MADAR_AUDIT_KEYS': json.dumps({'mine': key}),
             'MADAR_AUDIT_ACTIVE_KEY': 'mine'}, script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('mine', result.stdout)


class CsvFormulaInjection(unittest.TestCase):
    """S8: text cells starting with = + - @ (or tab/CR) are quoted."""

    def test_dangerous_cells_prefixed(self):
        content = statutory_exports._csv(
            ['name', 'amount'],
            [['=2+5', 100], ['+cmd', -50], ['-cmd', 0], ['@SUM(A1)', 1],
             ['\t=cmd', 2], ['\r@cmd', 3], [' =cmd', 4],
             ['موظف عادي', 5], ['a=b', 6]])
        rows = list(csv.reader(io.StringIO(content)))
        self.assertEqual(rows[0], ['name', 'amount'])
        for row in rows[1:8]:
            self.assertTrue(row[0].startswith("'"), row)
        self.assertEqual(rows[8][0], 'موظف عادي')
        self.assertEqual(rows[9][0], 'a=b')
        # Numeric cells (including negatives) stay numeric.
        self.assertEqual(rows[2][1], '-50')


class ActivePdf(unittest.TestCase):
    """S7: decode_pdf refuses active content, accepts a plain PDF.
    flexible.py shares decode_pdf, so its attachments are covered."""

    def encode(self, body):
        return base64.b64encode(body).decode()

    def test_plain_pdf_accepted(self):
        body = b'%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\n%%EOF'
        self.assertEqual(documents.decode_pdf(self.encode(body)), body)

    def test_active_markers_rejected(self):
        for marker in (b'/JavaScript', b'/OpenAction', b'/AA', b'/Launch'):
            body = b'%PDF-1.4\n<</Type/Catalog' + marker + b'>>\n%%EOF'
            with self.assertRaises(core.Error, msg=marker):
                documents.decode_pdf(self.encode(body))


class PersonalFieldMasking(unittest.TestCase):
    """UI3: finance/payroll get the financial view of someone else's
    file; admin/hr/hr_manager/owner/supervision chain keep personal
    fields; other employees are refused as before."""

    def setUp(self):
        self.env = patch.dict(os.environ, KEYS)
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, 't.db')
        core.initialize(self.db)
        core.bootstrap(self.db, 'admin', 'initial-long-password')
        self.c = core.connect(self.db)
        core.set_context(self.c, system=True)
        self.admin = self.c.execute(
            "SELECT * FROM users WHERE username='admin'").fetchone()

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()
        self.env.stop()

    def make(self, identity, role='employee'):
        result = employee_details.create(
            self.c, self.admin, payload(identity_number=identity,
                                        role=role))
        user = self.c.execute('SELECT * FROM users WHERE employee=?',
                              (result['id'],)).fetchone()
        return result['id'], user

    def test_each_role(self):
        target_id, owner = self.make('3000000001')
        _, hr = self.make('3000000002', 'hr')
        _, hr_manager = self.make('3000000003', 'hr_manager')
        _, finance = self.make('3000000004', 'finance')
        _, payroll = self.make('3000000005', 'payroll')
        supervisor_id, supervisor = self.make('3000000006', 'supervisor')
        manager_id, manager = self.make('3000000007', 'manager')
        _, other = self.make('3000000008')
        import structure
        branch = structure.branch(self.c, self.admin,
                                  {'code': 'A', 'name': 'A', 'city': 'X'})
        dep = structure.department(self.c, self.admin,
                                   {'branch': branch, 'name': 'Ops'})
        pos = structure.position(self.c, self.admin,
                                 {'department': dep, 'title': 'Member'})
        structure.assign(self.c, self.admin,
                         {'employee': target_id, 'position': pos,
                          'manager': supervisor_id})
        structure.assign(self.c, self.admin,
                         {'employee': supervisor_id, 'position': pos,
                          'manager': manager_id})

        personal = employee_details.PERSONAL_KEYS
        for label, user in (('admin', self.admin), ('hr', hr),
                            ('hr_manager', hr_manager), ('owner', owner),
                            ('supervisor', supervisor),
                            ('manager', manager)):
            details = employee_details.read(
                self.c, user, {'id': target_id})['details']
            for key in personal:
                self.assertNotEqual(details[key], '', (label, key))
            self.assertEqual(details['mobile'], '0555000111', label)

        for label, user in (('finance', finance), ('payroll', payroll)):
            details = employee_details.read(
                self.c, user, {'id': target_id})['details']
            for key in personal:
                self.assertEqual(details[key], '', (label, key))
            self.assertEqual(details['username'], '', label)
            # Financial view intact: salary, bank, masked IBAN/identity.
            self.assertEqual(details['base_sar'], 5000.5, label)
            self.assertEqual(details['bank_name'], 'بنك تجريبي', label)
            self.assertEqual(details['iban'], '••••7519', label)
            self.assertEqual(details['identity_number'], '••••0001', label)
            self.assertGreater(details['total_cost_sar'], 0, label)

        # Finance/payroll reading their OWN file keep personal fields.
        own = employee_details.read(
            self.c, finance, {'id': finance['employee']})['details']
        self.assertEqual(own['mobile'], '0555000111')

        with self.assertRaises(core.Error):
            employee_details.read(self.c, other, {'id': target_id})


class SaasMenuFlag(unittest.TestCase):
    """UI5: bootstrap scope reports saas_enabled; saas stays an allowed
    page (menu hiding is client-side only)."""

    def test_scope_flag_and_page_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, 't.db')
            core.initialize(db)
            core.bootstrap(db, 'admin', 'initial-long-password')
            c = core.connect(db)
            admin = c.execute('SELECT * FROM users').fetchone()
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop('MADAR_SAAS_ENABLED', None)
                scope = role_scope.scope(c, admin)
            self.assertFalse(scope['saas_enabled'])
            self.assertIn('saas', scope['allowed_pages'])
            with patch.dict(os.environ, {'MADAR_SAAS_ENABLED': '1'}):
                self.assertTrue(role_scope.scope(c, admin)['saas_enabled'])
            c.close()


class StaticRegressions(unittest.TestCase):
    """UI1/UI2/UI8/UI10 + mandatory rejection reasons (static checks;
    behaviour was verified in the browser audit)."""

    def read(self, path):
        return (ROOT / path).read_text(encoding='utf-8')

    def test_manifest_theme_color_orange(self):
        manifest = json.loads(self.read('static/manifest.webmanifest'))
        self.assertEqual(manifest['theme_color'], '#e86a1c')

    def test_login_error_scrolled_into_view(self):
        app = self.read('static/app.js')
        self.assertIn('function showLoginError', app)
        self.assertIn("e.scrollIntoView({behavior:'smooth',"
                      "block:'center'})", app)
        self.assertIn('showLoginError(err.message)', app)

    def test_saas_hidden_from_menu_only(self):
        app = self.read('static/app.js')
        self.assertIn(
            ".filter(p=>p!=='saas'||state.saas_enabled!==false)",
            app)

    def test_density_label_updates_immediately(self):
        ui = self.read('static/ui.js')
        self.assertIn('[data-grid-density] .tool-label', ui)

    def test_search_includes_role_pages_and_own_file(self):
        ui = self.read('static/ui.js')
        self.assertIn('function pageSearchResults', ui)
        self.assertIn('routeEnglish[p]', ui)
        self.assertIn('employee_name', ui)
        self.assertIn('ملفي وخدماتي الذاتية', ui)

    def test_rejection_reasons_required_in_ui(self):
        app = self.read('static/app.js')
        self.assertIn("action('leave/decide',{id:+b.dataset.id,status,"
                      "note})", app)
        self.assertIn("action('loans/decide',{id:+b.dataset.loan,"
                      "status,note})", app)
        finance = self.read('static/views/finance.js')
        self.assertIn("action('payslips/decide',{id:+b.dataset.cert,"
                      "status,note})", finance)
        people = self.read('static/views/people.js')
        self.assertIn("decision==='rejected'?'سبب الرفض مطلوب'", people)
        self.assertIn("b.dataset.choice==='rejected'&&!note.trim()",
                      people)
        workflows = self.read('static/views/workflows.js')
        self.assertIn("e.submitter.value==='rejected'", workflows)


if __name__ == '__main__':
    unittest.main()

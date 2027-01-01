"""RC55 settings, data views, company isolation and real export boundaries."""
import base64
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import zlib
import core, ui_workspace, structure, access, integration_hub, sso, production_guard


def png(color=(20,90,60),width=2,height=2,metadata=False):
    def chunk(kind,body):return struct.pack('>I',len(body))+kind+body+struct.pack('>I',zlib.crc32(kind+body)&0xffffffff)
    header=struct.pack('>IIBBBBB',width,height,8,2,0,0,0)
    rows=b''.join(b'\0'+bytes(color)*width for _ in range(height))
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',header)+(chunk(b'tEXt',b'private\0strip this metadata') if metadata else b'')+chunk(b'IDAT',zlib.compress(rows))+chunk(b'IEND',b'')


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'workspace.db';core.bootstrap(self.path,'admin-a','synthetic-password-only');self.c=core.connect(self.path);self.addCleanup(self.c.close);self.addCleanup(self.tmp.cleanup)
        self.a=self.c.execute('SELECT * FROM users').fetchone()
        self.e1=core.add_employee(self.c,self.a,{'number':'ONE-001','name':'Alpha One','department':'People','base':8000000000,'allowance':50000,'balance':24})
        self.e2=core.add_employee(self.c,self.a,{'number':'ONE-002','name':'Beta One','department':'Operations','base':100000,'balance':21})
        other=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('Private tenant B',)).lastrowid
        bid=self.c.execute("INSERT INTO users(org,username,password,role) VALUES (?,?,?,'admin')",(other,'admin-b',core.password_hash('synthetic-password-only'))).lastrowid;self.b=self.c.execute('SELECT * FROM users WHERE id=?',(bid,)).fetchone()
        core.add_employee(self.c,self.b,{'number':'TWO-001','name':'Foreign Secret Person','department':'Private B','base':999999,'balance':30})
        self.employee_id=core.add_user(self.c,self.a,{'username':'employee-a','password':'synthetic-password-only','role':'employee','employee':self.e1});self.employee=self.c.execute('SELECT * FROM users WHERE id=?',(self.employee_id,)).fetchone()
        self.hr_id=core.add_user(self.c,self.a,{'username':'hr-a','password':'synthetic-password-only','role':'hr','employee':self.e2});self.hr=self.c.execute('SELECT * FROM users WHERE id=?',(self.hr_id,)).fetchone()

    def test_legacy_dashboard_visibility_and_order_are_retained_until_new_preferences(self):
        self.c.execute('INSERT INTO dashboard_preferences VALUES (?,?)',(self.a['id'],json.dumps(['tasks','employees'])))
        values=ui_workspace.preferences(self.c,self.a)['values']
        self.assertEqual(values['widget_order'][:2],['tasks','people']);self.assertNotIn('payroll',values['widget_order'])
        ui_workspace.save_preferences(self.c,self.a,{'revision':0,'patch':{'widget_order':['requests']}})
        self.assertEqual(ui_workspace.preferences(self.c,self.a)['values']['widget_order'],['requests'])
        self.assertEqual(json.loads(self.c.execute('SELECT widgets FROM dashboard_preferences WHERE user_id=?',(self.a['id'],)).fetchone()[0]),['tasks','employees'])
        self.assertIn('payroll',ui_workspace.preferences(self.c,self.b)['values']['widget_order'])

    def test_new_letters_snapshot_brand_without_rewriting_history(self):
        import documents
        template=documents.template(self.c,self.a,{'title':'Synthetic letter','body':'{{name}} / {{organization}}'})
        old=documents.request(self.c,self.a,{'template':template,'employee':self.e1})
        previous=self.c.execute('SELECT body FROM letters WHERE id=?',(old,)).fetchone()[0]
        ui_workspace.save_brand(self.c,self.a,{'revision':0,'display_name':'Brand A','letterhead':'Internal header A'})
        new=documents.request(self.c,self.a,{'template':template,'employee':self.e1})
        documents.letter_decide(self.c,self.hr,{'id':new,'status':'approved'})
        ui_workspace.save_brand(self.c,self.a,{'revision':1,'display_name':'Brand A changed','letterhead':'New header'})
        exported=documents.letter_download(self.c,self.a,new).decode()
        self.assertIn('Brand A\nInternal header A',exported);self.assertNotIn('New header',exported)
        self.assertEqual(self.c.execute('SELECT body FROM letters WHERE id=?',(old,)).fetchone()[0],previous)
        with self.assertRaises(core.Error):documents.letter_download(self.c,self.b,new)

    def test_profile_uses_tenant_and_employee_boundaries(self):
        own=ui_workspace.employee_profile(self.c,self.employee,{'id':self.e1})
        self.assertEqual(own['employee']['name'],'Alpha One')
        self.assertNotIn('base',own['employee'])
        with self.assertRaises(core.Error):ui_workspace.employee_profile(self.c,self.employee,{'id':self.e2})
        with self.assertRaises(core.Error):ui_workspace.employee_profile(self.c,self.b,{'id':self.e1})
        privileged=ui_workspace.employee_profile(self.c,self.a,{'id':self.e1})
        self.assertEqual(privileged['employee']['base'],8000000000)

    def test_malformed_nested_settings_are_validation_errors(self):
        for patch in ({'widget_order':[{}]},{'widget_order':[['people']]}):
            with self.assertRaises(core.Error):ui_workspace.save_preferences(self.c,self.a,{'revision':0,'patch':patch})
        with self.assertRaises(core.Error):ui_workspace.dataset(self.c,self.a,{'resource':'employees','columns':[{}]})

    def test_preferences_are_persistent_and_owned(self):
        saved=ui_workspace.save_preferences(self.c,self.a,{'revision':0,'user_id':self.b['id'],'patch':{'locale':'en','density':'compact','widget_order':['tasks','people'],'grids':{'employees/test/0':{'size':50,'search':'Alpha','hidden':[2],'sort':1,'direction':'desc'}}}})
        self.assertEqual(saved['revision'],1);self.assertEqual(saved['values']['locale'],'en');self.assertEqual(ui_workspace.preferences(self.c,self.b)['values']['locale'],'ar')
        self.c.commit()
        with core.connect(self.path) as c:self.assertEqual(ui_workspace.preferences(c,self.a)['values']['density'],'compact')

    def test_preferences_stale_revision_does_not_overwrite(self):
        ui_workspace.save_preferences(self.c,self.a,{'revision':0,'patch':{'locale':'en'}})
        with self.assertRaises(core.Error):ui_workspace.save_preferences(self.c,self.a,{'revision':0,'patch':{'locale':'ar'}})
        self.assertEqual(ui_workspace.preferences(self.c,self.a)['values']['locale'],'en')

    def test_preferences_reject_unbounded_and_unknown_settings(self):
        for patch in [{'org':self.b['org']},{'locale':'javascript'},{'density':'tiny'},{'sidebar_collapsed':'true'},{'grids':{'bad<script>':{}}},{'grids':{'ok':{'size':10001}}},{'widget_order':['people','people']}]:
            with self.subTest(patch=patch),self.assertRaises(core.Error):ui_workspace.save_preferences(self.c,self.a,{'revision':0,'patch':patch})

    def test_preference_tenant_foreign_key_is_enforced(self):
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):self.c.execute('INSERT INTO ui_user_preferences VALUES (?,?,?,1)',(self.a['id'],self.b['org'],'{}'))

    def test_brand_isolation_and_opt_in_public_identity(self):
        ui_workspace.save_brand(self.c,self.a,{'revision':0,'display_name':'Brand A','public_slug':'tenant-a','public_enabled':True,'letterhead':'PRIVATE LETTERHEAD A'})
        ui_workspace.save_brand(self.c,self.b,{'revision':0,'display_name':'Brand B','public_slug':'tenant-b','public_enabled':False})
        self.assertEqual(ui_workspace.brand(self.c,self.a)['display_name'],'Brand A');self.assertEqual(ui_workspace.brand(self.c,self.b)['display_name'],'Brand B')
        public=ui_workspace.public_brand(self.c,'tenant-a');self.assertEqual(public['display_name'],'Brand A');self.assertNotIn('letterhead',public);self.assertNotIn('org',public)
        self.assertEqual(ui_workspace.public_brand(self.c,'tenant-b')['display_name'],'لانا HR')

    def test_brand_management_does_not_escalate_hr_or_scoped_admin(self):
        with self.assertRaises(core.Error):ui_workspace.save_brand(self.c,self.hr,{'revision':0,'display_name':'Bad'})
        # Current RBAC forbids assigning a restricted profile to admin. Exercise
        # the extra defense if a future profile mechanism changes that invariant.
        with patch('access.profile',return_value={'name':'future scoped admin'}):
            with self.assertRaises(core.Error):ui_workspace.save_brand(self.c,self.a,{'revision':0,'display_name':'Bad'})

    def test_colors_are_validated_for_text_contrast_and_css_injection(self):
        for color in ('#ffffff','#d97706','url(https://evil.invalid/a)','#fff','red','<script>'):
            with self.subTest(color=color),self.assertRaises(core.Error):ui_workspace.contrast(color)
        self.assertEqual(ui_workspace.contrast('#167D5A'),'#167d5a')

    def test_logo_metadata_removed_and_company_bytes_isolated(self):
        a=png(metadata=True);b=png((70,60,160));clean=ui_workspace.png_logo(base64.b64encode(a).decode());self.assertNotIn(b'tEXt',clean)
        ui_workspace.save_brand(self.c,self.a,{'revision':0,'logo':base64.b64encode(a).decode()});ui_workspace.save_brand(self.c,self.b,{'revision':0,'logo':base64.b64encode(b).decode()})
        self.assertEqual(ui_workspace.logo(self.c,self.a),clean);self.assertEqual(ui_workspace.logo(self.c,self.b),b);self.assertNotEqual(ui_workspace.brand(self.c,self.a)['logo_url'],ui_workspace.brand(self.c,self.b)['logo_url']);self.assertIsNone(ui_workspace.logo(self.c,slug='private-unknown'))

    def test_logo_rejects_active_corrupt_oversized_and_bomb_formats(self):
        for blob in (b'<svg onload="alert(1)"></svg>',b'GIF89a',png()[:-3],png(width=1025),b'x'*262145):
            with self.subTest(length=len(blob)),self.assertRaises(core.Error):ui_workspace.png_logo(base64.b64encode(blob).decode())
        with self.assertRaises(core.Error):ui_workspace.png_logo('not base64!')

    def test_large_logo_png_is_accepted_after_client_resize(self):
        import os,random
        rng=random.Random(7);w=h=384
        def chunk(kind,body):return struct.pack('>I',len(body))+kind+body+struct.pack('>I',zlib.crc32(kind+body)&0xffffffff)
        rows=b''.join(b'\0'+bytes(rng.randrange(256) for _ in range(w*4)) for _ in range(h))
        blob=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,6,0,0,0))+chunk(b'IDAT',zlib.compress(rows,1))+chunk(b'IEND',b'')
        self.assertGreater(len(blob),262144)
        self.assertEqual(ui_workspace.png_logo(base64.b64encode(blob).decode()),blob)

    def test_employee_dataset_pagination_sort_search_and_exact_money(self):
        data=ui_workspace.dataset(self.c,self.a,{'resource':'employees','search':'One','sort':'name','direction':'desc','size':5})
        self.assertEqual(data['total'],2);self.assertEqual(data['rows'][0]['name'],'Beta One');self.assertEqual(data['totals']['base'],8000100000);self.assertTrue(all(r['id'] in (self.e1,self.e2) for r in data['rows']))
        self.assertEqual(ui_workspace.dataset(self.c,self.a,{'resource':'employees','search':'Operations'})['total'],1)
        self.assertEqual(ui_workspace.dataset(self.c,self.a,{'resource':'employees','page':1,'size':5})['rows'],[])

    def test_employee_and_hr_cannot_project_salary_fields(self):
        for u in (self.employee,self.hr):
            data=ui_workspace.dataset(self.c,u,{'resource':'employees'})
            self.assertNotIn('base',[x['key'] for x in data['columns']]);self.assertNotIn('base',data['totals'])
            with self.assertRaises(core.Error):ui_workspace.dataset(self.c,u,{'resource':'employees','columns':['name','base']},export=True)
        self.assertEqual(ui_workspace.dataset(self.c,self.employee,{'resource':'employees'})['total'],1)

    def test_query_rejects_identifier_injection_and_invalid_filters(self):
        for d in [{'sort':'name; DROP TABLE users'},{'direction':'desc; SELECT 1'},{'resource':'users'},{'size':5000},{'start':'2026-02-30','end':'2026-03-01'}]:
            with self.subTest(d=d),self.assertRaises(core.Error):ui_workspace.dataset(self.c,self.a,{'resource':'employees',**d})
        self.assertEqual(ui_workspace.dataset(self.c,self.a,{'resource':'employees','search':"' OR 1=1 --"})['total'],0)

    def test_scoped_dataset_uses_branch_department_position_permissions(self):
        branch=structure.branch(self.c,self.a,{'code':'A','name':'A','city':'Synthetic'});dep=structure.department(self.c,self.a,{'branch':branch,'name':'Scoped'});pos=structure.position(self.c,self.a,{'department':dep,'title':'Scoped job'});structure.assign(self.c,self.a,{'employee':self.e2,'position':pos,'manager':None})
        profile=access.save(self.c,self.a,{'name':'Directory only','base_role':'hr','permissions':['directory.read'],'branch':branch,'department':dep,'position':pos});access.assign(self.c,self.a,{'user':self.hr_id,'profile':profile})
        data=ui_workspace.dataset(self.c,self.hr,{'resource':'employees'});self.assertEqual([r['id'] for r in data['rows']],[self.e2])
        with self.assertRaises(core.Error):ui_workspace.dataset(self.c,self.hr,{'resource':'payroll'})

    def test_search_never_returns_another_company(self):
        self.assertEqual(ui_workspace.search(self.c,self.a,{'query':'Foreign'})['results'],[])
        self.assertTrue(ui_workspace.search(self.c,self.a,{'query':'Alpha'})['results'])
        self.assertEqual(ui_workspace.search(self.c,self.employee,{'query':'Beta'})['results'],[])

    def test_dashboard_roles_and_manager_minimal_projection(self):
        with self.assertRaises(core.Error):ui_workspace.dashboard(self.c,self.employee,{'view':'it'})
        with self.assertRaises(core.Error):ui_workspace.dashboard(self.c,self.hr,{'view':'finance'})
        branch=structure.branch(self.c,self.a,{'code':'A','name':'A','city':'Synthetic'});dep=structure.department(self.c,self.a,{'branch':branch,'name':'People'});pos=structure.position(self.c,self.a,{'department':dep,'title':'Direct report'});structure.assign(self.c,self.a,{'employee':self.e2,'position':pos,'manager':self.e1})
        d=ui_workspace.dashboard(self.c,self.employee,{'view':'manager'});self.assertEqual(len(d['team']),1);self.assertNotIn('base',d['team'][0]);self.assertEqual(d['team'][0]['id'],self.e2)
        self.assertFalse(d['payroll']);self.assertNotIn('finance',d['allowed_views'])

    def test_role_dashboards_managers_supervisors_employees(self):
        # Chain: e1 manages e2, e2 manages e3 -> e1 manager, e2 supervisor.
        e3=core.add_employee(self.c,self.a,{'number':'ONE-003','name':'Gamma One','department':'Operations','base':100000,'balance':20})
        e4=core.add_employee(self.c,self.a,{'number':'ONE-004','name':'Delta One','department':'Operations','base':100000,'balance':20})
        branch=structure.branch(self.c,self.a,{'code':'A','name':'A','city':'Synthetic'});dep=structure.department(self.c,self.a,{'branch':branch,'name':'Operations'});pos=structure.position(self.c,self.a,{'department':dep,'title':'Member'})
        structure.assign(self.c,self.a,{'employee':self.e2,'position':pos,'manager':self.e1})
        structure.assign(self.c,self.a,{'employee':e3,'position':pos,'manager':self.e2})
        admin=ui_workspace.dashboard(self.c,self.a,{})
        self.assertTrue({'managers','supervisors','employees'}<=set(admin['allowed_views']))
        for view in ('managers','supervisors','employees'):
            d=ui_workspace.dashboard(self.c,self.a,{'view':view});self.assertEqual(d['view'],view);self.assertTrue(d['metrics'])
        mgr=ui_workspace.dashboard(self.c,self.employee,{})
        self.assertEqual(mgr['view'],'managers');self.assertEqual(mgr['allowed_views'],['managers','supervisors','employees'])
        self.assertEqual([r['id'] for r in mgr['team']],[self.e2])
        self.assertEqual(next(m['value'] for m in mgr['metrics'] if m['key']=='people'),2)
        sup_id=core.add_user(self.c,self.a,{'username':'sup-a','password':'synthetic-password-only','role':'employee','employee':self.e2})
        sup=self.c.execute('SELECT * FROM users WHERE id=?',(sup_id,)).fetchone()
        d=ui_workspace.dashboard(self.c,sup,{});self.assertEqual(d['view'],'supervisors');self.assertEqual([r['id'] for r in d['team']],[e3])
        with self.assertRaises(core.Error):ui_workspace.dashboard(self.c,sup,{'view':'managers'})
        plain_id=core.add_user(self.c,self.a,{'username':'plain-a','password':'synthetic-password-only','role':'employee','employee':e4})
        plain=self.c.execute('SELECT * FROM users WHERE id=?',(plain_id,)).fetchone()
        d=ui_workspace.dashboard(self.c,plain,{});self.assertEqual(d['allowed_views'],['employees']);self.assertEqual(d['view'],'employees')
        with self.assertRaises(core.Error):ui_workspace.dashboard(self.c,plain,{'view':'supervisors'})
        hr=ui_workspace.dashboard(self.c,self.hr,{});self.assertEqual(hr['view'],'hr');self.assertIn('managers',hr['allowed_views']);self.assertNotIn('employees',hr['allowed_views'])
        # Legacy view keys keep working.
        self.assertEqual(ui_workspace.dashboard(self.c,self.employee,{'view':'manager'})['view'],'supervisors')
        self.assertEqual(ui_workspace.dashboard(self.c,plain,{'view':'employee'})['view'],'employees')

    def test_sidebar_hide_closes_mobile_overlay(self):
        ui=Path('static/ui.js').read_text()
        handler=ui[ui.index('$("collapseNav").onclick'):]
        self.assertIn('matchMedia("(max-width:1023px)")',handler[:600])
        self.assertIn('classList.remove("expanded")',handler[:600])
        self.assertIn("$('navBackdrop').hidden=!open",Path('static/app.js').read_text())

    def test_demo_forbids_external_providers_and_production(self):
        with patch.dict('os.environ',{'MADAR_DEMO_MODE':'1','MADAR_ENV':'production','MADAR_INTEGRATION_CLIENTS':'{"bank":{"enabled":true}}','MADAR_OIDC_PROVIDERS':'{"live":{}}'}):
            self.assertEqual(integration_hub.clients(),{});self.assertEqual(sso.config(),{})
            with self.assertRaises(core.Error):production_guard.check('postgresql://example.invalid/db')

    def test_existing_record_counts_and_release54_history_survive_migration(self):
        before=self.c.execute('SELECT count(*) FROM employees').fetchone()[0];self.c.commit();core.initialize(self.path)
        self.assertEqual(self.c.execute('SELECT count(*) FROM employees').fetchone()[0],before)
        self.assertIsNotNone(self.c.execute('SELECT version FROM schema_migrations WHERE version=54').fetchone());self.assertIsNotNone(self.c.execute('SELECT version FROM schema_migrations WHERE version=55').fetchone())

class RoleScopeLazyBackTest(WorkspaceTest):
    def _chain(self):
        e3=core.add_employee(self.c,self.a,{'number':'ONE-003','name':'Gamma One','department':'Operations','base':100000,'balance':20})
        e4=core.add_employee(self.c,self.a,{'number':'ONE-004','name':'Delta One','department':'Operations','base':100000,'balance':20})
        branch=structure.branch(self.c,self.a,{'code':'A','name':'A','city':'Synthetic'});dep=structure.department(self.c,self.a,{'branch':branch,'name':'Operations'});pos=structure.position(self.c,self.a,{'department':dep,'title':'Member'})
        structure.assign(self.c,self.a,{'employee':self.e2,'position':pos,'manager':self.e1})
        structure.assign(self.c,self.a,{'employee':e3,'position':pos,'manager':self.e2})
        def user(name,role,emp):
            uid=core.add_user(self.c,self.a,{'username':name,'password':'synthetic-password-only','role':role,'employee':emp})
            return self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
        return user('sup-a','employee',self.e2),user('plain-a','employee',e4),user('fin-a','finance',e3)

    def test_role_scope_pages_and_sections_from_roots(self):
        import role_scope
        sup,plain,fin=self._chain()
        self.assertEqual(role_scope.persona(self.c,self.employee),'manager')
        self.assertEqual(role_scope.persona(self.c,sup),'supervisor')
        self.assertEqual(role_scope.persona(self.c,plain),'employee')
        emp_pages=set(role_scope.allowed_pages(self.c,plain))
        self.assertTrue({'home','selfService','leave','payslips'}<=emp_pages)
        self.assertFalse(emp_pages&{'employees','payroll','structure','users','recruitment','approvals','saas','itAdmin'})
        sup_pages=set(role_scope.allowed_pages(self.c,sup))
        self.assertTrue({'employees','attendance','approvals'}<=sup_pages)
        self.assertFalse(sup_pages&{'payroll','users','saas','recruitment'})
        mgr_pages=set(role_scope.allowed_pages(self.c,self.employee))
        self.assertTrue({'structure','reports','personnel'}<=mgr_pages)
        self.assertFalse(mgr_pages&{'payroll','users','security','saas'})
        hr_pages=set(role_scope.allowed_pages(self.c,self.hr))
        self.assertTrue({'employees','recruitment','leave'}<=hr_pages)
        self.assertFalse(hr_pages&{'payroll','payslips','ledger','saas','users','security','itAdmin'})
        fin_pages=set(role_scope.allowed_pages(self.c,fin))
        self.assertTrue({'payroll','ledger','saas'}<=fin_pages)
        self.assertFalse(fin_pages&{'recruitment','leave','attendance','discipline','users','security'})
        self.assertEqual(set(role_scope.allowed_pages(self.c,self.a)),set(role_scope.ALL_PAGES))
        # Server guard: sections outside the persona are refused, not hidden.
        with self.assertRaises(core.Error):core.snapshot_section(self.c,self.hr,'payroll')
        # HR opens the access page (roles/grants) but the admin section
        # producers stay role-gated: no security audit or SaaS data.
        hr_admin=core.snapshot_section(self.c,self.hr,'admin')
        self.assertIn('roles_overview',hr_admin)
        self.assertNotIn('security_sessions',hr_admin)
        self.assertNotIn('saas_plans',hr_admin)
        with self.assertRaises(core.Error):core.snapshot_section(self.c,fin,'time')
        with self.assertRaises(core.Error):core.snapshot_section(self.c,plain,'admin')
        self.assertIn('employees',core.snapshot_section(self.c,plain,'people'))
        scope=role_scope.scope(self.c,plain)
        self.assertEqual(scope['persona'],'employee')
        self.assertNotIn('admin',scope['state_sections'])
        self.assertEqual(scope['page_sections']['home'],[])

    def test_global_search_filtered_by_role_pages(self):
        sup,plain,fin=self._chain()
        # Plain employee cannot open the directory/structure pages, so
        # search must not surface results that lead there.
        self.assertEqual(ui_workspace.search(self.c,plain,{'query':'Alpha'})['results'],[])
        self.assertTrue(ui_workspace.search(self.c,self.hr,{'query':'Alpha'})['results'])

    def test_lazy_first_open_and_back_navigation_wiring(self):
        app=Path('static/app.js').read_text();ui=Path('static/ui.js').read_text();html=Path('index.html').read_text()
        load=app[app.index('async function load(){'):app.index("$('loginForm').onsubmit")]
        self.assertNotIn('state_sections',load)  # no fetch-all on first open
        self.assertIn('ensureSections(page)',load)
        self.assertIn("api('state/'+x)",app)
        self.assertIn('loadedSections',app)
        self.assertIn('history.pushState({madarPage:p}',app)
        self.assertIn("addEventListener('popstate'",app)
        self.assertIn('data-ui-back',ui)
        self.assertIn('bridge.back()',ui)
        self.assertIn('workspaceDialogBack',html)
        self.assertIn('madarDialog',ui)

    def test_employee_cannot_administer_employees_or_users(self):
        sup,plain,fin=self._chain()
        for actor in (plain,sup,fin,self.hr):
            with self.assertRaises(core.Error):
                core.add_employee(self.c,actor,{'number':'X-9','name':'x','department':'y','base':100})
            with self.assertRaises(core.Error):
                core.add_user(self.c,actor,{'username':'hack','password':'synthetic-password-only','role':'admin'})
        import workforce
        for actor in (plain,sup,fin):
            with self.assertRaises(core.Error):
                workforce.archive(self.c,actor,{'id':self.e2,'active':False,'reason':'test'})

    def test_directory_tdz_and_dialog_responsive_guards(self):
        ui=Path('static/ui.js').read_text();css=Path('static/app.css').read_text()
        # Inner page index must not shadow the outer request id (TDZ).
        self.assertIn('pageIndex = Math.max(0, Math.min(pref2.page',ui)
        self.assertNotIn('current = Math.max(0, Math.min(pref2.page',ui)
        # Dialogs capped to viewport on every device.
        self.assertIn('.workspace-dialog{width:min(40rem,calc(100vw - 2rem))}',css)
        self.assertIn('dialog,.workspace-dialog,.profile-dialog{width:calc(100vw - 1.5rem)',css)
        self.assertIn('overflow-x:clip',css)

import static_assets
import re
import urllib.error, urllib.parse
import ui_workspace
import financial_close, payslips, banking, social_insurance, migrations, employer_costs
import escalation, personnel_changes, grades, planning, costing, accounting
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from http.cookies import SimpleCookie, CookieError
from runtime import BoundedHTTPServer, serve
from pathlib import Path
import argparse,os,time,json,hashlib,secrets,sqlite3,hmac,getpass,gzip as _gzip
import api_schema
import observability, enterprise_security, sso, jwt, integration_hub, privacy
import core, compliance, hospitals, resilience, idempotency, saas, employee_details, employee_import, activation, problem_reports, role_scope, permissions, work_sites, payroll_final, notify_channels, statutory_exports, workforce, assets, scheduling, loans, structure, approvals, custom_routes, recruitment, performance, documents, offboarding, tasks, reports, portal, flexible, automation, integrations, payroll_extra, expenses, discipline, training, benefits, access, security, mfa, organizations, leave_policy, leave_types, worktime, attendance_requests
DB=os.environ.get('DATABASE_URL') or os.environ.get('MADAR_DB','madar.db'); SECURE=os.environ.get('MADAR_SECURE_COOKIE')=='1'; ROOT=Path(__file__).parent
TRUSTED_PROXIES=security.proxy_networks(os.environ.get('MADAR_TRUSTED_PROXIES',''))
MUTATION_ROUTES={'/api/ui/profile':ui_workspace.employee_profile,'/api/ui/preferences':ui_workspace.save_preferences,'/api/ui/brand':ui_workspace.save_brand,'/api/ui/data':ui_workspace.dataset,'/api/ui/search':ui_workspace.search,'/api/ui/dashboard':ui_workspace.dashboard,'/api/it/openapi':api_schema.spec,'/api/integration-hub/enqueue':integration_hub.enqueue,'/api/privacy/activity':privacy.activity,'/api/privacy/activity/review':privacy.review_activity,'/api/privacy/request':privacy.request,'/api/privacy/resolve':privacy.resolve,'/api/it/status':observability.status,'/api/private-fields/set':enterprise_security.private_set,'/api/private-fields/read':enterprise_security.private_read,**{'/api/employer-costs/'+k:getattr(employer_costs,k) for k in ('allocate','propose','correct','decide')},**{'/api/insurance/'+k:getattr(social_insurance,k) for k in ('submit','decide')},**{'/api/banking/'+k:getattr(banking,k) for k in ('submit','decide','prepare')},**{'/api/payslips/'+k:getattr(payslips,k) for k in ('publish','request','decide')},**{'/api/accounting/'+k:getattr(accounting,k) for k in ('create','propose','decide','supplement','supplement_decide','reverse','reverse_decide')},**{'/api/financial-close/'+k:getattr(financial_close,k) for k in ('propose','decide')},**{'/api/costing/'+k:getattr(costing,k) for k in ('create','propose','decide')},**{'/api/planning/'+k:getattr(planning,k) for k in ('propose','decide','annual')},**{'/api/grades/'+k:getattr(grades,k) for k in ('create','band','assign')},**{'/api/personnel/'+k:getattr(personnel_changes,k) for k in ('configure','submit','decide','apply','cancel')},**{'/api/attendance-requests/'+k:getattr(attendance_requests,k) for k in ('configure','submit','decide')},**{'/api/worktime/'+k:getattr(worktime,k) for k in ('configure','batch','submit','decide','handoff')},'/api/leave-types/save':leave_types.save,'/api/leave-policy/save':leave_policy.save,'/api/leave-policy/holiday':leave_policy.holiday,'/api/leave-policy/propose':leave_policy.propose,'/api/leave-policy/decide':leave_policy.decide,'/api/settings/organization-details':organizations.save,'/api/security/revoke':security.revoke,'/api/access/save':access.save,'/api/access/assign':access.assign,'/api/access/restore':access.restore,**{'/api/benefits/'+k:getattr(benefits,k) for k in ('policy','dependent','coverage','end_record','benefit','assign')},**{'/api/training/'+k:getattr(training,k) for k in ('create','enroll','decide','submit','complete','close','plan','plan_submit','plan_review')},**{'/api/discipline/'+k:v for k,v in {'configure':discipline.configure,'create':discipline.create,'notify':discipline.notify,'respond':discipline.respond,'propose':discipline.propose,'review':discipline.review}.items()},'/api/expenses/configure':expenses.configure,'/api/expenses/submit':expenses.submit,'/api/expenses/decide':expenses.decide,'/api/expenses/handoff':expenses.handoff,'/api/payroll/adjustment':payroll_extra.create,'/api/payroll/adjustment/decide':payroll_extra.decide,'/api/integrations/configure':integrations.configure,'/api/imports/preview':integrations.preview,'/api/imports/apply':integrations.apply,'/api/imports/cancel':integrations.cancel,'/api/escalation/configure':escalation.configure,'/api/escalation/schedule':escalation.schedule,'/api/escalation/revoke':escalation.revoke,'/api/automation/configure':automation.configure,'/api/automation/run':automation.run_now,'/api/automation/read':automation.mark_read,'/api/problem-reports/submit':problem_reports.submit,'/api/problem-reports/list':problem_reports.list_reports,'/api/problem-reports/status':problem_reports.set_status,'/api/settings/organization':flexible.org_name,'/api/forms/save':flexible.save,'/api/forms/examples':flexible.examples,'/api/forms/submit':flexible.submit,'/api/forms/decide':flexible.decide,'/api/portal/contact':portal.save_contact,'/api/dashboard/preferences':reports.save_preferences,**{'/api/tasks/'+k:v for k,v in {'create':tasks.create,'transition':tasks.transition,'delegate':tasks.grant,'revoke':tasks.revoke}.items()},**{'/api/exits/'+k:v for k,v in {'create':offboarding.create,'decide':offboarding.decide,'clearance':offboarding.clearance,'prepare':offboarding.prepare,'review':offboarding.review,'close':offboarding.close}.items()},**{'/api/documents/'+k:v for k,v in {'upload':documents.upload,'decide':documents.decide,'delete':documents.delete,'expiry':documents.configure,'template':documents.template,'letter':documents.request,'letter/decide':documents.letter_decide}.items()},**{'/api/performance/'+k:v for k,v in {'cycle':performance.cycle,'transition':performance.transition,'assign':performance.assign,'goal':performance.goal,'assess':performance.assess,'finalize':performance.finalize}.items()},**{'/api/recruitment/'+k:v for k,v in {'vacancy':recruitment.vacancy,'candidate':recruitment.candidate,'stage':recruitment.stage,'interview':recruitment.interview,'result':recruitment.interview_result,'offer':recruitment.offer,'offer/status':recruitment.offer_status,'hire':recruitment.hire,'complete':recruitment.complete}.items()},'/api/approvals/route':custom_routes.configure,'/api/approvals/rule':custom_routes.save_rule,'/api/approvals/rule/delete':custom_routes.delete_rule,'/api/approvals/route/reset':custom_routes.reset,'/api/approvals/policy':approvals.configure,'/api/approvals/decide':approvals.decide,'/api/approvals/bulk':approvals.bulk_decide,'/api/approvals/delegate':approvals.delegate,'/api/approvals/read':approvals.mark_read,'/api/hospitals/create':hospitals.create,'/api/hospitals/update':hospitals.update,'/api/hospitals/archive':hospitals.archive_bulk,'/api/hospitals/department':hospitals.department_create,'/api/hospitals/assign':hospitals.assign,'/api/hospitals/detail':hospitals.detail,'/api/hospitals/filter':hospitals.filter_employees,'/api/hospitals/payroll-by-hospital':lambda c,u,d:{'rows':hospitals.payroll_by_hospital(c,u,d)},'/api/hospitals/scope':hospitals.set_scope,'/api/structure/branches':structure.branch,'/api/structure/departments':structure.department,'/api/structure/positions':structure.position,'/api/structure/assign':structure.assign,'/api/saas/plan':saas.plan_save,'/api/saas/plan/toggle':saas.plan_toggle,'/api/saas/subscribe':saas.subscribe,'/api/saas/change-plan':saas.change_plan,'/api/saas/renew':saas.renew,'/api/saas/cancel':saas.cancel,'/api/saas/suspend':saas.suspend,'/api/saas/reactivate':saas.reactivate,'/api/saas/pay-manual':saas.pay_manual,'/api/saas/payment/confirm':saas.payment_confirm,'/api/saas/invoice/void':saas.invoice_void,'/api/employees':core.add_employee,'/api/employees/full':employee_details.create,'/api/employees/import/preview':employee_import.preview,'/api/employees/import/apply':employee_import.apply,'/api/employees/update':employee_details.update,'/api/employees/profile':employee_details.read,'/api/users':core.add_user,'/api/leave':core.leave,'/api/leave/decide':core.decide,'/api/payroll':core.draft,'/api/payroll/review':core.review,'/api/payroll/approve-final':payroll_final.approve_final,'/api/payroll/absence-policy':payroll_final.save_policy,'/api/work-sites':work_sites.create_site,'/api/work-sites/update':work_sites.update_site,'/api/work-sites/assign':work_sites.assign_employee,'/api/devices':work_sites.create_device,'/api/devices/update':work_sites.update_device,'/api/notify/configure':notify_channels.configure,'/api/notify/template':notify_channels.save_template,'/api/notify/queue':notify_channels.queue,'/api/notify/process':notify_channels.process,'/api/notify/cancel':notify_channels.cancel,'/api/exports/wps':statutory_exports.prepare_wps,'/api/exports/wps-validate':statutory_exports.validate_wps,'/api/compliance/dashboard':compliance.dashboard,'/api/compliance/calculate':compliance.calculate,'/api/exports/gosi':statutory_exports.prepare_gosi,'/api/employees/archive':workforce.archive,'/api/employees/bulk-archive':workforce.bulk_archive,'/api/employees/bulk-delete':workforce.bulk_delete,'/api/roles/set':role_scope.set_employee_role,'/api/activation/reveal':activation.reveal,'/api/activation/regenerate':activation.regenerate,'/api/account-admin/info':activation.info,'/api/account-admin/set-password':activation.set_password,'/api/roles/employees':role_scope.search_employees,'/api/permissions/set':permissions.set_grants,'/api/visibility/set':permissions.set_visibility,'/api/visibility/preview':permissions.preview_visibility,'/api/contracts':workforce.contract,'/api/attendance':workforce.attendance,'/api/shifts':scheduling.create_shift,'/api/shifts/assign':scheduling.assign,'/api/loans':loans.request,'/api/loans/decide':loans.decide,'/api/loans/disburse':loans.disburse,'/api/assets':assets.register,'/api/assets/issue':assets.issue,'/api/assets/return':assets.receive}
# Branded 404 page for unknown browser paths. Embedded (not a separate
# file) so the Vercel bundle, which includes *.py + index.html + static/**,
# always carries it. No script at all and no reflected request path; the
# inline <style> is allowed by the CSP style-src 'unsafe-inline'. Identity
# mirrors index.html/login: Lana orange, logo, IBM Plex Sans Arabic.
NOT_FOUND_HTML = """<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#e86a1c">
<link rel="icon" type="image/png" sizes="64x64" href="/static/icons/favicon-64.png">
<title>الصفحة غير موجودة | لانا HR</title>
<link rel="stylesheet" href="/static/tokens.css">
<style>
*{box-sizing:border-box}
body{margin:0;min-height:100dvh;display:flex;align-items:center;justify-content:center;padding:1.5rem 1rem;background:#f6f7f9;color:#16283c;font-family:"IBM Plex Sans Arabic","Segoe UI",Tahoma,sans-serif}
.card{width:min(34rem,100%);background:#fff;border:1px solid #e5e9ef;border-radius:.75rem;box-shadow:none;padding:2.4rem 2.6rem;text-align:center}
.brand{display:flex;align-items:center;justify-content:center;gap:.85rem;margin-block-end:1.8rem;text-align:start}
.mark{display:grid;place-items:center;width:5.4rem;height:3.4rem;border-radius:.75rem;background:#fff;padding:.25rem .5rem;overflow:hidden;flex-shrink:0}
.mark img{width:100%;height:100%;object-fit:contain;display:block}
.brand strong{display:block;font-size:1.3rem;line-height:1.3}
.brand small{color:#5f7186;font-size:.8rem}
.code{font-size:4.5rem;font-weight:600;line-height:1.1;color:#e86a1c;direction:ltr}
h1{font-size:1.85rem;font-weight:600;margin:.4rem 0 .6rem}
p{color:#566574;line-height:1.9;margin:0 0 1rem}
.en{font-size:.9rem;color:#8a7a68}
.home{display:inline-flex;align-items:center;justify-content:center;min-height:3.6rem;margin-block-start:.8rem;padding:.7rem 2rem;border-radius:.95rem;background:#c2510a;color:#fff;font-size:1.08rem;font-weight:600;text-decoration:none;box-shadow:0 14px 30px #e86a1c4d}
.home:hover{filter:brightness(1.05)}
.home:focus-visible{outline:3px solid #c2510a;outline-offset:3px}
@media(max-width:560px){.card{padding:1.8rem 1.3rem}.mark{width:4.6rem;height:2.9rem}.code{font-size:3.5rem}h1{font-size:1.5rem}}
</style>
</head>
<body>
<main class="card">
 <div class="brand"><span class="mark" aria-hidden="true"><img src="/static/icons/logo-tanawul.png" alt=""></span><div><strong>لانا <span dir="ltr">HR</span></strong><small>نظام الموارد البشرية</small></div></div>
 <div class="code" aria-hidden="true">404</div>
 <h1>الصفحة غير موجودة</h1>
 <p>الرابط الذي فتحته غير موجود، أو ربما نُقل إلى مكان آخر. تحقق من الرابط ثم حاول مجددًا، أو عد إلى الصفحة الرئيسية.</p>
 <p class="en" lang="en" dir="ltr">Page not found — the page you are looking for does not exist or may have moved.</p>
 <a class="home" href="/">العودة إلى الرئيسية / تسجيل الدخول</a>
</main>
</body>
</html>
""".encode()
class Handler(BaseHTTPRequestHandler):
    timeout=20
    server_version='MADAR'
    sys_version=''
    def version_string(self):return self.server_version
    def handle_one_request(self):
        import time
        started=time.perf_counter();self.response_status=None
        try:return super().handle_one_request()
        finally:
            if self.response_status is not None:observability.observe(getattr(self,'command','OTHER'),getattr(self,'path',''),self.response_status,time.perf_counter()-started)
    def send_response(self,code,message=None):
        self.response_status=code;return super().send_response(code,message)
    def log_message(self,*args):pass
    def client_ip(self):
        return security.client_ip(self.client_address[0],','.join(self.headers.get_all('X-Forwarded-For',[])),TRUSTED_PROXIES)
    def session_cookie(self,token,max_age=security.ABSOLUTE_SECONDS):
        return 'sid='+token+'; Path=/; HttpOnly; SameSite=Strict; Max-Age='+str(max_age)+('; Secure' if SECURE else '')
    def end_headers(self):
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Cross-Origin-Opener-Policy','same-origin')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.send_header('Permissions-Policy','camera=(), microphone=(), geolocation=()')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; manifest-src 'self'; worker-src 'self'")
        if SECURE:self.send_header('Strict-Transport-Security','max-age=31536000')
        super().end_headers()

    def _maybe_gzip(self,b):
        # Speed: large JSON/HTML bodies compress ~5x on slow links;
        # small bodies stay plain (gzip framing would grow them).
        if len(b)>=1024 and static_assets.accepts_gzip(self.headers.get('Accept-Encoding','')):
            return _gzip.compress(b,compresslevel=6),True
        return b,False
    def respond(self,status,obj,cookie=None,headers=None):
        b,zipped=self._maybe_gzip(json.dumps(obj,ensure_ascii=False).encode());self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Vary','Accept-Encoding')
        if zipped:self.send_header('Content-Encoding','gzip')
        self.send_header('Content-Length',str(len(b)))
        for key,value in (headers or {}).items():self.send_header(key,value)
        if cookie:self.send_header('Set-Cookie',cookie)
        elif getattr(self,'_renew_cookie',None):self.send_header('Set-Cookie',self._renew_cookie)
        self.end_headers();self.wfile.write(b)
    def accepts_html(self):
        # Only an explicit text/html (or XHTML) Accept with q>0 counts as a
        # browser navigation; */*, a missing header, or application/json
        # keep the JSON error API clients and probes already receive.
        for part in ','.join(self.headers.get_all('Accept',[])).split(','):
            media,_,params=part.partition(';')
            if media.strip().lower() not in ('text/html','application/xhtml+xml'):continue
            quality=1.0
            for param in params.split(';'):
                key,_,value=param.partition('=')
                if key.strip().lower()=='q':
                    try:quality=float(value)
                    except ValueError:quality=0.0
            if quality>0:return True
        return False
    def not_found(self):
        # Unknown API/asset paths stay JSON even for a browser; an unknown
        # page path gets the branded HTML page only when HTML was asked for.
        path=urllib.parse.urlsplit(self.path).path
        if path=='/api' or path.startswith(('/api/','/static/')) or not self.accepts_html():
            return self.respond(404,{'error':'غير موجود'},headers={'Vary':'Accept'})
        b=NOT_FOUND_HTML;self.send_response(404);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(b)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Vary','Accept');self.end_headers();self.wfile.write(b)
    def token(self):
        raw='; '.join(self.headers.get_all('Cookie',[]))
        if len(re.findall(r'(?:^|;)\s*sid\s*=',raw))>1:return ''
        c=SimpleCookie()
        try:c.load(raw)
        except CookieError:return ''
        return c['sid'].value if 'sid' in c else ''
    def user(self,c,touch=True):
        core.set_context(c,system=True)
        now=int(time.time());hashed=hashlib.sha256(self.token().encode()).hexdigest()
        u=c.execute("SELECT u.*,s.csrf,m.public_id AS session_id,m.last_seen,m.created AS session_created FROM users u JOIN sessions s ON u.id=s.user_id JOIN security_sessions m ON m.token=s.token WHERE s.token=? AND s.expires>? AND NOT EXISTS(SELECT 1 FROM account_controls ac WHERE ac.user_id=u.id AND ac.org=u.org AND ac.disabled=1) AND ((u.employee IS NULL AND u.role!='employee') OR EXISTS(SELECT 1 FROM employees e WHERE e.org=u.org AND e.id=u.employee AND e.active=1))",(hashed,now)).fetchone()
        if not u:return None
        if now-int(u['session_created'] or now)>security.MAX_SESSION_SECONDS:
            c.execute('DELETE FROM sessions WHERE token=?',(hashed,));return None
        if security.idle_expired(u['last_seen'],now):
            c.execute('DELETE FROM sessions WHERE token=?',(hashed,));return None
        core.set_context(c,org=u['org'],user=u['id'])
        if touch:
            security.touch(c,hashed,u['last_seen'],now,u['session_created'])
            # Renew the browser cookie daily so the 30-day window slides
            # with use instead of expiring from the original login date.
            if now-int(u['last_seen'] or 0)>=86400 and self.token():
                self._renew_cookie=self.session_cookie(self.token())
        return u
    def mfa_gate(self,c,u,path):
        # Any role without MFA gets an enrolment-only session (bootstrap,
        # forced password change first, MFA enrolment, logout; no data).
        if not mfa.required(c,u):return False
        return path not in ('/api/state/bootstrap','/api/account/password','/api/account/mfa/start','/api/account/mfa/confirm','/api/logout')
    def password_gate(self,u,path):
        # Forced first-login password change comes before MFA enrolment:
        # restricted session until the new password is set.
        if not ('must_change_password' in u.keys() and u['must_change_password']):return False
        return path not in ('/api/state/bootstrap','/api/account/password','/api/logout')
    def do_GET(self):
        try:return self._do_GET()
        except (BrokenPipeError,ConnectionResetError):return
        except sqlite3.Error as e:
            print('db_error sqlstate=%s path=%s'%(getattr(e,'sqlstate',None),self.path),flush=True)
            return self.respond(503,{'error':'عطل نظام مؤقت، وليس خطأ في بياناتك؛ حاول بعد قليل'})
    def _do_GET(self):
        if urllib.parse.urlsplit(self.path).path=='/api/sso/providers':
            query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query);providers=sso.config()
            if 'workspace' in query:
                with core.connect(DB) as c:
                    core.set_context(c,system=True)
                    row=c.execute('SELECT org FROM ui_company_brand WHERE public_slug=? AND public_enabled=1',(query['workspace'][0],)).fetchone()
                    providers={k:v for k,v in providers.items() if row and v['org']==row[0]}
            return self.respond(200,{'providers':[{'id':k,'label':v.get('label',k)} for k,v in providers.items()]})
        if self.path.startswith(('/api/sso/start?','/api/sso/callback?')):
            from urllib.parse import urlsplit,parse_qs
            try:
                if not SECURE:raise core.Error('الدخول الموحد يتطلب HTTPS')
                params=parse_qs(urlsplit(self.path).query,strict_parsing=True)
                if any(len(v)!=1 for v in params.values()):raise core.Error('معلمات دخول مكررة')
                starting=self.path.startswith('/api/sso/start?')
                cookies=SimpleCookie();cookies.load(self.headers.get('Cookie',''));browser=cookies['__Host-madar_oidc'].value if '__Host-madar_oidc' in cookies else ''
                prepared=sso.prepare_start(DB,params['provider'][0],self.client_ip()) if starting else sso.prepare_complete(DB,params['state'][0],browser,params['code'][0])
                with core.connect(DB) as c:
                    core.set_context(c,system=True);c.execute('BEGIN IMMEDIATE')
                    if starting:
                        url,flow=sso.start(c,params['provider'][0],self.client_ip(),prepared_info=prepared);c.commit()
                        self.send_response(302);self.send_header('Location',url);self.send_header('Set-Cookie','__Host-madar_oidc='+flow+'; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=600');self.send_header('Cache-Control','no-store');self.end_headers();return
                    cookies=SimpleCookie();cookies.load(self.headers.get('Cookie',''));browser=cookies['__Host-madar_oidc'].value if '__Host-madar_oidc' in cookies else ''
                    token=sso.complete(c,params['state'][0],browser,params['code'][0],self.client_ip(),prepared=prepared);c.commit()
                self.send_response(303);self.send_header('Location','/');self.send_header('Set-Cookie',self.session_cookie(token));self.send_header('Set-Cookie','__Host-madar_oidc=; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=0');self.send_header('Cache-Control','no-store');self.end_headers();return
            except (core.Error,ValueError,KeyError,TypeError,CookieError,jwt.exceptions.PyJWTError,urllib.error.URLError):
                return self.respond(400,{'error':'تعذر الدخول الموحد؛ تحقق من الإعدادات والهوية وأعد المحاولة'})
        if self.path.startswith(('/api/ui/public-brand','/api/ui/public-logo')) or self.path.split('?')[0]=='/api/ui/logo':
            parsed=urllib.parse.urlsplit(self.path);slug=urllib.parse.parse_qs(parsed.query).get('workspace',[''])[0]
            with core.connect(DB) as c:
                core.set_context(c,system=True)
                if parsed.path=='/api/ui/public-brand':return self.respond(200,ui_workspace.public_brand(c,slug))
                if parsed.path=='/api/ui/public-logo':blob=ui_workspace.logo(c,slug=slug)
                elif parsed.path=='/api/ui/logo':
                    u=self.user(c)
                    if not u:return self.respond(401,{'error':'الجلسة: انتهت — سجل الدخول مجددًا'})
                    blob=ui_workspace.logo(c,u)
                else:return self.respond(404,{'error':'المسار: الصفحة أو الخدمة المطلوبة غير موجودة'})
                if not blob:return self.respond(404,{'error':'المسار: الصفحة أو الخدمة المطلوبة غير موجودة'})
                self.send_response(200);self.send_header('Content-Type','image/png');self.send_header('Content-Length',str(len(blob)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(blob);return
        if self.path=='/metrics':
            configured=os.environ.get('MADAR_METRICS_TOKEN','')
            if not configured or not hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+configured):return self.respond(404,{'error':'المسار: الصفحة أو الخدمة المطلوبة غير موجودة'})
            b=(observability.metrics()+observability.database_metrics(DB)).encode();self.send_response(200);self.send_header('Content-Type','text/plain; version=0.0.4');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b);return
        if self.path in ('/readyz','/health'):
            # Readiness/monitoring: DB reachable + schema at expected version.
            # Coarse secret-free snapshot (see observability.health_snapshot);
            # a fresh DB with no users yet is ready -- readiness is about the
            # schema, not about seeded accounts.
            snap=observability.health_snapshot(DB)
            if self.path=='/readyz':
                # Public readiness: status only, no version fingerprint.
                return self.respond(200 if snap['status']=='ready' else 503,
                                    {'status':snap['status']})
            return self.respond(200 if snap['status']=='ready' else 503,snap)
        if self.path=='/healthz':
            # Liveness only: the process answers. Deliberately no DB probe,
            # so a database outage does not make orchestrators kill/restart
            # healthy processes (that is what /readyz is for).
            return self.respond(200,{'status':'ok'})
        asset_path=urllib.parse.urlsplit(self.path).path
        if asset_path=='/static/og-lana-hr.png':
            # Embedded in og_image.py (base64): the text-only snapshot
            # push cannot carry a binary PNG, so no static/ file exists.
            import og_image
            b=og_image.OG_IMAGE_PNG
            self.send_response(200);self.send_header('Content-Type','image/png');self.send_header('Content-Length',str(len(b)));self.send_header('X-Content-Type-Options','nosniff');self.send_header('Cache-Control','public, max-age=86400');self.end_headers();self.wfile.write(b);return
        if asset_path in ('/manifest.webmanifest','/sw.js') or re.fullmatch(r'/static/icons/[a-z0-9_-]+\.png',asset_path):
            target=ROOT/('static'+asset_path if asset_path in ('/manifest.webmanifest','/sw.js') else asset_path.lstrip('/'))
            if target.is_file():b=target.read_bytes()
            elif asset_path.startswith('/static/icons/'):
                import pwa_icons
                b=pwa_icons.icon_bytes(asset_path.rsplit('/',1)[-1])
                if not b:return self.respond(404,{'error':'المسار: الصفحة أو الخدمة المطلوبة غير موجودة'})
            else:return self.respond(404,{'error':'المسار: الصفحة أو الخدمة المطلوبة غير موجودة'})
            self.send_response(200)
            self.send_header('Content-Type','application/manifest+json; charset=utf-8' if asset_path.endswith('.webmanifest') else 'text/javascript; charset=utf-8' if asset_path.endswith('.js') else 'image/png')
            self.send_header('Content-Length',str(len(b)))
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Cache-Control',static_assets.cache_control(asset_path))
            if asset_path=='/sw.js':self.send_header('Service-Worker-Allowed','/')
            self.end_headers();self.wfile.write(b);return
        if re.fullmatch(r'/static/(?:[a-z0-9_-]+\.(?:js|css)|(?:views|fonts|licenses)/[a-zA-Z0-9_.-]+\.(?:js|woff2|txt))',asset_path):
            target=ROOT/asset_path.lstrip('/')
            if not target.is_file() and asset_path.startswith('/static/fonts/'):
                import fonts_embedded
                b=fonts_embedded.font_bytes(asset_path.rsplit('/',1)[-1])
                if not b:return self.respond(404,{'error':'المسار: الصفحة أو الخدمة المطلوبة غير موجودة'})
                self.send_response(200);self.send_header('Content-Type','font/woff2');self.send_header('Content-Length',str(len(b)));self.send_header('X-Content-Type-Options','nosniff');self.send_header('Cache-Control','public, max-age=31536000, immutable');self.end_headers();self.wfile.write(b);return
            if not target.is_file():return self.respond(404,{'error':'المسار: الصفحة أو الخدمة المطلوبة غير موجودة'})
            plain,compressed,etag=static_assets.load_bundle(target)
            if self.headers.get('If-None-Match')==etag:
                self.send_response(304);self.send_header('ETag',etag);self.send_header('Vary','Accept-Encoding');self.end_headers();return
            zipped=compressed is not None and static_assets.accepts_gzip(self.headers.get('Accept-Encoding',''))
            b=compressed if zipped else plain
            self.send_response(200)
            if zipped:self.send_header('Content-Encoding','gzip')
            self.send_header('ETag',etag);self.send_header('Vary','Accept-Encoding')
            self.send_header('Content-Type','text/javascript; charset=utf-8' if asset_path.endswith('.js') else 'text/css; charset=utf-8' if asset_path.endswith('.css') else 'font/woff2' if asset_path.endswith('.woff2') else 'text/plain; charset=utf-8')
            self.send_header('Content-Length',str(len(b)))
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Cache-Control',static_assets.cache_control(asset_path))
            self.end_headers();self.wfile.write(b);return
        if urllib.parse.urlsplit(self.path).path=='/':
            b,zipped=self._maybe_gzip((ROOT/'index.html').read_bytes());self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8')
            if zipped:self.send_header('Content-Encoding','gzip')
            self.send_header('Vary','Accept-Encoding');self.send_header('Content-Length',str(len(b)));self.send_header('Cache-Control','no-store');self.send_header('X-Frame-Options','DENY');self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(b);return
        match=re.fullmatch(r'/api/(documents|letters|flex-attachments)/download/([0-9]+)',urllib.parse.urlsplit(self.path).path)
        if match:
            with core.connect(DB) as c:
                # Downloads append audit records: acquire the writer before reading.
                c.execute('BEGIN IMMEDIATE')
                u=self.user(c)
                if not u:return self.respond(401,{'error':'الجلسة: انتهت — سجل الدخول مجددًا'})
                if self.password_gate(u,self.path):return self.respond(403,{'error':'غيّر كلمة المرور أولًا','code':'password_change_required'})
                if self.mfa_gate(c,u,self.path):return self.respond(403,{'error':'فعّل المصادقة الثنائية أولًا','code':'mfa_enrollment_required'})
                kind,i=match[1],int(match[2])
                # ?preview=1 renders an employee document inside the
                # system (inline, real mime); without it the same bytes
                # download as an attachment with the right extension.
                preview=kind=='documents' and urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('preview')==['1']
                try:access.guard_download(c,u,kind,i)
                except access.Denied as e:return self.respond(403,{'error':str(e)})
                try:
                    if kind=='documents':b,mime=(documents.preview if preview else documents.download_file)(c,u,i)
                    elif kind=='letters':b,mime=documents.letter_download(c,u,i),'text/plain; charset=utf-8'
                    else:b,mime=flexible.download(c,u,i),'application/pdf'
                except core.Error:return self.respond(404,{'error':'الملف غير متاح'})
                c.commit() # Never expose bytes before the audit transaction is durable.
                ext=documents.FILE_TYPES.get(mime,'txt' if kind=='letters' else 'bin');self.send_response(200);self.send_header('Content-Type',mime if preview or kind=='letters' else 'application/octet-stream');self.send_header('Content-Disposition',f'{"inline" if preview else "attachment"}; filename="{kind}-{i}.{ext}"');self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
                if preview:self.send_header('Content-Security-Policy',"default-src 'none'; sandbox")
                self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b);return
        section_match=re.fullmatch(r'/api/state/(bootstrap|people|time|payroll|work|talent|ops|admin)',self.path)
        if self.path!='/api/state' and not section_match:return self.not_found()
        with core.connect(DB) as c:
            c.execute('BEGIN')
            u=self.user(c)
            if not u:return self.respond(401,{'error':'الجلسة: انتهت — سجل الدخول مجددًا'})
            settings=ui_workspace.snapshot(c,u)
            import role_scope
            base={**organizations.identity(c,u),**settings,'csrf':u['csrf'],'account_security':mfa.status(c,u),'role':u['role'],'employee_id':u['employee'],**role_scope.scope(c,u)}
            if section_match and section_match[1]=='bootstrap':
                return self.respond(200,base)
            if self.password_gate(u,self.path):return self.respond(403,{'error':'غيّر كلمة المرور أولًا','code':'password_change_required'})
            if self.mfa_gate(c,u,self.path):return self.respond(403,{'error':'فعّل المصادقة الثنائية أولًا','code':'mfa_enrollment_required'})
            if section_match:
                try:return self.respond(200,{**core.snapshot_section(c,u,section_match[1]),**base})
                except access.Denied as e:return self.respond(403,{'error':str(e)})
            visible=core.snapshot(c,u)
            view=settings['ui_preferences']['values']['dashboard']
            try:visible['ui_dashboard']=ui_workspace.dashboard(c,u,{'view':view},_state=visible)
            except access.Denied:visible['ui_dashboard']=ui_workspace.dashboard(c,u,{},_state=visible)
            return self.respond(200,{**visible,**base})
    def do_POST(self):
        try:
            if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length',[]))!=1:
                return self.respond(400,{'error':'الطلب: صيغة الطلب غير صحيحة — حدّث الصفحة وحاول مجددًا'})
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=(3000000 if self.path in ('/api/employees/import/preview','/api/employees/import/apply') else 1500000 if self.path in ('/api/documents/upload','/api/forms/submit') else 360000 if self.path=='/api/ui/brand' else 65536) or self.headers.get_content_type()!='application/json':return self.respond(400,{'error':'الطلب: صيغة الطلب غير صحيحة — حدّث الصفحة وحاول مجددًا'})
            raw=self.rfile.read(n)
            if len(raw)!=n:return self.respond(400,{'error':'الطلب: وصل ناقصًا — تحقق من الاتصال وحاول مجددًا'})
            d=json.loads(raw);d=idempotency.normalize_payload(d) if isinstance(d,dict) and not self.path.startswith(('/api/saas/webhook/','/api/webhooks/')) else d
            if not isinstance(d,dict):raise core.Error('الطلب: صيغة الطلب غير صحيحة — حدّث الصفحة وحاول مجددًا')
            with core.connect(DB) as c:
                core.set_context(c,system=True)
                c.execute('BEGIN' if self.path in ('/api/it/status','/api/it/openapi') else 'BEGIN IMMEDIATE')
                if self.path.startswith('/api/saas/webhook/'):
                    provider=self.path[len('/api/saas/webhook/'):]
                    result=saas.accept_webhook(c,provider,self.headers.get('Idempotency-Key'),self.headers.get('X-Madar-Timestamp'),self.headers.get('X-Madar-Signature'),raw)
                    c.commit();return self.respond(202,result)
                if self.path=='/api/saas/signup':
                    org=saas.self_signup(c,d);c.commit();return self.respond(201,{'id':org})
                if self.path.startswith('/api/webhooks/'):
                    client=self.path[len('/api/webhooks/'):]
                    result=integration_hub.accept(c,client,self.headers.get('Idempotency-Key'),self.headers.get('X-Madar-Timestamp'),self.headers.get('X-Madar-Signature'),raw)
                    c.commit();return self.respond(202,result)
                if self.path=='/api/login':
                    _origin=self.headers.get('Origin','')
                    if _origin and urllib.parse.urlsplit(_origin).netloc!=self.headers.get('Host',''):
                        return self.respond(403,{'error':'الجلسة: طلب غير مصرح — حدّث الصفحة وسجل الدخول مجددًا'})
                    username=d.get('username');password=d.get('password');now=int(time.time());ip=self.client_ip()
                    if isinstance(username,str):username=username.translate(mfa._DIGITS).strip()
                    if not isinstance(username,str) or not 1<=len(username)<=100:return self.respond(401,{'error':'اسم المستخدم (رقم الهوية للموظف): حقل مطلوب بحد أقصى 100 حرف','field':'username'})
                    if not isinstance(password,str) or not 1<=len(password)<=1024:return self.respond(401,{'error':'كلمة المرور: حقل مطلوب','field':'password'})
                    if security.blocked(c,username,ip,now):return self.respond(429,{'error':'محاولات الدخول: محاولات كثيرة — انتظر ثم حاول مجددًا'})
                    u=c.execute('SELECT * FROM users WHERE username=?',(username,)).fetchone()
                    valid=security.verify_login(password,u['password'] if u else None)
                    if not u:
                        security.failed(c,username,ip,now,None);c.commit();return self.respond(401,{'error':'اسم المستخدم: لا يوجد حساب بهذا الرقم؛ تحقق من رقم الهوية المدخل','field':'username'})
                    if not valid:
                        security.failed(c,username,ip,now,u);c.commit();return self.respond(401,{'error':'كلمة المرور/رمز التفعيل: غير صحيحة؛ تحقق منها كما وصلتك دون مسافات','field':'password'})
                    if c.execute('SELECT 1 FROM account_controls WHERE org=? AND user_id=? AND disabled=1',(u['org'],u['id'])).fetchone():
                        security.failed(c,username,ip,now,u);c.commit();return self.respond(401,{'error':'حسابك معطّل؛ راجع إدارة الموارد البشرية'})
                    if (u['employee'] is not None or u['role']=='employee') and not c.execute('SELECT 1 FROM employees WHERE org=? AND id=? AND active=1',(u['org'],u['employee'])).fetchone():
                        security.failed(c,username,ip,now,u);c.commit();return self.respond(401,{'error':'حسابك غير مفعّل (الموظف مؤرشف)؛ راجع إدارة الموارد البشرية'})
                    if not mfa.verify_factor(c,u,d.get('code'),now):
                        security.failed(c,username,ip,now,u);c.commit();return self.respond(401,{'error':'رمز المصادقة: مطلوب أو غير صحيح — أدخل الرمز الحالي من تطبيق المصادقة','field':'code'})
                    core.set_context(c,org=u['org'],user=u['id'])
                    if not u['password'].startswith('$argon2id$'):c.execute('UPDATE users SET password=? WHERE id=?',(core.password_hash(password),u['id']))
                    token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(24);security.opened(c,u,hashlib.sha256(token.encode()).hexdigest(),csrf,now,username,ip);c.commit();return self.respond(200,{'ok':True},self.session_cookie(token))
                account_path=self.path.startswith('/api/account/')
                u=self.user(c,touch=not account_path)
                if not u:return self.respond(401,{'error':'الجلسة: انتهت — سجل الدخول مجددًا'})
                if not hmac.compare_digest(self.headers.get('X-CSRF-Token',''),u['csrf']):return self.respond(403,{'error':'الجلسة: طلب غير مصرح — حدّث الصفحة وسجل الدخول مجددًا'})
                if self.password_gate(u,self.path):return self.respond(403,{'error':'غيّر كلمة المرور أولًا','code':'password_change_required'})
                if self.mfa_gate(c,u,self.path):return self.respond(403,{'error':'فعّل المصادقة الثنائية أولًا','code':'mfa_enrollment_required'})
                if self.path=='/api/logout':
                    c.execute('DELETE FROM sessions WHERE token=?',(hashlib.sha256(self.token().encode()).hexdigest(),));core.audit(c,u,'security.logout',{});c.commit();return self.respond(200,{'ok':True},'sid=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict'+('; Secure' if SECURE else ''))
                account_actions={'/api/account/users/status':enterprise_security.account_status,'/api/account/mfa/start':mfa.start,'/api/account/mfa/confirm':mfa.confirm,'/api/account/mfa/disable':mfa.disable,'/api/account/mfa/recovery':mfa.regenerate,'/api/account/password':mfa.change_password,'/api/account/sessions/revoke':security.revoke_own}
                if self.path in account_actions:
                    now=int(time.time());ip=self.client_ip();name=u['username']
                    if security.blocked(c,name,ip,now):return self.respond(429,{'error':'محاولات الدخول: محاولات كثيرة — انتظر ثم حاول مجددًا'})
                    c.execute('SAVEPOINT account_action')
                    try:
                        result=account_actions[self.path](c,u,d);cookie=None
                        if self.path!='/api/account/mfa/start':
                            token,remaining=security.rotate(c,u,now,self.path.rsplit('/',1)[-1]);cookie=self.session_cookie(token,remaining)
                    except core.Error as e:
                        c.execute('ROLLBACK TO account_action');c.execute('RELEASE account_action');security.failed(c,name,ip,now,u);c.commit();return self.respond(400,{'error':str(e),**({'field':e.field} if getattr(e,'field',None) else {})})
                    c.execute('RELEASE account_action');c.commit();return self.respond(200,{'result':result},cookie)
                access.guard(c,u,self.path,d)
                permissions.guard_page(c,u,self.path)
                permissions.guard_action(c,u,self.path)
                if not permissions.route_proxy(c,u,self.path):
                    role_scope.guard_route(c,u,self.path)
                saas.guard_route(c,u,self.path)
                if self.path in ('/api/employees/import/template','/api/employees/import/export'):
                    fn=employee_import.template if self.path.endswith('/template') else employee_import.export
                    b=fn(c,u,d);c.commit();self.send_response(200);self.send_header('Content-Type','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');self.send_header('Content-Disposition','attachment; filename="lana-employees.xlsx"');self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b);return
                if self.path=='/api/ui/export':
                    data=ui_workspace.dataset(c,u,d,export=True)
                    report={'brand':data['brand'],'title':data['brand']['display_name']+' — '+data['resource'],'headers':[x['label'] for x in data['columns']],'rows':[[r[x['key']]/100 if x['type']=='money' and r[x['key']] is not None else r[x['key']] for x in data['columns']] for r in data['rows']]}
                    b=reports.xlsx(report);c.commit();self.send_response(200);self.send_header('Content-Type','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');self.send_header('Content-Disposition','attachment; filename="madar-data.xlsx"');self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b);return
                if self.path in ('/api/reports/run','/api/reports/xlsx'):
                    report=reports.build(c,u,d)
                    if self.path.endswith('/run'):
                        c.commit();return self.respond(200,report)
                    b=reports.xlsx(report);c.commit();self.send_response(200);self.send_header('Content-Type','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');self.send_header('Content-Disposition','attachment; filename="madar-report.xlsx"');self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b);return
                fn=MUTATION_ROUTES.get(self.path)
                if not fn:return self.respond(404,{'error':'المسار: الصفحة أو الخدمة المطلوبة غير موجودة'})
                if not resilience.api_allowed(u['id'],self.path):
                    return self.respond(429,{'error':'طلبات كثيرة في وقت قصير — انتظر لحظات ثم حاول مجددًا'})
                permissions.guard_grant_scope(c,u,self.path,d)
                proxy=permissions.route_proxy(c,u,self.path)
                actor=dict(u)
                if proxy and u['role']=='employee':actor['role']=proxy
                idem=idempotency.extract(d)
                stored=idempotency.replay(c,u,self.path,idem,d)
                if stored is not None:
                    c.commit();return self.respond(200,stored)
                i=fn(c,actor,d)
                body={'id':i,'result':i}
                idempotency.store(c,u,self.path,idem,d,body)
                c.commit();return self.respond(200,body)
        except access.Denied as e:return self.respond(403,{'error':str(e)})
        except core.Error as e:return self.respond(400,{'error':str(e),**({'field':e.field} if getattr(e,'field',None) else {})})
        except sqlite3.IntegrityError as e:
            constraint=str(getattr(e,'constraint','') or '')
            column=str(getattr(e,'column','') or '')
            print('integrity_error sqlstate=%s constraint=%s column=%s path=%s'%(
                getattr(e,'sqlstate',None),constraint,column,self.path),flush=True)
            if 'username' in constraint or column=='username':
                return self.respond(400,{'error':'رقم الهوية مستخدم لحساب آخر؛ تحقق من رقم الهوية','field':'identity_number'})
            if 'identity' in constraint:
                return self.respond(400,{'error':'رقم الهوية/الإقامة مسجل لموظف آخر في المنشأة','field':'identity_number'})
            if 'number' in constraint:
                return self.respond(400,{'error':'الرقم الوظيفي مكرر؛ حدّث الصفحة وحاول الإضافة مجددًا'})
            import re as _re, validation as _v2
            _cols=_re.findall(r'[\w]+\.(\w+)',str(e)) if 'UNIQUE constraint failed' in str(e) else []
            _cols=[x for x in _cols if x!='org']
            if _cols:
                _col=_cols[0];_label=_v2.LABELS.get(_col,_col)
                return self.respond(400,{'error':f'{_label}: هذه القيمة مسجلة من قبل — غيّرها إلى قيمة أخرى','field':_col})
            if 'FOREIGN KEY' in str(e):
                return self.respond(400,{'error':'السجل المرتبط: أحد الاختيارات (موظف/قسم/سجل مرتبط) لم يعد موجودًا — حدّث الصفحة وأعد الاختيار'})
            return self.respond(400,{'error':'تعارض مع سجل قائم: القيمة المدخلة مرتبطة بسجل آخر — غيّرها أو حدّث الصفحة وحاول مجددًا'})
        except KeyError as e:
            missing=e.args[0] if e.args else ''
            import validation as _v
            label=_v.LABELS.get(missing,'الحقل المطلوب')
            return self.respond(400,{'error':f'{label}: حقل مطلوب ناقص — أكمله وحاول مجددًا',**({'field':missing} if isinstance(missing,str) else {})})
        except (ValueError,TypeError) as e:
            print('value_error type=%s path=%s'%(type(e).__name__,self.path),flush=True)
            import validation as _v3
            _msg=str(e)
            for _field,_label in _v3.LABELS.items():
                if _field in _msg or _label in _msg:
                    return self.respond(400,{'error':f'{_label}: قيمة غير مقبولة — راجعها وحاول مجددًا','field':_field})
            return self.respond(400,{'error':'قيمة غير مقبولة في هذا النموذج: راجع حقول التاريخ والوقت والأرقام وحاول مجددًا، وإن تكرر أبلغ المسؤول فقد سُجل العطل'})
        except sqlite3.Error as e:
            observability.capture_exception(e,'api')
            state=str(getattr(e,'sqlstate','') or '')
            print('db_error sqlstate=%s constraint=%s column=%s path=%s'%(
                state,getattr(e,'constraint',None),
                getattr(e,'column',None),self.path),flush=True)
            if state=='22001':
                return self.respond(400,{'error':'إحدى القيم أطول من المسموح؛ قصّر النص في الحقول الطويلة وحاول مجددًا'})
            if state=='22003':
                return self.respond(400,{'error':'أحد الأرقام خارج النطاق المسموح؛ راجع المبالغ والأرقام المدخلة'})
            if state=='22P02':
                return self.respond(400,{'error':'أحد حقول التاريخ أو الأرقام بصيغة غير صحيحة — راجعها وحاول مجددًا'})
            if state=='23502':
                return self.respond(400,{'error':'حقل مطلوب ناقص؛ أكمل الحقول المطلوبة وحاول مجددًا'})
            return self.respond(503,{'error':'عطل نظام في قاعدة البيانات، وليس خطأ في إدخالك؛ حاول بعد قليل وإن تكرر أبلغ المسؤول'})
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--init',metavar='USERNAME');p.add_argument('--create-organization',nargs=2,metavar=('NAME','USERNAME'));p.add_argument('--reset-password',metavar='USERNAME');p.add_argument('--port',type=int,default=int(os.environ.get('PORT','8080')));p.add_argument('--host',default=os.environ.get('MADAR_HOST','127.0.0.1'));p.add_argument('--automation-once',action='store_true');p.add_argument('--automation-worker',action='store_true');a=p.parse_args()
    import production_guard
    production_guard.check(DB)
    import telemetry
    telemetry.configure()
    if a.init:core.bootstrap(DB,a.init,getpass.getpass('Admin password: '))
    elif a.create_organization:
        p1=getpass.getpass('New admin password: ');p2=getpass.getpass('Confirm password: ')
        if p1!=p2:raise SystemExit('Passwords do not match')
        print('Created organization:',organizations.provision(DB,*a.create_organization,p1))
    elif a.reset_password:
        core.initialize(DB);p1=getpass.getpass('New password: ');p2=getpass.getpass('Confirm password: ')
        if p1!=p2:raise SystemExit('Passwords do not match')
        with core.connect(DB) as c:
            core.set_context(c,system=True);c.execute('BEGIN IMMEDIATE');mfa.operator_reset(c,a.reset_password,p1)
        print('Password reset; sessions revoked; MFA remains unchanged.')
    elif a.automation_once or a.automation_worker:
        core.initialize(DB)
        import signal, threading
        stopping=threading.Event()
        signal.signal(signal.SIGTERM,lambda *_:stopping.set())
        signal.signal(signal.SIGINT,lambda *_:stopping.set())
        with automation.worker_lock(DB):
            while not stopping.is_set():
                try:
                    print('Automation notices:',automation.run_all(DB),flush=True)
                    if os.environ.get('MADAR_RUN_INTEGRATIONS')=='1':
                        integration_hub.deliver_ready(DB)
                except sqlite3.Error as e:
                    if a.automation_once:raise
                    print('Automation database error:',type(e).__name__,flush=True)
                if a.automation_once:break
                stopping.wait(60)
    else:core.initialize(DB);serve((a.host,a.port),Handler)

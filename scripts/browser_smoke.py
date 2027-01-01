"""Real Chromium role/viewport sweeps with isolated synthetic data and screenshots."""
import json, os, sys, tempfile, threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import core, server, access, flexible, accounting, social_insurance
from playwright.sync_api import sync_playwright

def main():
    out=Path(os.environ.get('MADAR_EVIDENCE','evidence/browser'));out.mkdir(parents=True,exist_ok=True);(out/'result.json').unlink(missing_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        server.DB=str(Path(tmp)/'smoke.db');server.SECURE=False
        core.bootstrap(server.DB,'smoke-admin','smoke-password-only')
        with core.connect(server.DB) as c:
            a=c.execute('SELECT * FROM users').fetchone()
            for role in ('employee','hr','finance','restricted'):
                eid=core.add_employee(c,a,{'number':role,'name':'موظف تجريبي '+role,'department':'الإدارة','base':500000,'balance':21})
                uid=core.add_user(c,a,{'username':'smoke-'+role,'password':'smoke-password-only','role':'hr' if role=='restricted' else role,'employee':eid})
                if role=='restricted':
                    profile=access.save(c,a,{'name':'دليل فقط','base_role':'hr','permissions':['directory.read']})
                    access.assign(c,a,{'user':uid,'profile':profile})
            flexible.save(c,a,{'name':'طلب تجريبي','description':'بيانات اصطناعية','fields':[{'key':'reason','label':'السبب','type':'text','required':True},{'key':'person','label':'الموظف المعني','type':'employee','required':True},{'key':'file','label':'المرفق','type':'attachment','required':True}],'steps':[{'type':'role','value':'hr'}]})
            fin=c.execute("SELECT * FROM users WHERE username='smoke-finance'").fetchone()
            insurance=social_insurance.submit(c,a,{'employee':1,'period':'2026-11','employee_amount':50000,'employer_amount':70001,'reference':'synthetic verified source'})
            social_insurance.decide(c,fin,{'id':insurance,'status':'approved'})
            run=core.draft(c,fin,{'period':'2026-11'});core.review(c,a,{'id':run})
            ac={k:accounting.create(c,a,{'code':k,'name':k,'kind':kind}) for k,kind in [('expense','expense'),('payable','liability'),('clearing','clearing')]}
            employer_mapping={k:accounting.create(c,a,{'code':'EMP-'+k,'name':'EMP-'+k,'kind':kind}) for k,kind in [('expense','expense'),('payable','liability')]}
            journal=accounting.propose(c,a,{'run':run,'note':'synthetic',**ac});accounting.decide(c,fin,{'id':journal,'decision':'reviewed','note':'synthetic review'})
        pg_url=os.environ.get('MADAR_BROWSER_PG_URL')
        if pg_url:
            from psycopg.conninfo import conninfo_to_dict
            import migrate_database
            if not conninfo_to_dict(pg_url).get('dbname','').endswith('_test'):raise ValueError('Disposable browser database required')
            migrate_database.import_sqlite(server.DB,pg_url);server.DB=pg_url
        http=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        threading.Thread(target=http.serve_forever,daemon=True).start()
        failures=[];checks=[]
        try:
            with sync_playwright() as p:
                executable=os.environ.get('CHROMIUM_PATH')
                b=p.chromium.launch(**({'executable_path':executable} if executable else {}),args=['--no-sandbox'])
                for role in ('admin','employee','hr','finance','restricted'):
                    context=b.new_context(viewport={'width':1440,'height':900});page=context.new_page();errors=[];violations=[]
                    page.on('pageerror',lambda e:errors.append(str(e)))
                    page.on('console',lambda m:violations.append(m.text) if m.type=='error' and 'Content Security Policy' in m.text else None)
                    page.goto(f'http://127.0.0.1:{http.server_port}/')
                    page.locator('#loginForm input[name=username]').fill('smoke-'+role)
                    page.locator('#loginForm input[name=password]').fill('smoke-password-only')
                    page.locator('#loginForm button').click();page.locator('#app').wait_for(state='visible')
                    page.wait_for_function('() => document.querySelector("#content").textContent.length>0')
                    routes=page.locator('#nav button').evaluate_all('(bs)=>bs.map(b=>b.dataset.page||b.dataset.restricted)') or [None]
                    def open_route(route):
                        page.locator('#app').wait_for(state='visible')
                        page.wait_for_function('() => document.querySelector("#content").getAttribute("aria-busy")!=="true"')
                        button=page.locator(f'#nav button[data-page="{route}"],#nav button[data-restricted="{route}"]')
                        if page.locator('#mobileMenu').is_visible() and page.locator('#mobileMenu').get_attribute('aria-expanded')!='true':page.locator('#mobileMenu').click()
                        group=button.locator('xpath=ancestor::details[1]')
                        if group.count() and not group.evaluate('(e)=>e.open'):group.locator('summary').first.click()
                        button.click()
                        page.wait_for_function('() => document.querySelector("#content").getAttribute("aria-busy")!=="true"')
                        page.wait_for_timeout(40)
                    for width,height in [(1440,900),(390,844),(844,390)]:
                        page.set_viewport_size({'width':width,'height':height})
                        for route in routes:
                            errors.clear()
                            if route:
                                open_route(route)
                            page.wait_for_timeout(40)
                            if errors:failures.append([role,width,route,'JS',errors[:]])
                            if page.evaluate('document.documentElement.scrollWidth > innerWidth+1'):failures.append([role,width,route,'overflow'])
                            if not page.locator('#content').inner_text().strip():failures.append([role,width,route,'empty content'])
                            if page.locator('#content table').count():failures.append([role,width,route,'table'])
                            checks.append([role,width,height,route])
                            if route in ('home','benefits','portal','employerCosts') or route is None:page.screenshot(path=str(out/f'{role}-{width}-{route or "directory"}.png'),full_page=True)
                    page.set_viewport_size({'width':1440,'height':900})
                    def go(route):open_route(route)
                    def submit(selector,path):
                        with page.expect_response(lambda r:r.url.endswith('/api/'+path) and r.request.method=='POST') as response:
                            page.locator(selector).click()
                        assert response.value.status==200, response.value.text()
                        page.wait_for_function('() => document.querySelector("#content").textContent.length>0')
                        page.wait_for_timeout(200)
                    if role=='admin':
                        go('benefits');page.locator('#insuranceDependent input[name=name]').fill('تابع تجريبي')
                        submit('#insuranceDependent button','benefits/dependent')
                        page.get_by_role('heading',name='تابع تجريبي',exact=True).wait_for()
                        go('ledger');page.locator('#reverseJournal input[name=period]').fill('2026-11')
                        page.locator('#reverseJournal input[name=note]').fill('تصحيح اصطناعي')
                        submit('#reverseJournal button','accounting/reverse')
                        page.get_by_role('heading',name='عكس #1 — 2026-11',exact=True).wait_for()
                        go('employerCosts');page.locator('#employerPropose select[name=expense]').select_option(str(ac['expense']))
                        page.locator('#employerPropose select[name=payable]').select_option(str(ac['payable']))
                        page.locator('#employerPropose input[name=note]').fill('إثبات تكلفة صاحب العمل الاصطناعية')
                        submit('#employerPropose button','employer-costs/propose')
                        page.get_by_role('heading',name='إثبات تكلفة #1 — 2026-11',exact=True).wait_for()
                    elif role=='employee':
                        go('flex');page.locator('[data-submit-flex]').first.click()
                        page.locator('#flexAnswer input[name=reason]').fill('طلب من اختبار المتصفح')
                        page.locator('#flexAnswer select[name=person]').select_option(index=1)
                        pdf=b'%PDF-1.4\nSynthetic browser file\n%%EOF'
                        page.locator('#flexAnswer input[type=file]').set_input_files({'name':'browser-evidence.pdf','mimeType':'application/pdf','buffer':pdf})
                        submit('#flexAnswer button','forms/submit')
                        page.get_by_text('طلب من اختبار المتصفح',exact=True).wait_for()
                        with page.expect_download() as downloaded:page.get_by_role('link',name='browser-evidence.pdf',exact=False).click()
                        assert Path(downloaded.value.path()).read_bytes()==pdf
                        page.screenshot(path=str(out/'employee-custom-request.png'),full_page=True)
                        def device_login(name,password):
                            device=b.new_context();tab=device.new_page();tab.goto(f'http://127.0.0.1:{http.server_port}/')
                            tab.locator('#loginForm input[name=username]').fill(name);tab.locator('#loginForm input[name=password]').fill(password);tab.locator('#loginForm button').click();tab.locator('#app').wait_for(state='visible')
                            return device,tab
                        device,tab=device_login('smoke-employee','smoke-password-only')
                        old_cookie=next(c['value'] for c in context.cookies() if c['name']=='sid')
                        page.reload();page.locator('#accountSecurity').click();page.wait_for_function('() => document.querySelectorAll("#personalSessions .record-card").length===2')
                        page.locator('#passwordChange input[name=password]').fill('smoke-password-only');page.locator('#passwordChange input[name=new_password]').fill('new-smoke-password-only')
                        submit('#passwordChange button','account/password')
                        page.wait_for_function('() => document.querySelectorAll("#personalSessions .record-card").length===1')
                        assert next(c['value'] for c in context.cookies() if c['name']=='sid')!=old_cookie
                        assert page.request.get(f'http://127.0.0.1:{http.server_port}/api/state',headers={'Cookie':'sid='+old_cookie}).status==401
                        tab.reload();tab.locator('#login').wait_for(state='visible');device.close()
                        page.locator('#accountClose').click()
                        device,tab=device_login('smoke-employee','new-smoke-password-only')
                        page.reload();page.locator('#accountSecurity').click();page.wait_for_function('() => document.querySelectorAll("#personalSessions .record-card").length===2')
                        page.locator('#sessionRevoke input[name=password]').fill('new-smoke-password-only');page.locator('#sessionRevoke select[name=target]').select_option('others')
                        submit('#sessionRevoke button','account/sessions/revoke');page.wait_for_function('() => document.querySelectorAll("#personalSessions .record-card").length===1')
                        tab.reload();tab.locator('#login').wait_for(state='visible');device.close()
                        page.set_viewport_size({'width':390,'height':844});assert not page.evaluate('document.documentElement.scrollWidth>innerWidth+1')
                        page.screenshot(path=str(out/'employee-mobile-personal-sessions.png'),full_page=True);page.locator('#accountClose').click()
                    elif role=='hr':
                        go('reviewInbox');assert page.locator('#content').inner_text().find('طلب مخصص')>=0
                        go('flex');submit('[data-flex-decision][data-choice=approved]','forms/decide')
                    elif role=='finance':
                        go('ledger');page.on('dialog',lambda d:d.accept('مراجعة مستقلة اصطناعية'))
                        submit('[data-reverse][data-decision=reviewed]','accounting/reverse_decide')
                        page.wait_for_function("() => document.querySelectorAll('[data-reverse]').length===0")
                        go('reviewInbox');assert 'تكلفة صاحب العمل' in page.locator('#content').inner_text()
                        go('employerCosts');submit('[data-employer-review][data-decision=reviewed]','employer-costs/decide')
                        page.locator('#employerCorrect select[name=expense]').select_option(str(employer_mapping['expense']))
                        page.locator('#employerCorrect select[name=payable]').select_option(str(employer_mapping['payable']))
                        page.locator('#employerCorrect input[name=note]').fill('تصحيح تعيين حسابات اصطناعي')
                        submit('#employerCorrect button','employer-costs/correct')
                        page.get_by_role('heading',name='تصحيح حسابات #2 — 2026-11',exact=True).wait_for()
                        page.screenshot(path=str(out/'finance-employer-correction.png'),full_page=True)
                        go('reports');page.locator('#reportForm select[name=kind]').select_option('employer_costing')
                        assert not page.locator('#reportDepartment').is_visible()
                        page.locator('#reportForm input[name=start]').fill('2026-11-01')
                        page.locator('#reportForm input[name=end]').fill('2026-11-30')
                        submit('#reportForm button','reports/run');page.locator('#reportExcel').wait_for()
                        with page.expect_download() as report:page.locator('#reportExcel').click()
                        assert Path(report.value.path()).read_bytes().startswith(b'PK')

                    elif role=='restricted':
                        device,tab=device_login('smoke-restricted','smoke-password-only')
                        tab.locator('#accountSecurity').click();tab.locator('#sessionRevoke').wait_for()
                        held=[]
                        def hold_state(route):
                            if held:route.continue_();return
                            response=route.fetch();held.append((route,response))
                        page.route('**/api/state',hold_state);page.evaluate('void load().catch(()=>{})');page.wait_for_timeout(150);assert len(held)==1
                        tab.locator('#sessionRevoke input[name=password]').fill('smoke-password-only')
                        with tab.expect_response(lambda r:r.url.endswith('/api/account/sessions/revoke') and r.request.method=='POST') as revoked:tab.locator('#sessionRevoke button').click()
                        assert revoked.value.status==200
                        page.evaluate("void api('state').catch(()=>{})");page.locator('#login').wait_for(state='visible')
                        held[0][0].fulfill(response=held[0][1]);page.wait_for_timeout(150)
                        assert page.locator('#app').is_hidden() and page.locator('#content').inner_text()==''
                        assert page.locator('#nav').inner_text()==''
                        device.close();page.unroute('**/api/state',hold_state)
                    if violations:failures.append([role,'CSP',violations])
                    # Keyboard focus is usable on rendered controls.
                    page.locator('input:visible,button:visible').first.focus()
                    page.keyboard.press('Tab')
                    assert page.evaluate('document.activeElement !== document.body')
                    context.close()
                context=b.new_context(viewport={'width':390,'height':844});page=context.new_page()
                page.goto(f'http://127.0.0.1:{http.server_port}/')
                page.locator('#loginForm input[name=username]').fill('smoke-admin');page.locator('#loginForm input[name=password]').fill('smoke-password-only');page.locator('#loginForm button').click()
                open_route('employerCosts')
                page.on('dialog',lambda d:d.accept('مراجعة مستقلة لتصحيح تكلفة صاحب العمل'))
                with page.expect_response(lambda r:r.url.endswith('/api/employer-costs/decide') and r.request.method=='POST') as review:
                    page.locator('[data-employer-review][data-decision=reviewed]').click()
                assert review.value.status==200
                page.wait_for_timeout(200);page.wait_for_function("() => document.querySelectorAll('[data-employer-review]').length===0")
                assert not page.evaluate('document.documentElement.scrollWidth > innerWidth+1')
                page.screenshot(path=str(out/'admin-mobile-employer-reviewed.png'),full_page=True)
                if not page.locator('#nav').is_visible():page.locator('#mobileMenu').click()
                open_route('itAdmin');page.locator('#accountStatusForm').wait_for(state='visible')
                target=page.evaluate("state.access_users.find(x=>x.username==='smoke-hr').id")
                def account_status(disabled):
                    form=page.locator('#accountStatusForm');form.locator('[name=user]').select_option(str(target));form.locator('[name=disabled]').select_option('1' if disabled else '0');form.locator('[name=reason]').fill('synthetic account lifecycle verification');form.locator('[name=password]').fill('smoke-password-only')
                    with page.expect_response(lambda r:r.url.endswith('/api/account/users/status') and r.request.method=='POST') as response:form.locator('button').click()
                    assert response.value.status==200
                    page.wait_for_function("() => document.querySelector('#accountStatusForm button') && !document.querySelector('#accountStatusForm button').disabled")
                account_status(True)
                probe=b.new_context();denied=probe.request.post(f'http://127.0.0.1:{http.server_port}/api/login',data={'username':'smoke-hr','password':'smoke-password-only'});assert denied.status==401;probe.close()
                account_status(False)
                probe=b.new_context();restored=probe.request.post(f'http://127.0.0.1:{http.server_port}/api/login',data={'username':'smoke-hr','password':'smoke-password-only'});assert restored.status==200;probe.close()
                for width,height in [(1440,900),(390,844),(844,390)]:
                    page.set_viewport_size({'width':width,'height':height});assert not page.evaluate('document.documentElement.scrollWidth>innerWidth+1');page.screenshot(path=str(out/f'admin-it-{width}.png'),full_page=True)
                context.close()
                b.close()
            result={'backend':'postgresql' if pg_url else 'sqlite','workflows':['benefit dependent creation','custom request with employee reference and PDF','authenticated PDF download exact bytes','HR custom request approval','admin reversal and independent finance review','employer cost recognition and independent review','employer mapping correction and independent admin review','employer cost report and XLSX download','password change rotates cookie and revokes other devices','personal session revocation with reauthentication','expired session clears cached UI and ignores delayed authentic state response','admin reauthenticated account disable and restore revokes sessions'],'checks':len(checks),'roles':5,'failures':failures,'coverage':checks}
            (out/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
            print(f'{len(checks)} role/page/viewport checks; {len(failures)} failures');print(failures)
            if failures:raise SystemExit(1)
        finally:http.shutdown();http.server_close()
if __name__=='__main__':main()

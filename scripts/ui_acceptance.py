"""RC55 synthetic-only UI acceptance. Real browsers, CSP intact, no external traffic.
Artifacts stay outside source by default. WebKit is not a Safari certification.
"""
import argparse,hashlib,io,json,os,sys,tempfile,threading,time,zipfile
from xml.etree import ElementTree as ET
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser',choices=['chromium','chrome','edge','webkit'],default='chromium')
    parser.add_argument('--output',required=True);parser.add_argument('--screenshots',action='store_true');parser.add_argument('--visual',action='store_true');parser.add_argument('--routes',default='');args=parser.parse_args()
    out=Path(args.output);out.mkdir(parents=True,exist_ok=True)
    os.environ['MADAR_DEMO_MODE']='1';os.environ['MADAR_ENV']='development';os.environ.pop('DATABASE_URL',None)
    import core,server
    from scripts.demo_seed import seed
    from playwright.sync_api import sync_playwright
    report={'browser':args.browser,'synthetic_only':True,'production':False,'checks':[],'failures':[],'axe':[],'measurements':[],'screenshots':[],'visual_stability':[],'visual_mask_note':'Native color-input swatches only are masked for repeat-image comparison; the hex values remain visible. Functional validation/upload is separately exercised. Marketing screenshots are unmasked.'}
    with tempfile.TemporaryDirectory(prefix='madar-rc55-ui-') as tmp:
        info=seed(Path(tmp)/'acceptance_demo.db',employees=64);server.DB=info['database'];server.SECURE=False
        class TestHandler(server.Handler):
            def _do_GET(self):
                if self.path=='/__test__/axe.js':
                    source=Path('node_modules/axe-core/axe.min.js').read_bytes()
                    self.send_response(200);self.send_header('Content-Type','text/javascript; charset=utf-8');self.send_header('Content-Length',str(len(source)));self.end_headers();self.wfile.write(source);return
                return super()._do_GET()
        http=server.ThreadingHTTPServer(('127.0.0.1',0),TestHandler);threading.Thread(target=http.serve_forever,daemon=True).start();origin=f'http://127.0.0.1:{http.server_port}'
        try:
            with sync_playwright() as p:
                options={'args':['--no-sandbox']}
                engine=p.chromium
                if args.browser=='chromium':options['executable_path']=os.environ.get('CHROMIUM_PATH','/usr/bin/chromium')
                elif args.browser in ('chrome','edge'):
                    metadata=json.loads(Path('/workspace/rc55-browsers/browsers.json').read_text());options['executable_path']=metadata[args.browser]['binary'];report['vendor_artifact']=metadata[args.browser]
                else:engine=p.webkit;options={}
                browser=engine.launch(**options);report['version']=browser.version
                context=browser.new_context(viewport={'width':1440,'height':1000},reduced_motion='reduce')
                context.route('**/*',lambda r:r.continue_() if r.request.url.startswith(origin+'/') or r.request.url.startswith(('data:','blob:')) else r.abort())
                page=context.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                def wait():
                    page.wait_for_function('() => document.querySelector("#app").hidden===false && document.querySelector("#content").getAttribute("aria-busy")!=="true"')
                    page.wait_for_timeout(100)
                def login(role):
                    page.goto(origin+'/?workspace=rawafed-demo');credentials=info['credentials'][role]
                    page.locator('#loginForm input[name=username]').fill(credentials['username']);page.locator('#loginForm input[name=password]').fill(credentials['password']);page.locator('#loginForm button').click();wait()
                def route(name):
                    wait();button=page.locator(f'#nav button[data-page="{name}"],#nav button[data-restricted="{name}"]')
                    if page.locator('#mobileMenu').is_visible() and page.locator('#mobileMenu').get_attribute('aria-expanded')!='true':page.locator('#mobileMenu').click()
                    group=button.locator('xpath=ancestor::details[1]')
                    if group.count() and not group.evaluate('(e)=>e.open'):group.locator('summary').first.click()
                    button.click();wait()
                def check(condition,label):
                    report['checks'].append(label)
                    if not condition:report['failures'].append(label)
                if args.screenshots:
                    page.goto(origin+'/?workspace=rawafed-demo');page.locator('#loginCompany').wait_for(state='visible');page.evaluate('() => document.fonts.ready.then(()=>true)')
                    for width,height in ((1440,1000),(390,844)):
                        page.set_viewport_size({'width':width,'height':height});shot=f'{args.browser}-{width}-login.png';page.screenshot(path=str(out/shot),full_page=True);report['screenshots'].append(shot)
                    page.set_viewport_size({'width':1440,'height':1000})
                login('admin')
                routes=page.locator('#nav [data-page]').evaluate_all('(bs)=>bs.map(b=>b.dataset.page)')
                if args.routes:routes=[r for r in routes if r in args.routes.split(',')]
                for width,height in ((1440,1000),(390,844)):
                    page.set_viewport_size({'width':width,'height':height})
                    for name in routes:
                        started=time.perf_counter();errors.clear();route(name)
                        if name=='employees':page.locator('#employeeCards [role=table]').wait_for()
                        check(not errors,f'{width}/{name}: no JavaScript errors')
                        check(not page.evaluate('document.documentElement.scrollWidth>innerWidth+1'),f'{width}/{name}: no horizontal overflow')
                        check(bool(page.locator('#content').inner_text().strip()),f'{width}/{name}: content present')
                        page.add_script_tag(url=origin+'/__test__/axe.js') if not page.evaluate('typeof window.axe!=="undefined"') else None
                        result=page.evaluate('''async()=>{const r=await axe.run(document.querySelector('#app'),{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa','wcag22aa']}});return {violations:r.violations.map(v=>({id:v.id,impact:v.impact,description:v.description,nodes:v.nodes.map(n=>({target:n.target,summary:n.failureSummary}))})),incomplete:r.incomplete.map(x=>x.id)}}''')
                        report['axe'].append({'width':width,'page':name,**result})
                        if result['violations']:report['failures'].append(f'{width}/{name}: axe violations')
                        report['measurements'].append({'width':width,'page':name,'navigation_ms':round((time.perf_counter()-started)*1000,2),'dom_elements':page.locator('*').count()})
                        if args.visual:
                            page.evaluate('() => document.fonts.ready.then(()=>true)')
                            one=page.screenshot(animations='disabled',caret='hide',mask=[page.locator('input[type=color]')]);page.wait_for_timeout(100);two=page.screenshot(animations='disabled',caret='hide',mask=[page.locator('input[type=color]')])
                            stable=one==two;report['visual_stability'].append({'page':name,'width':width,'identical':stable,'first_sha256':hashlib.sha256(one).hexdigest(),'second_sha256':hashlib.sha256(two).hexdigest()})
                            check(stable,f'{width}/{name}: stable repeated screenshot')
                            if not stable:(out/f'unstable-{width}-{name}-a.png').write_bytes(one);(out/f'unstable-{width}-{name}-b.png').write_bytes(two)
                        if args.screenshots:
                            shot=f'{args.browser}-{width}-{name}.png';page.screenshot(path=str(out/shot),full_page=True);report['screenshots'].append(shot)
                # Real server pagination, sorting, scoped profile, persistence and RTL/LTR.
                page.set_viewport_size({'width':1440,'height':1000});route('employees');page.locator('#employeeCards [role=table]').wait_for()
                check(page.locator('#employeeCards [data-row-index]').count()==25,'directory: server page has25 records from64')
                first=page.locator('#employeeCards [data-profile]').first.get_attribute('data-profile')
                page.locator('#employeeCards [data-grid-page="1"]').click();page.wait_for_timeout(400)
                check(page.locator('#employeeCards [data-profile]').first.get_attribute('data-profile')!=first,'directory: next server page differs')
                page.locator('#employeeCards [data-profile]').first.click();page.locator('#profileBody .employee-profile-heading').wait_for()
                check(page.locator('#profileBody').inner_text().strip()!='','directory: authenticated profile loaded')
                page.locator('#closeProfile').click()
                page.locator('#employeeSearch').fill('DEMO-0001');page.wait_for_function('() => document.querySelectorAll("#employeeCards [data-row-index]").length===1')
                for menu_width in (1440,390):
                    page.set_viewport_size({'width':menu_width,'height':1000 if menu_width==1440 else 844})
                    page.locator('#employeeCards .grid-column-menu summary').click()
                    check(not page.evaluate('document.documentElement.scrollWidth>innerWidth+1'),f'{menu_width}/single-row: column menu fits viewport')
                    page.locator('#employeeCards .grid-column-menu label').filter(has_text='الراتب الأساسي').first.locator('input').uncheck();page.wait_for_function('() => !document.querySelector("#employeeCards").hasAttribute("aria-busy")')
                    check(page.locator('#employeeCards [role=columnheader]').filter(has_text='الراتب الأساسي').count()==0,f'{menu_width}/single-row: lower column option remains clickable')
                    page.locator('#employeeCards .grid-column-menu summary').click();page.locator('#employeeCards .grid-column-menu label').filter(has_text='الراتب الأساسي').first.locator('input').check();page.wait_for_function('() => !document.querySelector("#employeeCards").hasAttribute("aria-busy")')
                page.set_viewport_size({'width':1440,'height':1000});route('attendance');route('employees');page.locator('#employeeCards [role=table]').wait_for()
                check(page.locator('#employeeSearch').input_value()=='DEMO-0001','directory: search survives navigating away and back')
                page.locator('#employeeSearch').fill('');page.wait_for_function('() => document.querySelectorAll("#employeeCards [data-row-index]").length===25')
                route('attendance');grid=page.locator('#content [data-grid-id]').first
                grid.locator('.grid-column-menu summary').click()
                grid.locator('.grid-column-menu label').filter(has_text='الحضور').first.locator('input').uncheck();page.wait_for_timeout(150)
                with page.expect_download() as exported:grid.locator('[data-grid-export]').click()
                workbook=zipfile.ZipFile(io.BytesIO(Path(exported.value.path()).read_bytes()))
                sheet=ET.fromstring(workbook.read('xl/worksheets/sheet1.xml'));ns={'s':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
                headers=[''.join(c.itertext()) for c in sheet.find('s:sheetData/s:row',ns)]
                check('الحضور' not in headers and 'الانصراف' in headers,'export: generic grid honors hidden columns through server workbook')
                page.wait_for_timeout(600)
                page.locator('#personalSettings').click();page.locator('#displayPreferences select[name=locale]').select_option('en')
                page.locator('#displayPreferences select[name=density]').select_option('compact')
                page.locator('#displayPreferences button:not([type=button])').click();page.locator('#workspaceDialog').wait_for(state='hidden')
                check(page.locator('html').get_attribute('dir')=='ltr','preferences: English LTR applied')
                page.reload();wait();check(page.locator('html').get_attribute('dir')=='ltr','preferences: locale survives reload')
                check(page.locator('html').get_attribute('data-density')=='compact','preferences: density survives reload')
                if args.screenshots:
                    shot=f'{args.browser}-1440-english-overview.png';page.screenshot(path=str(out/shot),full_page=True);report['screenshots'].append(shot)
                route('branding')
                page.locator('#brandForm input[name=display_name]').fill('روافد — هوية عرض مخصصة')
                page.locator('#brandForm input[name=primary_color]').fill('#ffffff')
                with page.expect_response(lambda r:r.url.endswith('/api/ui/brand') and r.request.method=='POST') as rejected:page.locator('#brandForm button:not([type=button])').click()
                check(rejected.value.status==400,'branding: inaccessible white action color rejected')
                check(page.locator('#brandForm input[name=display_name]').input_value()=='روافد — هوية عرض مخصصة','branding: recoverable failure retains input')
                page.locator('#brandForm input[name=primary_color]').fill('#167d5a')
                page.locator('#brandForm input[name=secondary_color]').fill('#4338ca')
                check(page.locator('.brand-preview h2').inner_text()=='روافد — هوية عرض مخصصة','branding: live text preview uses entered identity')
                from test_ui_workspace import png
                page.locator('#brandForm input[name=logo]').set_input_files({'name':'synthetic-logo.png','mimeType':'image/png','buffer':png()})
                with page.expect_response(lambda r:r.url.endswith('/api/ui/brand') and r.request.method=='POST') as saved:page.locator('#brandForm button:not([type=button])').click()
                check(saved.value.status==200,'branding: validated logo and identity saved')
                page.wait_for_function('() => document.querySelector("#companyLabel").textContent.includes("هوية عرض مخصصة")')
                check(page.locator('#companyAvatar img').count()==1,'branding: owned logo applied to shell')
                first_company_logo=page.locator('#companyAvatar img').get_attribute('src')
                check(page.locator('#companyLabel').evaluate('(e)=>getComputedStyle(e).color')=='rgb(67, 56, 202)','branding: stored secondary color applied to shell')
                for role in ('employee','manager','hr','finance','other'):
                    page.locator('#logout').click();page.locator('#login').wait_for(state='visible');page.wait_for_timeout(150);login(role)
                    check(page.evaluate('!document.querySelector("#content").textContent.includes("Foreign Secret")'),role+': scoped dashboard rendered')
                    if role=='other':
                        check('آفاق' in page.locator('#companyLabel').inner_text(),'second tenant identity applied')
                        check('روافد' not in page.locator('#content').inner_text(),'second tenant content excludes first brand')
                        check(page.locator('#companyAvatar img').count()==0,'second tenant does not reuse first logo')
                        check(page.locator('#companyLabel').evaluate('(e)=>getComputedStyle(e).color')=='rgb(51, 65, 85)','second tenant secondary color isolated')
                        check(page.locator('html').get_attribute('lang')=='ar','second tenant language preferences isolated')
                        check(page.request.get(origin+first_company_logo).status==404,'second tenant cannot fetch first tenant logo URL')
                context.close();browser.close()
        except Exception as error:
            report['failures'].append(type(error).__name__+': '+str(error)[:1800])
        finally:http.shutdown();http.server_close()
    (out/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'browser':args.browser,'checks':len(report['checks']),'failures':len(report['failures']),'axe_pages':len(report['axe']),'screenshots':len(report['screenshots'])}))
    if report['failures']:raise SystemExit(1)

if __name__=='__main__':main()

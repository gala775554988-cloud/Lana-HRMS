import os
import concurrent.futures, http.client, json, threading, unittest
import core, server
import test_employer_costs as fixture
os.environ.setdefault('MADAR_MFA_ENFORCEMENT','off')  # RC56: legacy HTTP fixtures; enforcement covered in test_rc56_security.py

class EmployerHTTPTest(unittest.TestCase):
    prepare=fixture.EmployerCostTest.prepare
    mapping=fixture.EmployerCostTest.mapping
    def setUp(self):
        fixture.EmployerCostTest.setUp(self);self.run=self.prepare();self.accounts=self.mapping()
        self.c.execute('UPDATE users SET password=?',(core.password_hash('synthetic-password'),));self.c.commit()
        self.old=server.DB;server.DB=self.c.execute('PRAGMA database_list').fetchone()[2]
        self.http=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler);threading.Thread(target=self.http.serve_forever,daemon=True).start()
    def tearDown(self):
        self.http.shutdown();self.http.server_close();server.DB=self.old;fixture.EmployerCostTest.tearDown(self)
    def request(self,path,data=None,headers=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.http.server_port,timeout=5)
        try:
            conn.request('GET' if data is None else 'POST',path,None if data is None else json.dumps(data),{'Content-Type':'application/json',**(headers or {})})
            r=conn.getresponse();return r.status,json.loads(r.read()),r.getheader('Set-Cookie')
        finally:conn.close()
    def login(self,name):
        code,_,cookie=self.request('/api/login',{'username':name,'password':'synthetic-password'});self.assertEqual(code,200)
        headers={'Cookie':cookie.split(';')[0]};code,state,_=self.request('/api/state',headers=headers);self.assertEqual(code,200)
        return {**headers,'X-CSRF-Token':state['csrf']}
    def test_role_scope_review_and_correction(self):
        admin,fin,hr,other=(self.login(str(i)) for i in (1,2,3,4))
        d={'run':self.run,'note':'recognize synthetic employer cost',**self.accounts}
        path='/api/employer-costs/propose'
        self.assertEqual(self.request(path,d)[0],401)
        self.assertEqual(self.request(path,d,{'Cookie':admin['Cookie']})[0],403)
        for actor in (hr,other):self.assertEqual(self.request(path,d,actor)[0],400)
        code,body,_=self.request(path,d,admin);self.assertEqual(code,200);j=body['id']
        review={'id':j,'decision':'reviewed','note':'independent'}
        self.assertEqual(self.request('/api/employer-costs/decide',review,admin)[0],400)
        self.assertEqual(self.request('/api/employer-costs/decide',review,other)[0],400)
        self.assertEqual(self.request('/api/employer-costs/decide',review,fin)[0],200)
        m=self.mapping('CORRECTED');self.c.commit()
        code,body,_=self.request('/api/employer-costs/correct',{'source':j,'period':'2026-11','note':'correct accounts',**m},fin);self.assertEqual(code,200)
        self.assertEqual(self.request('/api/employer-costs/decide',{'id':body['id'],'decision':'reviewed','note':'admin independent'},admin)[0],200)
        self.assertNotIn('employer_cost_journals',self.request('/api/state',headers=hr)[1])
        self.assertEqual(self.request('/api/state',headers=other)[1]['employer_cost_journals'],[])
    def test_concurrent_duplicate_proposals_are_serialized(self):
        admin=self.login('1');d={'run':self.run,'note':'concurrent synthetic proposal',**self.accounts}
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            statuses=list(pool.map(lambda _:self.request('/api/employer-costs/propose',d,admin)[0],range(2)))
        self.assertEqual(sorted(statuses),[200,400]);self.assertEqual(self.c.execute('SELECT count(*) FROM employer_cost_journals').fetchone()[0],1)

import tempfile,unittest,os,base64
from pathlib import Path
import core,flexible,portal
class FlexibleTest(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault('MADAR_DATA_KEYS','{"t1":"'+base64.b64encode(b'0123456789abcdef0123456789abcdef').decode()+'"}');os.environ.setdefault('MADAR_DATA_ACTIVE_KEY','t1');
        self.tmp=tempfile.TemporaryDirectory();p=Path(self.tmp.name)/'db';core.bootstrap(p,'admin','very-long-password');self.c=core.connect(p);self.a=self.c.execute('SELECT * FROM users').fetchone();self.e=[];self.u=[]
        for i,role in enumerate(['employee','employee','hr','finance']):
            eid=core.add_employee(self.c,self.a,{'number':str(i),'name':'Person '+str(i),'department':'HR','base':500000});self.e.append(eid)
            uid=core.add_user(self.c,self.a,{'username':'user'+str(i),'password':'very-long-password','role':role,'employee':eid});self.u.append(self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone())
        self.d={'name':'Equipment request','fields':[{'key':'item','label':'Item','type':'text','required':True},{'key':'count','label':'Count','type':'integer','required':False},{'key':'confirm','label':'Confirm','type':'boolean','required':True}], 'steps':[{'type':'role','value':'hr'},{'type':'role','value':'finance'}]};self.f=flexible.save(self.c,self.a,self.d)
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def submit(self):return flexible.submit(self.c,self.u[0],{'form_id':self.f,'version':1,'answers':{'item':'Chair','count':2,'confirm':False}})
    def decision(self,u,i,stage,decision='approved'):return flexible.decide(self.c,u,{'id':i,'stage':stage,'decision':decision,'note':'سبب الرفض' if decision=='rejected' else ''})
    def test_organization(self):
        flexible.org_name(self.c,self.a,{'name':'New org'});self.assertEqual(portal.identity(self.c,self.u[0])['organization'],'New org')
        with self.assertRaises(core.Error):flexible.org_name(self.c,self.u[0],{'name':'No'})
    def test_permissions(self):
        with self.assertRaises(core.Error):flexible.save(self.c,self.u[0],self.d)
        self.assertNotIn('steps',flexible.snapshot(self.c,self.u[0])['flex_forms'][0])
    def test_invalid_fields(self):
        for fields in [[],[self.d['fields'][0]]*2,[{'key':'bad key','label':'X','type':'text','required':True}]]:
            with self.assertRaises(core.Error):flexible.validate_fields(fields)
    def test_validation(self):
        for answers in [{'item':'X'},{'item':'X','confirm':True,'count':False},{'item':'X','confirm':'false'},{'item':'X','confirm':True,'extra':'x'}]:
            with self.assertRaises(core.Error):flexible.submit(self.c,self.u[0],{'form_id':self.f,'version':1,'answers':answers})
    def test_other_types(self):
        fields=flexible.validate_fields([{'key':'d','label':'D','type':'date','required':True},{'key':'s','label':'S','type':'select','required':True,'options':['A','B']},{'key':'t','label':'T','type':'textarea','required':True}]);self.assertEqual(flexible.validate_answers(fields,{'d':'2026-11-26','s':'B','t':'ok'})['s'],'B')
        with self.assertRaises(core.Error):flexible.validate_answers(fields,{'d':'2026-02-30','s':'B','t':'ok'})
    def test_workflow_and_privacy(self):
        i=self.submit();self.assertFalse(flexible.snapshot(self.c,self.u[1])['flex_requests']);self.assertFalse(flexible.snapshot(self.c,self.u[3])['flex_requests'])
        for u in [self.u[0],self.u[3],self.a]:
            with self.assertRaises(core.Error):self.decision(u,i,1)
        self.decision(self.u[2],i,1)
        with self.assertRaises(core.Error):self.decision(self.u[2],i,1)
        self.decision(self.u[3],i,2);self.assertEqual(flexible.snapshot(self.c,self.u[0])['flex_requests'][0]['status'],'approved');self.assertEqual(portal.snapshot(self.c,self.u[0])['employee_portal']['requests'][0]['kind'],'flex')
    def test_reject(self):
        i=self.submit();self.decision(self.u[2],i,1,'rejected');self.assertEqual(flexible.snapshot(self.c,self.u[0])['flex_requests'][0]['status'],'rejected')
        with self.assertRaises(core.Error):self.decision(self.u[3],i,2)
    def test_version(self):
        i=self.submit();flexible.save(self.c,self.a,{**self.d,'id':self.f,'version':1,'name':'Changed','enabled':False,'steps':[{'type':'role','value':'admin'}]});self.assertEqual(flexible.snapshot(self.c,self.u[0])['flex_forms'],[]);self.assertEqual(flexible.snapshot(self.c,self.u[0])['flex_requests'][0]['name'],self.d['name']);self.decision(self.u[2],i,1);self.decision(self.u[3],i,2)
        with self.assertRaises(core.Error):self.submit()
        with self.assertRaises(core.Error):flexible.save(self.c,self.a,{**self.d,'id':self.f,'version':1})
    def test_impossible_route(self):
        flexible.save(self.c,self.a,{**self.d,'id':self.f,'version':1,'steps':[{'type':'role','value':'hr'},{'type':'role','value':'hr'}]})
        with self.assertRaises(core.Error):flexible.submit(self.c,self.u[0],{'form_id':self.f,'version':2,'answers':{'item':'Chair','confirm':True}})
    def test_cross_org(self):
        org=self.c.execute("INSERT INTO organizations(name) VALUES ('Other')").lastrowid;fake={**dict(self.a),'org':org};self.assertEqual(flexible.snapshot(self.c,fake)['flex_forms'],[])
        with self.assertRaises(core.Error):flexible.save(self.c,fake,{**self.d,'id':self.f,'version':1})

import unittest,tempfile,base64,datetime as dt,os
from pathlib import Path
import core, documents as d, workforce
class DocumentsTest(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault('MADAR_DATA_KEYS','{"t1":"'+base64.b64encode(b'0123456789abcdef0123456789abcdef').decode()+'"}');os.environ.setdefault('MADAR_DATA_ACTIVE_KEY','t1');
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db';core.bootstrap(self.path,'admin','very-long-password');self.c=core.connect(self.path);self.a=self.c.execute('SELECT * FROM users').fetchone()
        def user(n,role):
            e=core.add_employee(self.c,self.a,dict(number=n,name=n,department='D',base=100));i=core.add_user(self.c,self.a,dict(username=n,password='very-long-password',role=role,employee=e));return self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone()
        self.e=user('employee','employee');self.other=user('other','employee');self.hr=user('hr','hr');self.fin=user('finance','finance');self.exp=str(d.today()+dt.timedelta(days=10));self.b=b'%PDF-1.4\n%%EOF';self.data=dict(employee=self.other['employee'],kind='residency',reference='X',expires=self.exp,content=base64.b64encode(self.b).decode())
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def upload(self):return d.upload(self.c,self.e,self.data)
    def approve(self,i):return d.decide(self.c,self.hr,dict(id=i,status='approved'))
    def test_upload_scope(self):
        i=self.upload();r=d.snapshot(self.c,self.e)['documents'][0];self.assertEqual(r['employee'],self.e['employee']);self.assertNotIn('content',r);self.assertEqual(d.download(self.c,self.e,i),self.b)
        for u in (self.other,self.fin):
            with self.assertRaises(core.Error):d.download(self.c,u,i)
    def test_expiry(self):
        i=self.upload();self.assertEqual(d.snapshot(self.c,self.hr)['expiry_alerts'],[]);self.approve(i);self.assertEqual(d.snapshot(self.c,self.hr)['expiry_alerts'][0]['days'],10);d.configure(self.c,self.a,dict(days=5));self.assertEqual(d.snapshot(self.c,self.hr)['expiry_alerts'],[])
    def test_renewal(self):
        i=self.upload();self.approve(i);j=d.upload(self.c,self.e,{**self.data,'replaces':i,'reference':'new','expires':str(d.today()+dt.timedelta(days=300))});self.approve(j);self.assertEqual([x['status'] for x in d.snapshot(self.c,self.e)['documents']],['approved','superseded']);self.assertEqual(d.snapshot(self.c,self.e)['expiry_alerts'],[])
    def test_invalid(self):
        for data in ({**self.data,'content':'bm90cGRm'},{**self.data,'expires':'2027-13-01'},{**self.data,'issued':'2099-01-01'}):
            with self.assertRaises(core.Error):d.upload(self.c,self.e,data)
    def test_independent_approval(self):
        i=d.upload(self.c,self.hr,{**self.data,'employee':self.e['employee']})
        with self.assertRaises(core.Error):self.approve(i)
        d.decide(self.c,self.a,dict(id=i,status='approved'))
        with self.assertRaises(core.Error):d.decide(self.c,self.a,dict(id=i,status='approved'))
    def test_letter(self):
        t=d.template(self.c,self.a,dict(title='تعريف',body='{{name}} — {{department}}'));i=d.request(self.c,self.e,dict(template=t))
        with self.assertRaises(core.Error):d.letter_download(self.c,self.e,i)
        d.letter_decide(self.c,self.hr,dict(id=i,status='approved'));self.assertIn(b'employee',d.letter_download(self.c,self.e,i))
        with self.assertRaises(core.Error):d.letter_download(self.c,self.other,i)
    def test_template_permission(self):
        with self.assertRaises(core.Error):d.template(self.c,self.e,dict(title='x',body='x'))
        with self.assertRaises(core.Error):d.template(self.c,self.a,dict(title='x',body='{{salary}}'))
    def test_contract_alert(self):
        workforce.contract(self.c,self.hr,dict(employee=self.e['employee'],kind='fixed',start=str(d.today()-dt.timedelta(days=10)),end=self.exp,reference='C1'));self.assertEqual(d.snapshot(self.c,self.e)['expiry_alerts'][0]['kind'],'contract');self.assertEqual(d.snapshot(self.c,self.other)['expiry_alerts'],[])
    def test_cross_org(self):
        i=self.upload();o=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('other',)).lastrowid;uid=self.c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(o,'outside',self.a['password'],'admin')).lastrowid;u=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone();self.assertEqual(d.snapshot(self.c,u)['documents'],[])
        with self.assertRaises(core.Error):d.download(self.c,u,i)
        with self.assertRaises(core.Error):d.decide(self.c,u,dict(id=i,status='approved'))

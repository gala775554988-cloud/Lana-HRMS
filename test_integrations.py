import tempfile, unittest
from pathlib import Path
import core, integrations, workforce

class IntegrationsTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db';core.bootstrap(self.path,'admin','very-long-password');self.c=core.connect(self.path);self.a=self.c.execute('SELECT * FROM users').fetchone();self.e=core.add_employee(self.c,self.a,{'number':'001','name':'Test','department':'HR','base':100});i=core.add_user(self.c,self.a,{'username':'emp','password':'very-long-password','role':'employee','employee':self.e});self.u=self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone()
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def preview(self,*rows):return integrations.preview(self.c,self.a,{'csv':','.join(integrations.HEADER)+'\n'+'\n'.join(rows),'source':'device'})
    def rows(self,b):return next(x['rows'] for x in integrations.snapshot(self.c,self.a)['attendance_imports'] if x['id']==b)
    def test_staged_and_apply(self):
        b=self.preview('001,2020-01-01,09:00,17:00');self.assertEqual(self.c.execute('SELECT COUNT(*) FROM attendance').fetchone()[0],0);self.assertEqual(integrations.apply(self.c,self.a,{'id':b}),1);self.assertEqual(self.c.execute('SELECT source FROM attendance').fetchone()[0],'import:device');self.assertEqual(self.rows(b)[0]['status'],'applied')
        with self.assertRaises(core.Error):integrations.apply(self.c,self.a,{'id':b})
    def test_invalid(self):
        b=self.preview('999,2020-01-01,09:00,17:00','001,2020-01-02,17:00,09:00','001,2999-01-01,09:00,17:00');self.assertEqual([r['status'] for r in self.rows(b)],['invalid']*3);self.assertEqual(integrations.apply(self.c,self.a,{'id':b}),0)
    def test_duplicate(self):
        row='001,2020-01-01,09:00,17:00';b=self.preview(row,row);self.assertEqual([r['status'] for r in self.rows(b)],['ready','duplicate']);integrations.apply(self.c,self.a,{'id':b});b=self.preview(row);self.assertEqual(self.rows(b)[0]['status'],'duplicate')
    def test_file_conflict(self):
        b=self.preview('001,2020-01-01,09:00,17:00','001,2020-01-01,08:00,17:00');self.assertEqual([r['status'] for r in self.rows(b)],['conflict','conflict']);self.assertEqual(integrations.apply(self.c,self.a,{'id':b}),0)
    def test_revalidate_conflict(self):
        b=self.preview('001,2020-01-01,09:00,17:00');workforce.attendance(self.c,self.a,{'employee':self.e,'day':'2020-01-01','arrival':'08:00','departure':'17:00'});self.assertEqual(integrations.apply(self.c,self.a,{'id':b}),0);self.assertEqual(self.rows(b)[0]['status'],'conflict');self.assertEqual(self.c.execute('SELECT arrival FROM attendance').fetchone()[0],'08:00')
    def test_archive_revalidate(self):
        b=self.preview('001,2020-01-01,09:00,17:00');workforce.archive(self.c,self.a,{'id':self.e,'active':False,'reason':'test'});self.assertEqual(integrations.apply(self.c,self.a,{'id':b}),0);self.assertEqual(self.rows(b)[0]['status'],'invalid')
    def test_cancel(self):
        b=self.preview('001,2020-01-01,09:00,17:00');integrations.cancel(self.c,self.a,{'id':b});self.assertEqual(self.c.execute('SELECT COUNT(*) FROM attendance').fetchone()[0],0)
        with self.assertRaises(core.Error):integrations.apply(self.c,self.a,{'id':b})
    def test_permissions(self):
        b=self.preview('001,2020-01-01,09:00,17:00');self.assertEqual(integrations.snapshot(self.c,self.u)['attendance_imports'],[])
        for fn,d in [(integrations.apply,{'id':b}),(integrations.preview,{}),(integrations.configure,{'provider':'attendance'})]:
            with self.assertRaises(core.Error):fn(self.c,self.u,d)
    def test_tenant(self):
        b=self.preview('001,2020-01-01,09:00,17:00');org=self.c.execute("INSERT INTO organizations(name) VALUES ('Other')").lastrowid;i=self.c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(org,'other',self.a['password'],'admin')).lastrowid;u=self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone();self.assertEqual(integrations.snapshot(self.c,u)['attendance_imports'],[])
        with self.assertRaises(core.Error):integrations.apply(self.c,u,{'id':b})
    def test_plan_is_not_connection(self):
        integrations.configure(self.c,self.a,{'provider':'attendance','reference':'pilot'});p=next(p for p in core.snapshot(self.c,self.a)['integration_plans'] if p['provider']=='attendance');self.assertEqual(p['reference'],'pilot');self.assertEqual(p['connection'],'not_connected')
    def test_bad_csv(self):
        for raw in ['wrong\n1','employee_number,day,arrival,departure\n','employee_number,day,arrival,departure\n1,2,3']:
            with self.assertRaises(core.Error):integrations.preview(self.c,self.a,{'csv':raw})

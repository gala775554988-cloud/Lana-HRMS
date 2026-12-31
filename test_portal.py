import tempfile, unittest
from pathlib import Path
import core, portal

class PortalTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();p=Path(self.tmp.name)/'db';core.bootstrap(p,'admin','very-long-password');self.c=core.connect(p);self.a=self.c.execute('SELECT * FROM users').fetchone()
        self.e=[];self.u=[]
        for i in range(2):
            e=core.add_employee(self.c,self.a,{'number':str(i),'name':'Employee '+str(i),'department':'HR','base':500000,'balance':14+i});self.e.append(e)
            uid=core.add_user(self.c,self.a,{'username':'emp'+str(i),'password':'very-long-password','role':'employee','employee':e});self.u.append(self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone())
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def hub(self,i=0):return core.snapshot(self.c,self.u[i])['employee_portal']
    def test_balance_profile(self):
        self.assertEqual(self.hub()['balance'],14);self.assertEqual(self.hub(1)['profile']['id'],self.e[1]);self.assertNotIn('base',self.hub()['profile'])
    def test_own_requests(self):
        for u in self.u:core.leave(self.c,u,{'start':'2026-12-01','end':'2026-12-02'})
        self.assertEqual(len(self.hub()['requests']),1);self.assertEqual(self.hub()['pending'],1);self.assertNotEqual(self.hub()['requests'][0]['id'],self.hub(1)['requests'][0]['id'])
    def test_contact_update(self):
        portal.save_contact(self.c,self.u[0],{'email':'me@example.com','phone':'+966 555-123456'});self.assertEqual(self.hub()['contact']['phone'],'+966555123456');self.assertEqual(self.hub(1)['contact']['email'],'');portal.save_contact(self.c,self.u[0],{'email':'','phone':''});self.assertEqual(self.hub()['contact']['phone'],'')
    def test_contact_invalid(self):
        for d in [{'email':'bad'},{'phone':'123'},{'phone':1},{'employee':self.e[1]},{'email':'<script>@a.com'}]:
            with self.assertRaises(core.Error):portal.save_contact(self.c,self.u[0],d)
    def test_admin_has_no_portal(self):
        self.assertIsNone(portal.snapshot(self.c,self.a)['employee_portal'])
        with self.assertRaises(core.Error):portal.save_contact(self.c,self.a,{'email':'a@b.com'})
    def test_archived(self):
        self.c.execute('UPDATE employees SET active=0 WHERE id=?',(self.e[0],));self.assertIsNone(portal.snapshot(self.c,self.u[0])['employee_portal'])
        with self.assertRaises(core.Error):portal.save_contact(self.c,self.u[0],{'phone':'1234567'})
    def test_audit_no_contact(self):
        portal.save_contact(self.c,self.u[0],{'email':'private@example.com'});r=self.c.execute("SELECT details FROM audit WHERE event='portal.contact.updated'").fetchone();self.assertNotIn('private',r[0])
    def test_org_isolation(self):
        org=self.c.execute("INSERT INTO organizations(name) VALUES ('Other')").lastrowid
        fake={'role':'employee','org':org,'employee':self.e[0],'id':self.u[0]['id']}
        self.assertIsNone(portal.snapshot(self.c,fake)['employee_portal'])
        with self.assertRaises(core.Error):portal.save_contact(self.c,fake,{'phone':'1234567'})

import base64, hashlib, json, unittest
import core, flexible, access
import test_flexible as fixture

class FlexibleFilesTest(unittest.TestCase):
    setUp=fixture.FlexibleTest.setUp
    tearDown=fixture.FlexibleTest.tearDown
    pdf=b'%PDF-1.4\nSynthetic attachment\n%%EOF'
    def setup_form(self,required=True,steps=None):
        self.f=flexible.save(self.c,self.a,{'name':'Attached request','fields':[
            {'key':'person','label':'Person','type':'employee','required':required},
            {'key':'file','label':'Attachment','type':'attachment','required':required}],
            'steps':steps or [{'type':'role','value':'hr'},{'type':'role','value':'finance'}]})
    def answers(self):return {'person':self.e[1],'file':{'filename':'شهادة.pdf','content':base64.b64encode(self.pdf).decode()}}
    def send(self,answers=None):return flexible.submit(self.c,self.u[0],{'form_id':self.f,'version':1,'answers':self.answers() if answers is None else answers})
    def attachment(self,i):return self.c.execute('SELECT id FROM flex_attachments WHERE request_id=?',(i,)).fetchone()[0]
    def review(self,u,i,stage):return flexible.decide(self.c,u,{'id':i,'stage':stage,'decision':'approved'})
    def test_snapshot_freezes_employee_and_excludes_blob(self):
        self.setup_form();i=self.send();row=flexible.snapshot(self.c,self.u[0])['flex_requests'][0]
        self.assertEqual(row['answers']['person'],{'id':self.e[1],'name':'Person 1'})
        self.assertNotIn('content',row['answers']['file']);self.assertEqual(row['answers']['file']['sha256'],hashlib.sha256(self.pdf).hexdigest())
        self.c.execute('UPDATE employees SET name=? WHERE id=?',('Renamed',self.e[1]))
        self.assertEqual(flexible.snapshot(self.c,self.u[0])['flex_requests'][0]['answers']['person']['name'],'Person 1')
        self.assertEqual(flexible.download(self.c,self.u[0],self.attachment(i)),self.pdf)
    def test_current_reviewer_and_history_only(self):
        self.setup_form();i=self.send();aid=self.attachment(i)
        self.assertEqual(flexible.download(self.c,self.u[2],aid),self.pdf)
        for u in (self.u[1],self.u[3],self.a):
            with self.assertRaises(core.Error):flexible.download(self.c,u,aid)
        self.review(self.u[2],i,1);self.assertEqual(flexible.download(self.c,self.u[3],aid),self.pdf)
        self.review(self.u[3],i,2)
        for u in (self.u[0],self.u[2],self.u[3]):self.assertEqual(flexible.download(self.c,u,aid),self.pdf)
    def test_picker_is_minimal_and_opt_in(self):
        self.assertEqual(flexible.snapshot(self.c,self.u[0])['flex_employee_options'],[])
        self.setup_form();options=flexible.snapshot(self.c,self.u[0])['flex_employee_options']
        self.assertEqual(set(options[0]),{'id','name'});self.assertEqual(len(options),4)
        self.assertEqual(flexible.snapshot(self.c,self.u[2])['flex_employee_options'],[])
        self.c.execute('UPDATE flex_forms SET enabled=0 WHERE id=?',(self.f,))
        self.assertEqual(flexible.snapshot(self.c,self.u[0])['flex_employee_options'],[])
    def test_wrong_tenant_or_archived_employee_rejected(self):
        self.setup_form();org=self.c.execute("INSERT INTO organizations(name) VALUES('Other')").lastrowid
        fake={**dict(self.a),'org':org};eid=core.add_employee(self.c,fake,{'number':'external','name':'External','department':'X','base':0})
        for selected in (eid,True,999999):
            with self.assertRaises(core.Error):self.send({**self.answers(),'person':selected})
        self.c.execute('UPDATE employees SET active=0 WHERE id=?',(self.e[1],))
        with self.assertRaises(core.Error):self.send()
        self.assertEqual(self.c.execute('SELECT count(*) FROM flex_attachments').fetchone()[0],0)
        self.assertNotIn(eid,[e['id'] for e in flexible.snapshot(self.c,self.u[0])['flex_employee_options']])
    def test_cross_tenant_and_restricted_download(self):
        self.setup_form();i=self.send();aid=self.attachment(i)
        org=self.c.execute("INSERT INTO organizations(name) VALUES('Other')").lastrowid
        fake={**dict(self.a),'org':org}
        with self.assertRaises(core.Error):flexible.download(self.c,fake,aid)
        p=access.save(self.c,self.a,{'name':'Read only','base_role':'hr','permissions':['directory.read','forms.read']})
        access.assign(self.c,self.a,{'user':self.u[2]['id'],'profile':p})
        with self.assertRaises(access.Denied):flexible.download(self.c,self.u[2],aid)
    def test_invalid_filename_and_content(self):
        self.setup_form()
        invalid=[{'filename':n,'content':self.answers()['file']['content']} for n in ('../file.pdf','x\\file.pdf','file.pdf\r\nX: evil','file.exe','x\x00.pdf')]
        invalid += [{'filename':'ok.pdf','content':'<script>alert(1)</script>'},{'filename':'ok.pdf','content':base64.b64encode(b'not pdf').decode()},{'filename':'ok.pdf','content':False},{'filename':'ok.pdf','content':self.answers()['file']['content'],'extra':'x'}]
        for file in invalid:
            with self.subTest(file=file['filename']),self.assertRaises(core.Error):self.send({**self.answers(),'file':file})
        self.assertEqual(self.c.execute('SELECT count(*) FROM flex_attachments').fetchone()[0],0)
    def test_required_and_optional(self):
        self.setup_form()
        with self.assertRaises(core.Error):self.send({})
        self.c.execute('DELETE FROM flex_forms WHERE id=?',(self.f,));self.setup_form(required=False)
        i=self.send({});self.assertEqual(flexible.snapshot(self.c,self.u[0])['flex_requests'][0]['answers'],{})
        self.assertIsNotNone(i)
    def test_aggregate_size_and_single_file_size(self):
        self.setup_form();file={'filename':'large.pdf','content':base64.b64encode(b'%PDF-'+b'x'*1048576+b'%%EOF').decode()}
        with self.assertRaises(core.Error):self.send({**self.answers(),'file':file})
        fields=[{'key':k,'label':k,'type':'attachment','required':True} for k in ('a','b')]
        content=base64.b64encode(b'%PDF-'+b'x'*600000+b'%%EOF').decode()
        with self.assertRaises(core.Error):flexible.validate_answers(fields,{k:{'filename':k+'.pdf','content':content} for k in ('a','b')})
    def test_impossible_route_leaves_no_orphan_attachment(self):
        self.setup_form(steps=[{'type':'role','value':'hr'},{'type':'role','value':'hr'}])
        with self.assertRaises(core.Error):self.send()
        self.assertEqual(self.c.execute('SELECT count(*) FROM flex_attachments').fetchone()[0],0)
        self.assertEqual(self.c.execute('SELECT count(*) FROM flex_requests').fetchone()[0],0)
    def test_upgrade_from_49_preserves_legacy_request(self):
        i=fixture.FlexibleTest.submit(self)
        before=tuple(self.c.execute('SELECT definition,answers FROM flex_requests WHERE id=?',(i,)).fetchone())
        self.c.execute('DROP TABLE flex_attachments');self.c.execute('DELETE FROM schema_migrations WHERE version=50');self.c.commit()
        path=self.c.execute('PRAGMA database_list').fetchone()[2];core.initialize(path)
        self.assertEqual(tuple(self.c.execute('SELECT definition,answers FROM flex_requests WHERE id=?',(i,)).fetchone()),before)
        self.setup_form();new=self.send();self.assertEqual(flexible.download(self.c,self.u[0],self.attachment(new)),self.pdf)
    def test_encrypted_restore_keeps_attachments_and_audit(self):
        import os, backup
        from pathlib import Path
        from unittest.mock import patch
        from cryptography.fernet import Fernet
        self.setup_form();i=self.send();aid=self.attachment(i);self.c.commit()
        path=self.c.execute('PRAGMA database_list').fetchone()[2];root=Path(self.tmp.name)
        with patch.dict(os.environ,{'MADAR_BACKUP_KEY':Fernet.generate_key().decode()}):
            backup.encrypted_backup(path,root/'files.enc');backup.encrypted_restore(root/'files.enc',root/'restored.db')
        core.initialize(root/'restored.db')
        with core.connect(root/'restored.db') as restored:
            self.assertEqual(flexible.download(restored,self.u[0],aid),self.pdf)
            self.assertTrue(restored.execute("SELECT 1 FROM audit WHERE event='flex.request.created'").fetchone())
            self.assertEqual(restored.execute('PRAGMA foreign_key_check').fetchall(),[])

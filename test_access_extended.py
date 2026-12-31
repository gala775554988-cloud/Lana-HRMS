import unittest,datetime as dt,base64
import core,access,documents,tasks,structure
from test_access import AccessTest

class ExtendedAccessTest(AccessTest):
 def update(self,permissions,branch=True):
  access.save(self.c,self.a,{'id':self.p,'name':'Limited','base_role':'hr','branch':self.b[0] if branch else None,'permissions':['directory.read',*permissions]})
 def test_all_hr_projections(self):
  self.update(sorted(access.PERMISSIONS['hr']-{'directory.read'}))
  s=core.snapshot(self.c,self.u);self.assertEqual(set(s['access_sections']),{k for k,v in access.READ_RESOURCES.items() if 'hr' in v[0]});self.assertNotIn('payroll',s)
  self.assertNotIn('content',s['access_sections']['documents.read']['columns'])
 def test_scoped_document_download(self):
  ids=[]
  for e in self.e:
   ids.append(documents.upload(self.c,self.a,{'employee':e,'kind':'other','reference':'test','content':base64.b64encode(b'%PDF-1.4\n%%EOF').decode()}))
  self.update(['documents.read']);s=core.snapshot(self.c,self.u);self.assertEqual([r['id'] for r in s['access_sections']['documents.read']['rows']],[ids[0]])
  with self.assertRaises(access.Denied):access.guard_download(self.c,self.u,'documents',ids[0])
  self.update(['documents.read','documents.download']);access.guard_download(self.c,self.u,'documents',ids[0]);self.assertTrue(documents.download(self.c,self.u,ids[0]).startswith(b'%PDF'))
  for i in [ids[1],99999]:
   with self.assertRaises(access.Denied):access.guard_download(self.c,self.u,'documents',i)
  with self.assertRaises(access.Denied):access.guard_download(self.c,self.u,'letters',ids[0])
 def test_task_creation_scope(self):
  self.update(['tasks.read','tasks.create']);d={'assignee':self.e[0],'title':'test','due':str(dt.date.today()+dt.timedelta(days=3))}
  access.guard(self.c,self.u,'/api/tasks/create',d);i=tasks.create(self.c,self.u,d);tasks.create(self.c,self.a,{**d,'assignee':self.e[1]})
  self.assertEqual([r['id'] for r in core.snapshot(self.c,self.u)['access_sections']['tasks.read']['rows']],[i])
  with self.assertRaises(access.Denied):access.guard(self.c,self.u,'/api/tasks/create',{**d,'assignee':self.e[1]})
  with self.assertRaises(access.Denied):access.guard(self.c,self.u,'/api/tasks/transition',{'id':i,'status':'closed'})
 def test_finance_scope(self):
  f=core.add_user(self.c,self.a,{'username':'finance','role':'finance','password':'very-long-password'});u=self.c.execute('SELECT * FROM users WHERE id=?',(f,)).fetchone();run=core.draft(self.c,self.a,{'period':'2025-02'})
  p=access.save(self.c,self.a,{'name':'finance limited','base_role':'finance','branch':self.b[0],'permissions':sorted(access.PERMISSIONS['finance'])});access.assign(self.c,self.a,{'user':f,'profile':p});s=core.snapshot(self.c,u);rows=s['access_sections']['payroll.read']['rows'];self.assertEqual(len(rows),1);self.assertEqual(rows[0]['employee_name'],'1');self.assertEqual(rows[0]['run'],run)
  self.assertNotIn('documents.read',s['access_sections']);self.assertNotIn('payroll',s);self.assertNotIn('base',s['employees'][0]);
  with self.assertRaises(access.Denied):access.guard(self.c,u,'/api/payroll/review',{'id':run})
 def test_new_dependencies(self):
  for k in ['tasks.create','documents.download','letters.download']:
   with self.assertRaises(core.Error):self.update([k])
 def test_forms_no_elevation(self):
  self.update(['forms.read']);self.assertEqual(core.snapshot(self.c,self.u)['access_sections']['forms.read']['rows'],[])
 def test_new_sections_revoke(self):
  self.update(['documents.read','tasks.read']);self.assertIn('tasks.read',core.snapshot(self.c,self.u)['access_sections']);self.update([]);self.assertEqual(core.snapshot(self.c,self.u)['access_sections'],{})
# Avoid re-running inherited baseline cases in this module.
for name in list(vars(AccessTest)):
 if name.startswith('test_'):setattr(ExtendedAccessTest,name,None)
del AccessTest

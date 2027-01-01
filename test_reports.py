import unittest,tempfile,io,zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
import core,reports
class ReportsTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();p=Path(self.tmp.name)/'db';core.bootstrap(p,'admin','very-long-password');self.c=core.connect(p);self.u=self.c.execute('SELECT * FROM users').fetchone();self.e=core.add_employee(self.c,self.u,{'number':'001','name':'=1+1','department':'HR','base':500000,'allowance':100000,'balance':10});self.d={'start':'2026-11-01','end':'2026-11-30'}
    def tearDown(self):self.c.close();self.tmp.cleanup()
    def role(self,role,employee=None):
        i=core.add_user(self.c,self.u,{'username':role,'password':'very-long-password','role':role,'employee':employee});return self.c.execute('SELECT * FROM users WHERE id=?',(i,)).fetchone()
    def test_employees(self):
        r=reports.build(self.c,self.u,{'kind':'employees','department':'HR'});self.assertEqual(r['rows'],[['001','=1+1','HR','نشط']]);self.assertEqual(reports.build(self.c,self.u,{'kind':'employees','active':'archived'})['rows'],[])
    def test_no_payroll_hr(self):
        with self.assertRaises(core.Error):reports.build(self.c,self.role('hr'),{'kind':'payroll',**self.d})
    def test_no_reports_employee(self):
        u=self.role('employee',self.e)
        with self.assertRaises(core.Error):reports.build(self.c,u,{'kind':'employees'})
        self.assertEqual(reports.preferences(self.c,u)['report_options'],{})
    def test_payroll(self):
        core.draft(self.c,self.u,{'period':'2026-11'});r=reports.build(self.c,self.role('finance'),{'kind':'payroll',**self.d});self.assertEqual(r['rows'],[['2026-11','مسودة',1,6000.0]])
    def test_leave_overlap(self):
        core.leave(self.c,self.u,{'employee':self.e,'start':'2026-10-31','end':'2026-11-02'});self.assertEqual(len(reports.build(self.c,self.u,{'kind':'leave',**self.d})['rows']),1)
    def test_dates(self):
        with self.assertRaises(core.Error):reports.build(self.c,self.u,{'kind':'tasks','start':'2026-11-30','end':'2026-11-01'})
    def test_tenant(self):
        org=self.c.execute('INSERT INTO organizations(name) VALUES (?)',('Other',)).lastrowid;uid=self.c.execute('INSERT INTO users(org,username,password,role) VALUES (?,?,?,?)',(org,'other',self.u['password'],'admin')).lastrowid;other=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone();self.assertEqual(reports.build(self.c,other,{'kind':'employees'})['rows'],[])
    def test_preferences(self):
        reports.save_preferences(self.c,self.u,{'widgets':['tasks','employees']});self.assertEqual(reports.preferences(self.c,self.u)['dashboard_widgets'],['tasks','employees']);u=self.role('hr');self.assertNotIn('payroll',reports.preferences(self.c,u)['dashboard_widgets']);self.assertIn('leave',reports.preferences(self.c,u)['dashboard_widgets']);
        with self.assertRaises(core.Error):reports.save_preferences(self.c,u,{'widgets':['payroll']})
    def test_xlsx_no_formulas(self):
        b=reports.xlsx(reports.build(self.c,self.u,{'kind':'employees'}));z=zipfile.ZipFile(io.BytesIO(b));root=ET.fromstring(z.read('xl/worksheets/sheet1.xml'));ns={'s':reports.NS};cell=root.find('.//s:c[@r="B2"]',ns);self.assertEqual(cell.attrib['t'],'inlineStr');self.assertEqual(cell.find('s:is/s:t',ns).text,'=1+1');self.assertIsNone(cell.find('s:f',ns))
    def test_audit(self):
        reports.build(self.c,self.u,{'kind':'employees'});self.assertEqual(self.c.execute("SELECT count(*) FROM audit WHERE event='report.generated'").fetchone()[0],1)

class WorkbookBrandTest(unittest.TestCase):
    def test_header_and_literal_cells_preserve_financial_coordinates(self):
        workbook=reports.xlsx({'title':'Test report','brand':{'display_name':'Company &A','letterhead':'Synthetic only'},'headers':['Name','Money'],'rows':[['=1+1',123.45]]})
        archive=zipfile.ZipFile(io.BytesIO(workbook));root=ET.fromstring(archive.read('xl/worksheets/sheet1.xml'));ns={'s':reports.NS}
        self.assertIn('Company &&A',root.find('s:headerFooter/s:oddHeader',ns).text)
        self.assertEqual(root.find('.//s:c[@r="B2"]/s:v',ns).text,'123.45')
        self.assertEqual(root.find('.//s:c[@r="A2"]',ns).attrib['t'],'inlineStr')
        self.assertNotIn('<f>',archive.read('xl/worksheets/sheet1.xml').decode())

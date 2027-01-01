import unittest
import core, costing, reports
import test_personnel_changes as fixture

class CostingTest(fixture.PersonnelTest):
 def centers(self):
    return [costing.create(self.c,self.a,{'kind':'project','code':k,'name':k}) for k in ('P1','P2')]
 def plan(self,ids,period='2026-11',bps=(3333,6667)):
    return costing.propose(self.c,self.a,{'employee':self.e,'effective':period,'note':'Allocation','parts':[{'center':k,'bps':b} for k,b in zip(ids,bps)]})
 def accept(self,i,u=None):return costing.decide(self.c,u if u is not None else self.f,{'id':i,'decision':'approved','note':'Reviewed'})
 def test_center_scope(self):
    b=self.c.execute('SELECT id FROM branches WHERE org=1').fetchone()[0];d=self.c.execute('SELECT id FROM departments WHERE org=1').fetchone()[0]
    for k,v in [('branch',b),('department',d)]:costing.create(self.c,self.a,{'kind':k,k:v,'code':k,'name':k})
    with self.assertRaises(core.Error):costing.create(self.c,self.other,{'kind':'branch','branch':b,'code':'x','name':'x'})
    with self.assertRaises(core.Error):costing.create(self.c,self.h,{'kind':'project','code':'x','name':'x'})
 def test_plan_validation(self):
    ids=self.centers()
    for parts,bps in [(ids,(5000,4999)),([ids[0],ids[0]],(5000,5000)),(ids,(True,9999)),([ids[0],999],(5000,5000))]:
      with self.assertRaises(core.Error):self.plan(parts,bps=bps)
    i=self.plan(ids)
    with self.assertRaises(core.Error):self.plan(ids)
    with self.assertRaises(core.Error):self.accept(i,self.a)
    with self.assertRaises(core.Error):self.accept(i,self.other)
    self.accept(i)
    with self.assertRaises(core.Error):self.accept(i)
 def test_snapshot_frozen(self):
    ids=self.centers();i=self.plan(ids);self.accept(i);r=core.draft(self.c,self.f,{'period':'2026-11'})
    old=[tuple(x) for x in self.c.execute('SELECT center,gross,net FROM cost_run_parts WHERE run=? ORDER BY center',(r,))];self.assertEqual(old,[(ids[0],166650,166650),(ids[1],333350,333350)])
    with self.assertRaises(core.Error):self.plan(ids,'2026-10')
    j=self.plan(ids,'2026-12',(1000,9000));self.accept(j);r2=core.draft(self.c,self.f,{'period':'2026-12'})
    self.assertEqual([tuple(x) for x in self.c.execute('SELECT center,gross,net FROM cost_run_parts WHERE run=? ORDER BY center',(r,))],old)
    self.assertEqual(self.c.execute('SELECT gross FROM cost_run_parts WHERE run=? AND center=?',(r2,ids[0])).fetchone()[0],50000)
 def test_pending_rolls_back(self):
    i=self.plan(self.centers())
    with self.assertRaises(core.Error):core.draft(self.c,self.f,{'period':'2026-11'})
    self.assertEqual(self.c.execute('SELECT COUNT(*) FROM payroll').fetchone()[0],0)
    costing.decide(self.c,self.f,{'id':i,'decision':'rejected','note':'No'})
    r=core.draft(self.c,self.f,{'period':'2026-11'});self.assertEqual(tuple(self.c.execute('SELECT code,gross,net FROM cost_run_parts WHERE run=?',(r,)).fetchone()),('UNALLOCATED',500000,500000))
 def test_report_and_privacy(self):
    i=self.plan(self.centers());self.accept(i);core.draft(self.c,self.f,{'period':'2026-11'});self.assertEqual(costing.snapshot(self.c,self.h),{});self.assertEqual(costing.snapshot(self.c,self.other)['cost_summary'],[])
    d={'kind':'costing','start':'2026-11-01','end':'2026-11-30'};report=reports.build(self.c,self.f,d);self.assertEqual(sum(r[4] for r in report['rows']),5000);self.assertTrue(reports.xlsx(report).startswith(b'PK'))
    with self.assertRaises(core.Error):reports.build(self.c,self.h,d)
    self.assertEqual(reports.build(self.c,self.other,d)['rows'],[])
 def test_rounding(self):
    for n in range(31):
      s=costing.split(n,[(1,3333),(2,3333),(3,3334)]);self.assertEqual(sum(s.values()),n);self.assertTrue(all(v>=0 for v in s.values()))
 def test_adjusted_gross_and_net(self):
    import payroll_extra
    ids=self.centers();i=self.plan(ids);self.accept(i)
    for kind,amount in [('bonus',10001),('deduction',5001)]:
      a=payroll_extra.create(self.c,self.a,{'employee':self.e,'period':'2026-11','kind':kind,'reference':kind,'note':'test','amount':amount});payroll_extra.decide(self.c,self.f,{'id':a,'status':'approved'})
    run=core.draft(self.c,self.f,{'period':'2026-11'});self.assertEqual(tuple(self.c.execute('SELECT SUM(gross),SUM(net) FROM cost_run_parts WHERE run=?',(run,)).fetchone()),(510001,505000))
if __name__=='__main__':unittest.main()

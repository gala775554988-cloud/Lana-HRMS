import unittest
import core, planning, personnel_changes as pc
from test_personnel_changes import PersonnelTest
class PlanningTest(PersonnelTest):
    def plan(self,**kw):return planning.propose(self.c,self.a,dict({'position':self.p2,'year':2026,'target':3,'annual_budget':24000000,'note':'Annual plan'},**kw))
    def approve(self,i,decision='approved'):return planning.decide(self.c,self.f,{'id':i,'decision':decision,'note':'Reviewed'})
    def annual(self,**kw):return planning.annual(self.c,self.a,dict({'kind':'salary','year':2026,'employee':self.e,'effective':'2026-12-01','reason':'Annual review','base':600000,'allowance':100000},**kw))
    def test_plan_review_and_gap(self):
        i=self.plan();self.assertEqual(planning.snapshot(self.c,self.h)['workforce_plans'],[])
        with self.assertRaises(core.Error):planning.decide(self.c,self.a,{'id':i,'decision':'approved','note':'Self'})
        self.approve(i);p=planning.snapshot(self.c,self.f)['workforce_plans'][0];self.assertEqual((p['current'],p['gap'],p['annualized_current'],p['budget_gap']),(1,2,6000000,18000000));self.assertTrue(p['active'])
        self.assertNotIn('annual_budget',planning.snapshot(self.c,self.h)['workforce_plans'][0]);self.assertNotIn('annualized_current',planning.snapshot(self.c,self.h)['workforce_plans'][0]);self.assertEqual(planning.snapshot(self.c,self.other)['workforce_plans'],[])
    def test_revision_and_rejection(self):
        i=self.plan()
        with self.assertRaises(core.Error):self.plan()
        self.approve(i);j=self.plan(target=4);self.approve(j,'rejected');self.assertEqual(planning.snapshot(self.c,self.h)['workforce_plans'][0]['id'],i)
        k=self.plan(target=5);self.approve(k);self.assertEqual(planning.snapshot(self.c,self.h)['workforce_plans'][0]['id'],k);self.assertEqual(len(planning.snapshot(self.c,self.f)['workforce_plans']),3)
        with self.assertRaises(core.Error):self.approve(k)
    def test_validation(self):
        for kw in ({'target':True},{'target':0},{'annual_budget':0},{'year':True},{'position':99999}):
            with self.assertRaises(core.Error):self.plan(**kw)
        with self.assertRaises(core.Error):planning.propose(self.c,self.h,{'position':self.p2,'year':2026,'target':1,'annual_budget':1000,'note':'X'})
    def test_annual_salary(self):
        i=self.annual();self.assertEqual(planning.snapshot(self.c,self.f)['annual_reviews'][0]['change_id'],i);self.assertFalse(planning.snapshot(self.c,self.h)['annual_reviews']);self.assertEqual(self.c.execute('SELECT base FROM employees WHERE id=?',(self.e,)).fetchone()[0],500000)
        self.decide(self.f,i);self.assertEqual(planning.snapshot(self.c,self.f)['annual_reviews'][0]['status'],'approved')
        pc.cancel(self.c,self.a,{'id':i,'reason':'withdraw'})
        with self.assertRaises(core.Error):self.annual()
    def test_annual_promotion(self):
        i=self.annual(kind='promotion',position=self.p,effective='2026-11-01');self.assertEqual(planning.snapshot(self.c,self.h)['annual_reviews'][0]['change_id'],i);self.assertFalse(planning.snapshot(self.c,self.f)['annual_reviews']);self.assertEqual(self.c.execute('SELECT position FROM org_assignments WHERE employee=?',(self.e,)).fetchone()[0],self.p2)
    def test_invalid_annual_not_recorded(self):
        for kw in ({'year':2025},{'base':0},{'employee':99999}):
            with self.assertRaises(core.Error):self.annual(**kw)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM annual_reviews').fetchone()[0],0)
        self.annual()
if __name__=='__main__':unittest.main()

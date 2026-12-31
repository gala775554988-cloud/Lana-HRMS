import unittest
import core, grades, personnel_changes as pc, structure
from test_personnel_changes import PersonnelTest
class GradeTest(PersonnelTest):
    def setUp(self):
        super().setUp()
        self.g=grades.create(self.c,self.h,{'code':'G1','name':'Staff','rank':1})
        self.g2=grades.create(self.c,self.h,{'code':'G2','name':'Lead','rank':2})
        grades.assign(self.c,self.h,{'position':self.p2,'grade':self.g})
        grades.assign(self.c,self.h,{'position':self.p,'grade':self.g2})
    def bands(self,**kw):
        return grades.band(self.c,self.f,dict({'grade':self.g,'revision':0,'minimum':400000,'midpoint':500000,'maximum':600000},**kw))
    def test_grade_order(self):
        for rank in (0,1,1001,True):
            with self.assertRaises(core.Error):grades.create(self.c,self.h,{'code':'other','name':'Other','rank':rank})
    def test_salary_band_history(self):
        self.bands();self.bands(revision=1,maximum=700000)
        self.assertEqual(len(grades.snapshot(self.c,self.f)['grade_bands']),2)
        with self.assertRaises(core.Error):self.bands()
        self.assertEqual(grades.assessment(self.c,1,self.e,700001)['status'],'above')
        self.assertEqual(grades.assessment(self.c,1,self.e,399999)['status'],'below')
        self.assertEqual(grades.assessment(self.c,1,self.e,500000)['status'],'within')
        self.assertEqual(self.c.execute('SELECT base FROM employees WHERE id=?',(self.e,)).fetchone()[0],500000)
    def test_band_validation_privacy(self):
        with self.assertRaises(core.Error):self.bands(minimum=800000)
        self.bands();self.assertNotIn('grade_bands',core.snapshot(self.c,self.h));self.assertNotIn('grade_salary_review',core.snapshot(self.c,self.h))
        self.assertEqual(grades.snapshot(self.c,self.other)['job_grades'],[])
        with self.assertRaises(core.Error):grades.band(self.c,self.h,{'grade':self.g,'revision':1,'minimum':1,'midpoint':2,'maximum':3})
        with self.assertRaises(core.Error):grades.assign(self.c,self.other,{'position':self.p,'grade':self.g})
    def test_promotion_order(self):
        data={'kind':'promotion','employee':self.e,'effective':'2026-11-01','reason':'Promotion','position':self.p}
        grades.assign(self.c,self.h,{'position':self.p,'grade':self.g})
        with self.assertRaises(core.Error):pc.submit(self.c,self.a,data)
        grades.assign(self.c,self.h,{'position':self.p,'grade':self.g2});i=pc.submit(self.c,self.a,data);self.decide(self.h,i)
        grades.assign(self.c,self.h,{'position':self.p,'grade':self.g})
        with self.assertRaises(core.Error):pc.apply(self.c,self.h,{'id':i})
        grades.assign(self.c,self.h,{'position':self.p,'grade':self.g2});pc.apply(self.c,self.h,{'id':i})
    def test_pending_salary_advisory(self):
        self.bands();i=self.salary(base=800000)
        self.assertEqual(pc.snapshot(self.c,self.f)['personnel_changes'][0]['salary_band_review']['status'],'above')
        self.assertFalse(pc.snapshot(self.c,self.h)['personnel_changes'])

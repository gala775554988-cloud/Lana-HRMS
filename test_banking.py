import unittest,os
from unittest.mock import patch
from cryptography.fernet import Fernet
import core,banking,payroll_final
from test_personnel_changes import PersonnelTest as Fixture
class BankingTest(unittest.TestCase):
 def setUp(self):
    Fixture.setUp(self);self.key=patch.dict(os.environ,{'MADAR_BANK_KEY':Fernet.generate_key().decode()});self.key.start();self.addCleanup(self.key.stop)
 tearDown=Fixture.tearDown
 def iban(self,n=1):
    b=str(n).zfill(20);return 'SA'+str(98-int(b+'281000')%97).zfill(2)+b
 def submit(self,n=1):return banking.submit(self.c,self.a,{'employee':self.e,'iban':self.iban(n)})
 def approve(self,i):return banking.decide(self.c,self.f,{'id':i,'status':'approved'})
 def final(self,r):
    uid=self.c.execute("INSERT INTO users(org,username,password,role) VALUES (1,?,'unused','finance')",('final'+str(r),)).lastrowid
    payroll_final.approve_final(self.c,self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone(),{'id':r})
 def runpay(self,final=True):
    r=core.draft(self.c,self.f,{'period':'2026-11'});core.review(self.c,self.a,{'id':r})
    if final:self.final(r)
    return r
 def test_validation(self):
    self.assertEqual(banking.normalize(self.iban()),self.iban());self.assertRaises(core.Error,banking.normalize,'SA'+'0'*22)
 def test_encrypted(self):
    i=self.submit();r=self.c.execute('SELECT * FROM bank_accounts WHERE id=?',(i,)).fetchone();self.assertNotIn(self.iban(),r['iban_cipher']);self.assertEqual(banking.cipher().decrypt(r['iban_cipher'].encode()).decode(),self.iban());self.assertNotIn('iban_cipher',banking.snapshot(self.c,self.a)['bank_accounts'][0])
 def test_review(self):
    i=self.submit();self.assertRaises(core.Error,banking.decide,self.c,self.a,{'id':i,'status':'approved'});self.approve(i);j=self.submit(2);self.approve(j);self.assertEqual([r['status'] for r in banking.snapshot(self.c,self.a)['bank_accounts']],['approved','superseded'])
 def test_scope(self):
    i=self.submit();self.assertFalse(banking.snapshot(self.c,self.other)['bank_accounts']);self.assertFalse(banking.snapshot(self.c,self.h)['bank_accounts']);self.assertRaises(core.Error,banking.decide,self.c,self.other,{'id':i,'status':'approved'})
 def test_prepare(self):
    r=self.runpay(final=False);self.assertRaises(core.Error,banking.prepare,self.c,self.a,{'run':r});i=self.submit();self.approve(i);self.assertRaises(core.Error,banking.prepare,self.c,self.a,{'run':r});self.final(r);banking.prepare(self.c,self.a,{'run':r});self.assertEqual(banking.snapshot(self.c,self.a)['payment_preparations'][0]['total'],500000);self.assertRaises(core.Error,banking.prepare,self.c,self.a,{'run':r});j=self.submit(2);self.approve(j);self.assertEqual(self.c.execute('SELECT account FROM payment_preparation_lines').fetchone()[0],i)
 def test_pending(self):
    self.submit();self.assertRaises(core.Error,self.submit,2)

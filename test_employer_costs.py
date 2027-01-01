import hashlib, json, unittest
import core, accounting, costing, employer_costs as ec, social_insurance as si, financial_close as fc, access, reports, payroll_final
import test_personnel_changes as fixture

class EmployerCostTest(unittest.TestCase):
    setUp=fixture.PersonnelTest.setUp
    tearDown=fixture.PersonnelTest.tearDown
    def prepare(self,amount=701,split=True):
        if split:
            centers=[costing.create(self.c,self.a,{'code':k,'name':k,'kind':'project'}) for k in ('A','B')]
            plan=costing.propose(self.c,self.a,{'employee':self.e,'effective':'2026-11','note':'synthetic allocation','parts':[{'center':centers[0],'bps':3333},{'center':centers[1],'bps':6667}]})
            costing.decide(self.c,self.f,{'id':plan,'decision':'approved','note':'independent'})
        record=si.submit(self.c,self.a,{'employee':self.e,'period':'2026-11','employee_amount':50000,'employer_amount':amount,'reference':'synthetic external verified statement'})
        si.decide(self.c,self.f,{'id':record,'status':'approved'})
        run=core.draft(self.c,self.f,{'period':'2026-11'});core.review(self.c,self.a,{'id':run})
        return run
    def mapping(self,suffix=''):
        return {k:accounting.create(self.c,self.a,{'code':k+suffix,'name':k+suffix,'kind':kind}) for k,kind in (('expense','expense'),('payable','liability'))}
    def propose(self,run,**kw):return ec.propose(self.c,self.a,{'run':run,'note':'recognize reviewed employer amount',**self.mapping(),**kw})
    def review(self,i,decision='reviewed'):return ec.decide(self.c,self.f,{'id':i,'decision':decision,'note':'independent review'})
    def base_journal(self,run):
        m=self.mapping('BASE');m['clearing']=accounting.create(self.c,self.a,{'code':'BASECLEAR','name':'Deductions','kind':'clearing'})
        uid=self.c.execute("INSERT INTO users(org,username,password,role) VALUES (1,?,'unused','finance')",('final'+str(run),)).lastrowid
        payroll_final.approve_final(self.c,self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone(),{'id':run})
        j=accounting.propose(self.c,self.a,{'run':run,'note':'payroll only',**m});accounting.decide(self.c,self.f,{'id':j,'decision':'reviewed','note':'ok'});return j
    def test_exact_rounding_and_unchanged_payroll(self):
        run=self.prepare();before=[tuple(x) for x in self.c.execute('SELECT * FROM payroll_lines WHERE run=?',(run,))]
        self.assertEqual([r['amount'] for r in ec._parts(self.c,self.a['org'],run)],[234,467])
        j=self.propose(run);self.review(j)
        lines=ec._lines(self.c,self.a['org'],j)
        self.assertEqual([x['debit'] for x in lines if x['debit']],[234,467]);self.assertEqual(sum(x['credit'] for x in lines),701)
        self.assertEqual(before,[tuple(x) for x in self.c.execute('SELECT * FROM payroll_lines WHERE run=?',(run,))]);self.assertEqual(before[0][-1],450000)
    def test_zero_amount_requires_no_extra_journal(self):
        run=self.prepare(amount=0);self.base_journal(run)
        with self.assertRaises(core.Error):self.propose(run)
        self.assertEqual(fc.reconcile(self.c,self.a,'2026-11')['issues'],[])
        self.assertEqual(self.c.execute('SELECT count(*) FROM employer_cost_journals').fetchone()[0],0)
    def test_unallocated_fallback(self):
        run=self.prepare(split=False);parts=ec._parts(self.c,self.a['org'],run)
        self.assertEqual([(x['code'],x['amount']) for x in parts],[('UNALLOCATED',701)])
    def test_duplicate_rejection_and_retry(self):
        run=self.prepare();m=self.mapping();d={'run':run,'note':'proposal',**m};j=ec.propose(self.c,self.a,d)
        with self.assertRaises(core.Error):ec.propose(self.c,self.a,d)
        self.review(j,'rejected');self.assertNotEqual(ec.propose(self.c,self.a,d),j)
    def test_independent_review_and_same_employee_alias(self):
        run=self.prepare();self.c.execute('UPDATE users SET employee=? WHERE id=?',(self.e,self.a['id']));a=self.c.execute('SELECT * FROM users WHERE id=?',(self.a['id'],)).fetchone()
        uid=core.add_user(self.c,a,{'username':'alias','password':'synthetic-password','role':'finance','employee':self.e});alias=self.c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
        j=ec.propose(self.c,a,{'run':run,'note':'test',**self.mapping()})
        for actor in (a,alias):
            with self.assertRaises(core.Error):ec.decide(self.c,actor,{'id':j,'decision':'reviewed','note':'self'})
        self.review(j)
    def test_tenant_roles_and_restricted_profile(self):
        run=self.prepare();m=self.mapping();d={'run':run,'note':'test',**m};j=ec.propose(self.c,self.a,d)
        for actor in (self.h,self.other):
            with self.assertRaises(core.Error):ec.propose(self.c,actor,d)
            with self.assertRaises(core.Error):ec.allocate(self.c,actor,{'run':run})
        self.assertEqual(ec.snapshot(self.c,self.h),{});self.assertEqual(ec.snapshot(self.c,self.other)['employer_cost_journals'],[])
        foreign=accounting.create(self.c,self.other,{'code':'OTHER','name':'Other','kind':'expense'})
        with self.assertRaises(core.Error):ec.correct(self.c,self.other,{'source':j,'period':'2026-11','note':'test',**m})
        self.review(j)
        with self.assertRaises(core.Error):ec.correct(self.c,self.a,{'source':j,'period':'2026-11','note':'test',**m,'expense':foreign})
        p=access.save(self.c,self.a,{'name':'Directory','base_role':'finance','permissions':['directory.read']});access.assign(self.c,self.a,{'user':self.f['id'],'profile':p})
        self.assertEqual(ec.snapshot(self.c,self.f),{})
        with self.assertRaises(core.Error):ec.allocate(self.c,self.f,{'run':run})
    def test_close_requires_employer_review_and_includes_it(self):
        run=self.prepare();self.base_journal(run)
        with self.assertRaises(core.Error):fc.propose(self.c,self.a,{'period':'2026-11','note':'not complete'})
        j=self.propose(run)
        with self.assertRaises(core.Error):fc.propose(self.c,self.a,{'period':'2026-11','note':'pending'})
        self.review(j);m=fc.reconcile(self.c,self.a,'2026-11');self.assertEqual(m['issues'],[]);self.assertEqual(m['debit'],500701);self.assertEqual(m['debit'],m['credit'])
        close=fc.propose(self.c,self.a,{'period':'2026-11','note':'complete'});fc.decide(self.c,self.f,{'id':close,'decision':'closed','note':'independent'})
    def test_balanced_line_tampering_and_parts_tampering_block_review(self):
        run=self.prepare();j=self.propose(run)
        cases=[['UPDATE employer_cost_lines SET debit=debit+1 WHERE debit>0 AND journal='+str(j),'UPDATE employer_cost_lines SET credit=credit+2 WHERE credit>0 AND journal='+str(j)],['UPDATE employer_cost_parts SET amount=amount+1 WHERE center=(SELECT min(center) FROM employer_cost_parts)'],["UPDATE employer_cost_lines SET description='changed' WHERE journal="+str(j)]]
        for statements in cases:
            self.c.execute('SAVEPOINT corrupt')
            for sql in statements:self.c.execute(sql)
            with self.assertRaises(core.Error):self.review(j)
            self.c.execute('ROLLBACK TO corrupt');self.c.execute('RELEASE corrupt')
        self.review(j)
    def test_tampered_reviewed_journal_blocks_close(self):
        run=self.prepare();self.base_journal(run);j=self.propose(run);self.review(j)
        self.c.execute('UPDATE employer_cost_journals SET note=? WHERE id=?',('changed',j))
        with self.assertRaises(core.Error):fc.propose(self.c,self.a,{'period':'2026-11','note':'close'})
    def test_chained_corrections_reverse_only_effective_recognition(self):
        run=self.prepare();j=self.propose(run);self.review(j);before=ec._lines(self.c,self.a['org'],j)
        for suffix in ('SECOND','THIRD'):
            j=ec.correct(self.c,self.a,{'source':j,'period':'2026-11','note':'correct account mapping',**self.mapping(suffix)});self.review(j)
        result={r['code']:r['net'] for r in self.c.execute('SELECT code,SUM(debit-credit) net FROM employer_cost_lines GROUP BY code')}
        self.assertEqual(result['EXPENSE'],0);self.assertEqual(result['EXPENSESECOND'],0);self.assertEqual(result['EXPENSETHIRD'],701)
        self.assertEqual(result['PAYABLE'],0);self.assertEqual(result['PAYABLESECOND'],0);self.assertEqual(result['PAYABLETHIRD'],-701)
        self.assertEqual(ec._lines(self.c,self.a['org'],1),before)
        self.assertEqual([x['id'] for x in ec.snapshot(self.c,self.a)['employer_cost_journals'] if x['can_correct']],[j])
    def test_correction_duplicate_rejected_and_retry(self):
        run=self.prepare();j=self.propose(run);self.review(j);m=self.mapping('NEW');d={'source':j,'period':'2026-11','note':'correct',**m};c=ec.correct(self.c,self.a,d)
        with self.assertRaises(core.Error):ec.correct(self.c,self.a,d)
        self.review(c,'rejected');self.assertNotEqual(ec.correct(self.c,self.a,d),c)
    def test_closed_period_correction_uses_next_period_and_preserves_close(self):
        run=self.prepare();self.base_journal(run);j=self.propose(run);self.review(j)
        close=fc.propose(self.c,self.a,{'period':'2026-11','note':'close'});fc.decide(self.c,self.f,{'id':close,'decision':'closed','note':'review'})
        before=tuple(self.c.execute('SELECT manifest,digest FROM financial_closes WHERE id=?',(close,)).fetchone());m=self.mapping('NEW')
        with self.assertRaises(core.Error):ec.correct(self.c,self.a,{'source':j,'period':'2026-11','note':'closed',**m})
        k=ec.correct(self.c,self.a,{'source':j,'period':'2026-12','note':'next period',**m});self.review(k)
        self.assertEqual(tuple(self.c.execute('SELECT manifest,digest FROM financial_closes WHERE id=?',(close,)).fetchone()),before)
    def test_historical_allocation_uses_frozen_ratios(self):
        run=self.prepare();self.c.execute('DELETE FROM employer_cost_parts WHERE run=?',(run,));self.c.execute("UPDATE cost_centers SET name='Changed current name'")
        ec.allocate(self.c,self.a,{'run':run});parts=ec._parts(self.c,self.a['org'],run)
        self.assertEqual([(x['name'],x['amount']) for x in parts],[('A',234),('B',467)])
        self.assertEqual(self.c.execute("SELECT count(*) FROM audit WHERE event='employer.cost.allocated'").fetchone()[0],1)
    def test_report_no_silent_missing_allocation_and_privacy(self):
        run=self.prepare();d={'kind':'employer_costing','start':'2026-11-01','end':'2026-11-30'}
        r=reports.build(self.c,self.f,d);self.assertAlmostEqual(sum(x[-1] for x in r['rows']),7.01)
        for actor in (self.h,):
            with self.assertRaises(core.Error):reports.build(self.c,actor,d)
        self.assertEqual(reports.build(self.c,self.other,d)['rows'],[])
        self.c.execute('DELETE FROM employer_cost_parts WHERE run=?',(run,))
        with self.assertRaises(core.Error):reports.build(self.c,self.f,d)
    def test_new_journal_cannot_defer_an_open_period(self):
        run=self.prepare()
        with self.assertRaises(core.Error):self.propose(run,period='2026-12')
        self.assertEqual(self.c.execute('SELECT count(*) FROM employer_cost_journals').fetchone()[0],0)
    def test_legacy_closed_run_can_be_recognized_later_without_rewriting_history(self):
        run=self.prepare();self.base_journal(run);self.c.execute('DELETE FROM employer_cost_parts WHERE run=?',(run,))
        manifest=fc.reconcile(self.c,self.a,'2026-11');manifest['issues']=[];encoded=fc.encoded(manifest)
        close=self.c.execute("INSERT INTO financial_closes(org,period,status,creator,reviewer,note,manifest,digest) VALUES (?,'2026-11','closed',?,?,'legacy close',?,?)",(self.a['org'],self.a['id'],self.f['id'],encoded,hashlib.sha256(encoded.encode()).hexdigest())).lastrowid
        before=tuple(self.c.execute('SELECT * FROM financial_closes WHERE id=?',(close,)).fetchone());m=self.mapping()
        with self.assertRaises(core.Error):ec.propose(self.c,self.a,{'run':run,'note':'closed',**m})
        j=ec.propose(self.c,self.a,{'run':run,'period':'2026-12','note':'legacy omission corrected in open period',**m});self.review(j)
        self.assertEqual(tuple(self.c.execute('SELECT * FROM financial_closes WHERE id=?',(close,)).fetchone()),before)
    def test_shift_between_centers_is_detected_even_when_total_matches(self):
        run=self.prepare();self.c.execute("UPDATE employer_cost_parts SET amount=amount+CASE code WHEN 'A' THEN 1 ELSE -1 END WHERE run=?",(run,))
        with self.assertRaises(core.Error):self.propose(run)
        self.assertEqual(self.c.execute('SELECT count(*) FROM employer_cost_journals').fetchone()[0],0)
    def test_migration_from_50_preserves_financial_history(self):
        run=self.prepare();base=self.base_journal(run)
        before=[tuple(x) for x in self.c.execute('SELECT * FROM ledger_lines WHERE journal=?',(base,))]
        payroll=[tuple(x) for x in self.c.execute('SELECT * FROM payroll_lines WHERE run=?',(run,))]
        for table in ('employer_cost_lines','employer_cost_journals','employer_cost_parts'):self.c.execute('DROP TABLE '+table)
        self.c.execute('DELETE FROM schema_migrations WHERE version=51');self.c.commit()
        path=self.c.execute('PRAGMA database_list').fetchone()[2];core.initialize(path)
        self.assertEqual(self.c.execute('SELECT max(version) FROM schema_migrations').fetchone()[0],60)
        self.assertEqual([tuple(x) for x in self.c.execute('SELECT * FROM ledger_lines WHERE journal=?',(base,))],before)
        self.assertEqual([tuple(x) for x in self.c.execute('SELECT * FROM payroll_lines WHERE run=?',(run,))],payroll)
        self.assertEqual(self.c.execute('SELECT count(*) FROM employer_cost_parts').fetchone()[0],0)
        ec.allocate(self.c,self.a,{'run':run});self.assertEqual(ec.validate_parts(self.c,self.a,run),701)
    def test_encrypted_restore_preserves_costs_and_seals(self):
        import os, backup
        from pathlib import Path
        from unittest.mock import patch
        from cryptography.fernet import Fernet
        run=self.prepare();j=self.propose(run);self.review(j);self.c.commit()
        original=ec.snapshot(self.c,self.a)['employer_cost_journals'];root=Path(self.tmp.name)
        path=self.c.execute('PRAGMA database_list').fetchone()[2]
        with patch.dict(os.environ,{'MADAR_BACKUP_KEY':Fernet.generate_key().decode()}):
            backup.encrypted_backup(path,root/'employer.enc');backup.encrypted_restore(root/'employer.enc',root/'restored.db')
        core.initialize(root/'restored.db')
        with core.connect(root/'restored.db') as restored:
            self.assertEqual(ec.snapshot(restored,self.a)['employer_cost_journals'],original)
            ec.validate_journal(restored,self.a,restored.execute('SELECT * FROM employer_cost_journals WHERE id=?',(j,)).fetchone())
            self.assertEqual(restored.execute('PRAGMA foreign_key_check').fetchall(),[])
    def test_source_change_blocks_correction_review(self):
        run=self.prepare();j=self.propose(run);self.review(j)
        k=ec.correct(self.c,self.a,{'source':j,'period':'2026-11','note':'correct',**self.mapping('NEW')})
        self.c.execute('UPDATE employer_cost_journals SET note=? WHERE id=?',('tampered source',j))
        with self.assertRaises(core.Error):self.review(k)
        self.assertEqual(self.c.execute('SELECT status FROM employer_cost_journals WHERE id=?',(k,)).fetchone()[0],'draft')
    def test_account_types_and_invalid_periods(self):
        run=self.prepare();m=self.mapping();d={'run':run,'note':'invalid test',**m}
        for invalid in ({**d,'expense':m['payable']},{**d,'payable':m['expense']},{**d,'expense':True}):
            with self.assertRaises(core.Error):ec.propose(self.c,self.a,invalid)
        for period in ('2026-00','2026-13','2026-10','invalid'):
            with self.assertRaises(core.Error):ec.propose(self.c,self.a,{**d,'period':period})
        self.assertEqual(self.c.execute('SELECT count(*) FROM employer_cost_journals').fetchone()[0],0)
    def test_unified_queue_tracks_independent_reviewers(self):
        import inbox
        run=self.prepare();j=self.propose(run)
        self.assertEqual([r['id'] for r in inbox.snapshot(self.c,self.f)['review_inbox'] if r['kind']=='employer_cost'],[j])
        for actor in (self.a,self.h,self.other):self.assertFalse([r for r in inbox.snapshot(self.c,actor)['review_inbox'] if r['kind']=='employer_cost'])
        self.review(j);self.assertFalse([r for r in inbox.snapshot(self.c,self.f)['review_inbox'] if r['kind']=='employer_cost'])
        k=ec.correct(self.c,self.f,{'source':j,'period':'2026-11','note':'correct mapping',**self.mapping('NEXT')})
        self.assertEqual([r['id'] for r in inbox.snapshot(self.c,self.a)['review_inbox'] if r['kind']=='employer_cost'],[k])
    def test_unified_queue_reminders_are_deduplicated_and_stop_after_review(self):
        import automation, datetime as dt
        from zoneinfo import ZoneInfo
        run=self.prepare();j=self.propose(run)
        automation.configure(self.c,self.a,{'kind':'inbox_pending','days':0,'hour':9,'enabled':True,'repeat':'once'})
        now=dt.datetime(2026,11,26,10,tzinfo=ZoneInfo('Asia/Riyadh'))
        self.assertEqual(automation.run_org(self.c,self.a['org'],now),1)
        self.assertEqual(automation.run_org(self.c,self.a['org'],now),0)
        notices=automation.snapshot(self.c,self.f)['automation_notices'];self.assertEqual(len(notices),1)
        self.assertIn('تكلفة صاحب العمل',notices[0]['message'])
        self.assertEqual(automation.snapshot(self.c,self.h)['automation_notices'],[])
        self.review(j);self.assertEqual(automation.run_org(self.c,self.a['org'],now+dt.timedelta(days=1)),0)

"""Synthetic evidence fixtures test boundaries only; never publish them as test proof."""
import datetime as dt,hashlib,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import release_evidence as evidence
from scripts.import_release_evidence import import_record

class EvidenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);(self.root/'evidence').mkdir();(self.root/'static').mkdir();files={name:b'synthetic test fixture only' for name in ('server.py','core.py','release_evidence.py','static/ui.js')}
        for name,body in files.items():(self.root/name).write_bytes(body)
        (self.root/'evidence/source-manifest.json').write_text(json.dumps({name:hashlib.sha256(body).hexdigest() for name,body in files.items()}))
        p=patch.object(evidence,'ROOT',self.root);p.start();self.addCleanup(p.stop);self.file=self.root/'record.json';env=patch.dict(os.environ,{'MADAR_RELEASE_EVIDENCE_FILE':str(self.file)});env.start();self.addCleanup(env.stop)
        self.record={'schema_version':1,'repository':evidence.REPOSITORY,'source_commit':'a'*40,'manifest_sha256':hashlib.sha256((self.root/'evidence/source-manifest.json').read_bytes()).hexdigest(),'recorded_at':dt.datetime.now(dt.timezone.utc).isoformat(),'workflow_run_id':1,'reference':f'https://github.com/{evidence.REPOSITORY}/actions/runs/1','checks':[{'name':k,'outcome':'success'} for k in evidence.JOBS]}
    def write(self,value=None):self.file.write_text(json.dumps(self.record if value is None else value))
    def test_absent_configuration_is_not_a_pass(self):
        with patch.dict(os.environ,{'MADAR_RELEASE_EVIDENCE_FILE':''}):self.assertEqual(evidence.status(),{'state':'unconfigured','live_check':False})
    def test_source_bound_record_is_explicitly_historical_and_whitelisted(self):
        self.write({**self.record,'private_extra':'must not be returned'});result=evidence.status();self.assertEqual(result['state'],'recorded');self.assertFalse(result['live_check']);self.assertTrue(result['all_succeeded']);self.assertNotIn('private_extra',result)
    def test_previous_source_results_cannot_appear_current(self):
        self.write();(self.root/'evidence/source-manifest.json').write_text('{"changed":true}');self.assertEqual(evidence.status()['state'],'stale');self.assertNotIn('checks',evidence.status())
    def test_modified_runtime_cannot_reuse_green_source_record(self):
        self.write();(self.root/'server.py').write_text('modified fixture')
        self.assertEqual(evidence.status()['state'],'modified');self.assertNotIn('checks',evidence.status())

    def test_failed_and_skipped_jobs_are_never_success(self):
        for outcome in ('failure','skipped','cancelled'):
            self.record['checks'][1]['outcome']=outcome;self.write();self.assertFalse(evidence.status()['all_succeeded'])
    def test_malformed_or_foreign_evidence_is_not_exposed(self):
        for changes in ({'reference':'javascript:alert(1)'},{'source_commit':'not-a-commit'},{'repository':'foreign/repository'},{'checks':[]},{'schema_version':True},{'recorded_at':'invalid'}):
            self.write({**self.record,**changes});self.assertEqual(evidence.status(),{'state':'invalid','live_check':False})
        self.file.write_bytes(b'x'*(evidence.LIMIT+1));self.assertEqual(evidence.status()['state'],'invalid')
    def test_import_matches_commit_and_never_overwrites(self):
        receipt=self.root/'receipt.json';receipt.write_text(json.dumps({'repository':evidence.REPOSITORY,'source_sha':'a'*40,'source_manifest_sha256':self.record['manifest_sha256'],'workflow_run_id':1,'workflow_run_url':self.record['reference'],'required_jobs':{k:{'result':'success'} for k in evidence.JOBS}}))
        with self.assertRaises(ValueError):import_record(receipt,'b'*40,self.file)
        valid=receipt.read_text();wrong=json.loads(valid);wrong['source_manifest_sha256']='0'*64;receipt.write_text(json.dumps(wrong))
        with self.assertRaises(ValueError):import_record(receipt,'a'*40,self.file)
        receipt.write_text(valid)
        imported=import_record(receipt,'a'*40,self.file);self.assertEqual(imported['source_commit'],'a'*40);self.assertEqual(self.file.stat().st_mode&0o777,0o600)
        with self.assertRaises(FileExistsError):import_record(receipt,'a'*40,self.file)

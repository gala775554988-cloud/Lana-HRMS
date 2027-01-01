"""Import an actual github-verification.json artifact into a NEW private file.
Obtain/verify the artifact from the exact source commit first. This import does
not contact GitHub or independently authenticate an operator-supplied artifact.
"""
import argparse,datetime as dt,hashlib,json,os,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import release_evidence

def import_record(receipt,source_commit,destination):
    if not release_evidence.runtime_matches():raise ValueError('Runtime source does not match the shipped manifest')
    raw=release_evidence.read_json(receipt)
    if raw.get('source_sha')!=source_commit or raw.get('repository')!=release_evidence.REPOSITORY:raise ValueError('Artifact does not match expected source/repository')
    current=hashlib.sha256((release_evidence.ROOT/'evidence/source-manifest.json').read_bytes()).hexdigest()
    if raw.get('source_manifest_sha256')!=current:raise ValueError('Artifact manifest does not match this source build')
    jobs=raw.get('required_jobs',{})
    if not isinstance(jobs,dict) or set(jobs)!=set(release_evidence.JOBS):raise ValueError('Required verification jobs are missing')
    record={'schema_version':1,'repository':raw['repository'],'source_commit':source_commit,'manifest_sha256':raw['source_manifest_sha256'],'recorded_at':dt.datetime.now(dt.timezone.utc).isoformat(),'workflow_run_id':raw['workflow_run_id'],'reference':raw['workflow_run_url'],'checks':[{'name':name,'outcome':jobs[name]['result']} for name in release_evidence.JOBS]}
    record=release_evidence.validate(record);encoded=(json.dumps(record,indent=2)+'\n').encode()
    fd=os.open(destination,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'wb') as output:output.write(encoded)
    return record

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('artifact');p.add_argument('destination');p.add_argument('--source-commit',required=True);a=p.parse_args();result=import_record(a.artifact,a.source_commit,a.destination);print(json.dumps({'source_commit':result['source_commit'],'recorded':True,'live_check':False}))

if __name__=='__main__':main()

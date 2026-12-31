"""Read recorded CI evidence for IT admins. Never executes tests or certifies production.
The operator imports an actual GitHub verification artifact; source digest binding
prevents a previous build's result from appearing current after a source change.
"""
import datetime as dt
import hashlib,json,os,re,stat
from pathlib import Path
ROOT=Path(__file__).resolve().parent
JOBS=('announce','unit','postgres','security','browser','container','infrastructure')
REPOSITORY='abduairhmn147-web/Madar-hr'
LIMIT=131072

def read_json(path):
    if not stat.S_ISREG(Path(path).stat().st_mode):raise ValueError('Evidence must be a regular file')
    with Path(path).open('rb') as source:raw=source.read(LIMIT+1)
    if len(raw)>LIMIT:raise ValueError('Evidence file exceeds limit')
    value=json.loads(raw)
    if not isinstance(value,dict):raise ValueError('Evidence must be an object')
    return value

def validate(value):
    if type(value.get('schema_version')) is not int or value.get('schema_version')!=1 or value.get('repository')!=REPOSITORY:raise ValueError('Unknown evidence schema/source')
    for key,length in (('source_commit',40),('manifest_sha256',64)):
        if not isinstance(value.get(key),str) or not re.fullmatch('[0-9a-f]{'+str(length)+'}',value[key]):raise ValueError('Invalid source identity')
    stamp=dt.datetime.fromisoformat(value.get('recorded_at',''))
    if stamp.tzinfo is None or stamp>dt.datetime.now(dt.timezone.utc)+dt.timedelta(minutes=5):raise ValueError('Invalid evidence timestamp')
    run=value.get('workflow_run_id')
    if type(run) is not int or run<=0:raise ValueError('Invalid workflow run')
    reference=f'https://github.com/{REPOSITORY}/actions/runs/{run}'
    if value.get('reference')!=reference:raise ValueError('Unexpected workflow URL')
    checks=value.get('checks')
    if not isinstance(checks,list) or len(checks)!=len(JOBS):raise ValueError('Missing required job results')
    if any(not isinstance(c,dict) for c in checks) or {c.get('name') for c in checks}!=set(JOBS):raise ValueError('Unexpected job names')
    clean=[]
    for check in checks:
        if check.get('outcome') not in ('success','failure','skipped','cancelled'):raise ValueError('Invalid job result')
        clean.append({'name':check['name'],'outcome':check['outcome']})
    return {**{k:value[k] for k in ('schema_version','repository','source_commit','manifest_sha256','recorded_at','workflow_run_id','reference')},'checks':clean}

def runtime_matches():
    """Verify shipped application/public assets, not private data or test fixtures."""
    manifest=json.loads((ROOT/'evidence/source-manifest.json').read_bytes())
    required={'server.py','core.py','release_evidence.py','static/ui.js'}
    if not isinstance(manifest,dict) or not required.issubset(manifest):return False
    for name,digest in manifest.items():
        if not isinstance(name,str):return False
        runtime=bool(re.fullmatch(r'[a-z][a-z0-9_]*\.py',name) and not name.startswith('test_')) or name=='index.html' or name.startswith('static/')
        if not runtime:continue
        path=(ROOT/name).resolve()
        if not path.is_relative_to(ROOT.resolve()) or not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest):return False
        if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:return False
    return True


def status():
    configured=os.environ.get('MADAR_RELEASE_EVIDENCE_FILE')
    if not configured:return {'state':'unconfigured','live_check':False}
    try:
        value=validate(read_json(configured))
        current=hashlib.sha256((ROOT/'evidence/source-manifest.json').read_bytes()).hexdigest()
        if current!=value['manifest_sha256']:return {'state':'stale','live_check':False}
        if not runtime_matches():return {'state':'modified','live_check':False}
        return {'state':'recorded','live_check':False,**value,'all_succeeded':all(c['outcome']=='success' for c in value['checks'])}
    except (OSError,ValueError,TypeError,KeyError):return {'state':'invalid','live_check':False}

"""Operator-approved retention; prints a plan before deleting any encrypted copy.
Retains at least 35 daily, 12 weekly and 24 monthly copies per tenant. No automatic
pruning is wired into the application or scheduled backup job.
"""
import argparse,hashlib,json,re
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('directory');p.add_argument('--approve-plan-sha256');a=p.parse_args();root=Path(a.directory).resolve();groups={}
for path in root.iterdir():
 m=re.fullmatch(r'madar-(\d+)-(daily|weekly|monthly)-(.+)-(\d+)\.enc',path.name)
 if not m or path.is_symlink() or not path.is_file():continue
 groups.setdefault((m[1],m[2]),[]).append(path)
remove=[]
for (_,tier),files in groups.items():
 for path in sorted(files,key=lambda x:x.name,reverse=True)[{'daily':35,'weekly':12,'monthly':24}[tier]:]:remove.append({'name':path.name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
plan=json.dumps(sorted(remove,key=lambda x:x['name']),sort_keys=True,separators=(',',':'));digest=hashlib.sha256(plan.encode()).hexdigest();print(json.dumps({'plan':json.loads(plan),'approval_sha256':digest},indent=2))
if a.approve_plan_sha256:
 if a.approve_plan_sha256!=digest:raise SystemExit('Approval does not match this exact retention plan')
 for item in remove:
  path=root/item['name']
  if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest()!=item['sha256']:raise SystemExit('File changed after planning; no further removals')
  path.unlink()
 print('Approved encrypted copies removed:',len(remove))

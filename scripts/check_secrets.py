"""Credential heuristic on source only; not a substitute for hosted secret scanning."""
import json,re,subprocess
from pathlib import Path
patterns=[r'gh[pousr]_[A-Za-z0-9]{30,}',r'sk-(?:proj-)?[A-Za-z0-9_-]{30,}',r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----']
files=subprocess.check_output(['git','ls-files','-co','--exclude-standard'],text=True).splitlines();hits=[]
for name in set(files):
 path=Path(name)
 if path.is_file() and path.suffix not in ('.png','.zip','.bundle'):
  if any(re.search(p,path.read_text(errors='replace')) for p in patterns):hits.append(name)
print(json.dumps({'suspected_files':hits,'heuristic_only':True}));raise SystemExit(bool(hits))

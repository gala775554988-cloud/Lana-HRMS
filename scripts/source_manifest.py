"""Reproducible hashes of tracked source (excluding generated evidence).
Run after staging integrated changes; --check verifies the current source tree.
"""
import argparse,hashlib,json,subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
TARGET=ROOT/'evidence/source-manifest.json'

def current():
    paths=subprocess.check_output(['git','ls-files','-z'],cwd=ROOT).decode().split('\0')
    return {name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in sorted(paths) if name and not name.startswith('evidence/') and (ROOT/name).is_file()}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--check',action='store_true');args=p.parse_args();value=current()
    if args.check:
        if json.loads(TARGET.read_text())!=value:raise SystemExit('Source manifest does not match the current tracked files')
        print(f'Verified {len(value)} source hashes');return
    TARGET.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n');print(f'Wrote {len(value)} source hashes')

if __name__=='__main__':main()

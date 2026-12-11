"""Make a local, portable archive of a validated portfolio and its raw-data replay chain."""
import argparse
import csv
import hashlib
import io
import json
import os
import tarfile
import tempfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('portfolio',type=Path);ap.add_argument('output',type=Path);a=ap.parse_args()
    bundle=a.portfolio.resolve();out=a.output.resolve();out.parent.mkdir(parents=True,exist_ok=True)
    if out.exists():ap.error('Do not overwrite an existing archive')
    recipes=json.loads((bundle/'recipes.json').read_text()); files=set()
    def add(p):
        p=p.resolve();p.relative_to(ROOT)
        if p.is_file():files.add(p)
        elif p.is_dir():files.update(f for f in p.rglob('*') if f.is_file() and '__pycache__' not in f.parts)
        else: raise FileNotFoundError(p)
    for fname in ['README.md','EXPERIMENTS.md','requirements.txt','setup.sh','lab','plans','research','contest','experiments/round10/machine.txt']:
        add(ROOT/fname)
    for note in (ROOT/'methods').glob('*/README.md'):add(note)
    add(ROOT/'pilot/README.md');add(bundle)
    seen=set()
    for name,row in recipes.items():
        p=bundle/'solutions'/f'{name}.csv'
        if sha(p)!=row['sha256']:raise ValueError(f'Solution changed: {name}')
        for stage in row['stages']:
            # Receipts and frozen modules (not old winner CSVs) describe regeneration.
            add(ROOT/stage['receipt']); src=ROOT/stage['sources']
            if src in seen:continue
            seen.add(src)
            if stage['method']=='legacy':
                add(src);add(ROOT/'experiments/round10/final/report.json');continue
            config=ROOT/stage['config'];add(config)
            for f,sig in json.loads(config.read_text())['sources'].items():
                if sha(src/f)!=sig:raise ValueError(src/f)
                add(src/f)
    rel=bundle.relative_to(ROOT);instructions=f"""From this extracted directory, run bash setup.sh with Python 3.12 and g++ installed.
Best solutions and report table: {rel}/.
Rescore: python3 contest/score.py -s {rel}/solutions
Replay from raw data into a NEW directory: .venv/bin/python -B lab/replay.py {rel} replays/full --workers 2
Replay uses frozen source code, not archived route CSVs as seeds. See EXPERIMENTS.md for attribution, measured vs estimated times, and reproduction caveats.
This archive was created locally. Nothing was submitted to the course.
"""
    with tempfile.NamedTemporaryFile(dir=out.parent,delete=False) as f:tmp=Path(f.name)
    try:
        with tarfile.open(tmp,'w:gz',compresslevel=2) as ar:
            checks=[]
            for p in sorted(files):
                rp=p.relative_to(ROOT).as_posix();ar.add(p,arcname=rp,recursive=False);checks.append(f'{sha(p)}  {rp}')
            for fn,data in [('BUNDLE-README.txt',instructions),('SHA256SUMS',"\n".join(checks)+"\n")]:
                data=data.encode();item=tarfile.TarInfo(fn);item.size=len(data);ar.addfile(item,io.BytesIO(data))
        os.link(tmp,out)
    finally:tmp.unlink(missing_ok=True)
    print(len(recipes),'networks;',len(files),'source, data and result files;',out.stat().st_size,'bytes;',sha(out))
if __name__=='__main__':main()

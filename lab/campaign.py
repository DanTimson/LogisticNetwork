"""Run a finite sequence of two-worker experiments and merge validated gains after each."""
import argparse
import fcntl
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from run import ROOT, digest, expand, now


def run(cmd, log):
    with log.open('ab') as f:
        f.write((now()+' '+repr(list(map(str,cmd)))+'\n').encode());f.flush()
        subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,cwd=ROOT,check=True)


def stage(plan, previous, workers):
    out=ROOT/'experiments'/plan.stem; dest=ROOT/'portfolios'/plan.stem
    out.mkdir(parents=True,exist_ok=True); arms=json.loads(plan.read_text()); log=out/'campaign.log'
    expected=[str(previous.relative_to(ROOT))]+[str((out/a['label']).relative_to(ROOT)) for a in arms]
    if not dest.exists():
        run(['/usr/bin/time','-v','-a','-o',out/'time.txt',sys.executable,'-B',ROOT/'lab/run.py',plan,out,'--workers',str(workers)],log)
        run([sys.executable,'-B',ROOT/'lab/portfolio.py',dest,*expected],log)
    meta=json.loads((dest/'summary.json').read_text());old=json.loads((previous/'summary.json').read_text())
    if meta['inputs']!=expected or meta['points']<old['points']-1e-8:
        raise ValueError(f'Unexpected/decreasing portfolio {dest}')
    info=dict(stage=plan.stem,plan_sha256=digest(plan),finished=now(),points=meta['points'],gain=meta['points']-old['points'],trials=len(expand(arms)))
    print(json.dumps(info),flush=True);return dest


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('initial',type=Path);p.add_argument('plans',nargs='+',type=Path);p.add_argument('--workers',type=int,default=2);a=p.parse_args()
    runroot=ROOT/'experiments';runroot.mkdir(exist_ok=True)
    previous=a.initial.resolve();lock=(runroot/'campaign.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    if not (previous/'recipes.json').is_file():raise ValueError('Missing initial verified portfolio')
    for plan in a.plans:previous=stage(plan.resolve(),previous,a.workers)

if __name__=='__main__':main()

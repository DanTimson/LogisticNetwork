"""Regenerate a portfolio (or a sample) from raw contest data; never use winner CSVs as seeds."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import json
import os
import shlex
import shutil
import statistics
import subprocess
import sys
from pathlib import Path
from run import ROOT, CONTEST, ENV, REFS, SRC, digest, method_cmd, verified


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('portfolio',type=Path);ap.add_argument('out',type=Path)
    ap.add_argument('--names',nargs='+',help='sample replay, not an official full score')
    ap.add_argument('--workers',type=int,default=2);a=ap.parse_args()
    if a.out.exists(): ap.error('Use a new empty run directory')
    out=a.out.resolve();out.mkdir(parents=True)
    recipes=json.loads((a.portfolio/'recipes.json').read_text()); names=a.names or list(REFS)
    expected_cost={r['name']:float(r['cost']) for r in csv.DictReader(open(a.portfolio/'winners.csv'))}
    if not set(names)<=set(REFS) or len(set(names))!=len(names) or a.workers<1: ap.error('Invalid names/workers')
    env={**os.environ,**ENV,'PATH':str(Path(sys.executable).parent)+os.pathsep+os.environ['PATH']}
    def run(cmd,log,cwd=None):
        with log.open('wb') as f:
            subprocess.run([str(x) for x in cmd],cwd=cwd or ROOT,env=env,stdout=f,stderr=subprocess.STDOUT,check=True)
    targets={n:st[0]['steps'] for n in names if (st:=recipes[n]['stages']) and st[0]['method']=='legacy'}
    if targets:
        base=out/'legacy-src';base.mkdir()
        # Take code only: no archived routes, checkpoints or result CSVs enter replay.
        arc=ROOT/'experiments/round10/initial-tree.tar.gz'
        rels=['pilot/run.py','pilot/polish.py','pilot/reproduce.sh','pilot/search.cpp','run.sh','solve.py','improve.py']
        run(['tar','-xzf',arc,'-C',base,*rels],out/'extract.log')
        (base/'contest').symlink_to(CONTEST,target_is_directory=True)
        (base/'.venv').symlink_to(Path(sys.executable).parent.parent,target_is_directory=True)
        run(['bash','pilot/reproduce.sh',str(CONTEST)],out/'pilot.log',base)
        with (out/'targets.csv').open('w',newline='') as f:
            w=csv.writer(f);w.writerow(['name','steps']);w.writerows((n,targets.get(n,0)) for n in REFS)
        run(['bash','run.sh','--out',out/'legacy','--initial',base/'pilot/solutions','--targets',out/'targets.csv','--workers',a.workers],out/'legacy.log',base)
    # Build from the frozen source version of each algorithm, not whatever is now in methods/.
    dirs={st['sources']:st['config'] for n in names for st in recipes[n]['stages'] if st['method']!='legacy'}
    copies={}
    for i,(folder,manifest) in enumerate(dirs.items()):
        files=json.loads((ROOT/manifest).read_text())['sources']; dest=out/f'src-{i}';copies[folder]=dest
        for f,sha in files.items():
            orig=ROOT/folder/f
            if digest(orig)!=sha: raise ValueError(f'Frozen source hash differs: {orig}')
            (dest/f).parent.mkdir(exist_ok=True,parents=True);shutil.copyfile(orig,dest/f)
        for method in ('reroute','shake'):
            if (dest/SRC[method]).exists():
                run(['g++','-std=c++17','-O3',dest/SRC[method],'-o',dest/method],dest/f'build-{method}.log')
    (out/'solutions').mkdir()
    def one(name):
        folder=out/'cases'/name;folder.mkdir(parents=True);curr=None
        for i,st in enumerate(recipes[name]['stages']):
            if st['method']=='legacy':
                curr=out/'legacy/solutions'/f'{name}.csv';continue
            target=folder/f'{i}.csv'
            cmd=method_cmd(copies[st['sources']],st['method'],name,st['args'],target,curr)
            run(cmd,folder/f'{i}.log');curr=target
        dst=out/'solutions'/f'{name}.csv';shutil.copyfile(curr,dst);res=verified(name,dst)
        return dict(name=name,cost=res['cost'],expected_cost=expected_cost[name],cost_difference_pct=100*(res['cost']/expected_cost[name]-1),tier=REFS[name]['tier'],score=round(float(REFS[name]['baseline'])/res['cost'],5),
                    identical=digest(dst)==recipes[name]['sha256'])
    with ThreadPoolExecutor(a.workers) as pool:
        rows=list(pool.map(one,names))
    (out/'results.json').write_text(json.dumps(rows,indent=2)+'\n')
    print(len(rows),'revalidated;',sum(r['identical'] for r in rows),'byte identical')
    if set(names)!=set(REFS):
        for r in rows: print(f"{r['name']}: {r['expected_cost']:.5f} -> {r['cost']:.5f}; cost difference {r['cost_difference_pct']:+.5f}%")
    if set(names)==set(REFS):
        run(['python3',CONTEST/'score.py','-s',out/'solutions','--csv',out/'official.csv'],out/'score.txt')
        scored=list(csv.DictReader(open(out/'official.csv')))
        if len(scored)!=50 or any(r['status']!='допустимо' for r in scored): raise ValueError('Invalid replay')
        score=100*statistics.mean(statistics.mean(float(r['score']) for r in scored if r['tier']==t) for t in 'ABC')
        expected=json.loads((a.portfolio/'summary.json').read_text())['points']; diff=abs(score/expected-1)
        print(f'{expected:.5f} -> {score:.5f} points, difference {diff:.4%}')
        if diff>0.005: raise SystemExit('Outside 0.5% competition replay tolerance')

if __name__=='__main__':
    main()

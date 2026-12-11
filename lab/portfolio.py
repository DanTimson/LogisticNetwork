"""Freeze an independently validated best-of portfolio and its per-network recipes."""
import argparse
import csv
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

from run import CONTEST, ENV, REFS, ROOT, digest, now, short, verified, write_json
sys.path.insert(0,str(CONTEST))
from pack_submission import build


def recipe(directory, name):
    csv_path = directory/'solutions'/f'{name}.csv'
    # A previous portfolio already has verified chains back to the raw data.
    if (directory/'recipes.json').is_file():
        entry = json.loads((directory/'recipes.json').read_text())[name]
        if entry['sha256'] != digest(csv_path): raise ValueError(f'Corrupt portfolio: {csv_path}')
        return entry['stages']
    receipt = directory/'runs'/f'{name}.json'
    if receipt.is_file():
        rec = json.loads(receipt.read_text())
        if not rec['feasible'] or rec['sha256'] != digest(csv_path): raise ValueError(receipt)
        chain = []
        if rec['initial'] is not None:
            parent_csv = ROOT/rec['initial']/f'{name}.csv'
            if rec['initial_sha256'] != digest(parent_csv): raise ValueError(parent_csv)
            chain = recipe(parent_csv.parent.parent, name)
        return chain + [dict(method=rec['method'], args=rec['args'], config=rec['config'], sources=rec['sources'],
                     seconds=rec['seconds'], max_rss_kib=rec['max_rss_kib'], receipt=short(receipt))]
    if directory.resolve() not in {(ROOT/'experiments/round10'/d).resolve() for d in ['stage1','final/work']}:
        raise ValueError(f'Missing project provenance: {csv_path}')
    summary=next(r for r in csv.DictReader(open(directory/'summary.csv')) if r['name']==name)
    t_init=float(next(r for r in csv.DictReader(open(ROOT/'pilot/runs.csv')) if r['name']==name)['seconds_including_io'])
    log=(ROOT/'pilot/polish.log').read_text().splitlines(); t_polish=0
    for a,b in zip(log,log[1:]):
        if a.startswith(name+' ') and b.startswith('elapsed_seconds '): t_polish=int(b.split()[1]); break
    return [dict(method='legacy', steps=int(summary['steps']), seconds=round(t_init+t_polish+float(summary['search_seconds']),4),
              sources='experiments/round10/initial-tree.tar.gz', receipt=short(directory/'summary.csv'))]


def freeze(out, directories):
    if out.exists(): raise ValueError(f'Refusing to overwrite {out}')
    out.parent.mkdir(parents=True,exist_ok=True)
    tmp=Path(tempfile.mkdtemp(prefix=out.name+'.staging.',dir=out.parent)); sol=tmp/'solutions'; sol.mkdir()
    recipes={}; scores=[]
    for name,r in REFS.items():
        trials = []
        for d in directories:
            p = d / 'solutions' / (name+'.csv')
            if not p.exists(): continue
            res=verified(name,p); trials.append((res['cost'],d,p,res))
        if not trials: raise ValueError(f'No valid project candidate for {name}')
        # Preserve the earlier entry if costs tie to within scoring noise.
        cost,d,p,res=trials[0]
        for t in trials[1:]:
            if t[0]<cost-1e-6: cost,d,p,res=t
        chain=recipe(d,name); shutil.copyfile(p,sol/p.name); sig=digest(sol/p.name)
        recipes[name]=dict(source=short(d), sha256=sig, stages=chain)
        base,gv=float(r['baseline']),float(r['gvns_best']); lb=float(r['lower_bound']) if r['lower_bound'] else None
        scores.append(dict(name=name,tier=r['tier'],method=chain[-1]['method'],source=short(d),cost=cost,ratio=base/cost,
            baseline=base,gvns_best=gv,gap_to_gvns_pct=100*(cost/gv-1),lower_bound=lb,
            gap_lb_pct=100*(cost/lb-1) if lb else '', generation_seconds=sum(s['seconds'] for s in chain),
            vehicles=res['vehicles'], vehicle_cost=res['vehicle_cost'], reload_cost=res['reload_cost'],sha256=sig))
    write_json(tmp/'recipes.json',recipes)
    with (tmp/'winners.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=scores[0]);w.writeheader();w.writerows(scores)
    with (tmp/'score.txt').open('w') as f:
        subprocess.run(['python3',str(CONTEST/'score.py'),'-s',str(sol),'--csv',str(tmp/'official.csv')],stdout=f,check=True,env={**os.environ,**ENV})
    scored=list(csv.DictReader(open(tmp/'official.csv')))
    if not (len(scored)==50 and all(r['status']=='допустимо' for r in scored)): raise ValueError('Official validation failed')
    tier={t:statistics.mean(float(r['score']) for r in scored if r['tier']==t) for t in 'ABC'}
    code,names=build(str(sol))
    if set(names)!=set(REFS): raise ValueError('Incomplete packed set')
    (tmp/'submission.py').write_text(code)
    meta=dict(created=now(), inputs=[short(d) for d in directories],tier=tier,points=100*statistics.mean(tier.values()),
        command=['.venv/bin/python','lab/portfolio.py',short(out),*[short(d) for d in directories]])
    write_json(tmp/'summary.json',meta)
    tmp.rename(out);print(json.dumps(meta,sort_keys=True),flush=True)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('out',type=Path);ap.add_argument('directories',type=Path,nargs='+');a=ap.parse_args()
    freeze(a.out.resolve(),[d.resolve() for d in a.directories])

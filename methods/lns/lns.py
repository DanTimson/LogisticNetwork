"""Select groups of requests around a possible trip cancellation and reoptimize their paths."""
import argparse
import csv
import json
import math
import os
import random
import shutil
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/'contest')]
from improve import improve, choose, edges
from validator import evaluate, load_solution, load_instance


def block(instance, routes, step, seed, size):
    offices, d, prices=instance
    rng=random.Random(seed+step*7919); keys=list(routes); rng.shuffle(keys)
    if len(keys)<=size: return keys
    load=Counter(); users=defaultdict(set); hubusers=defaultdict(set); transit=Counter()
    for k in keys:
        for p,q in routes[k].items():
            for e in edges(p): load[e]+=q; users[e].add(k)
            for h in p[1:-1]: transit[h]+=q;hubusers[h].add(k)
    def last(q): return q-50*(math.ceil((q-1e-8)/50)-1)
    def spare(e):
        q=load[e]
        return 50-last(q) if q>1e-8 else 0
    # Target a weak last truck, sometimes leaving the highest-price neighborhood.
    candidates=sorted(load,key=lambda e: -prices[e]/(2+last(load[e]))*rng.uniform(.7,1.3))
    target=candidates[int(len(candidates)*rng.random()**3)]
    s,t=target; q=last(load[target]); group=sorted(users[target]); seen=set(group)
    def extend(items):
        for k in items:
            if k not in seen: seen.add(k);group.append(k)
    def bypass(h):
        return sum(prices[e]*(.1+max(0,1-spare(e)/q)) for e in ((s,h),(h,t)))+q*offices[h][0]
    hubs=sorted((h for h in offices if h not in target),key=bypass)[:4]
    legs={(s,h) for h in hubs}|{(h,t) for h in hubs}; related=set().union(*(users[e] for e in legs))
    # Traffic using the alternative spokes may need to move at the same time.
    # Free demands compressed on saturated hubs too, but do not spend the
    # whole block on high-degree hubs without also including related endpoints.
    extend(k for k in keys if k in related and (k[0]==s or k[1]==t))
    endpoint=[k for k in keys if k[0]==s or k[1]==t]
    pool=[k for k in keys if k in related]
    congested=set().union(*(hubusers[h] for h in hubs if transit[h]>.85*offices[h][1]))
    extend(endpoint[:size//3]);extend(pool[:size//3]); extend([k for k in keys if k in congested][:size//4]);extend(endpoint);extend(pool);extend(keys)
    return group[:size]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--instance',required=True,type=Path);p.add_argument('--input',required=True,type=Path);p.add_argument('--output',required=True,type=Path)
    p.add_argument('--steps',type=int,default=10);p.add_argument('--nodes',type=int,default=2);p.add_argument('--seed',type=int,default=312);p.add_argument('--size',type=int,default=100)
    p.add_argument('--blocks',choices=['old','edge','alternate'],default='alternate');p.add_argument('--no-covers',action='store_true'); a=p.parse_args()
    if a.output.exists() or a.steps<0 or min(a.size,a.nodes)<1: p.error('Illegal output or budget')
    ins=load_instance(a.instance); rows=load_solution(a.input); chk=evaluate(*ins,rows)
    if not chk['feasible'] or not math.isfinite(chk['cost']): raise ValueError(chk)
    best=start=chk['cost']; routes={k:{} for k in ins[1]}
    for _,s,t,q,path in rows:
        part=routes[s,t];path=tuple(path);part[path]=part.get(path,0)+q
    for i in range(a.steps):
        begin=time.monotonic(); idx=a.seed+i
        select=choose(routes,ins[2],idx)[:a.size] if a.blocks=='old' or (a.blocks=='alternate' and i%2==0) else block(ins,routes,i,a.seed,a.size)
        cand=improve(ins,routes,idx,selected=select,node_limit=a.nodes,direct_covers=not a.no_covers)
        res=evaluate(*ins,[(0,*k,q,path) for k,parts in cand.items() for path,q in parts.items()]);accept=res['feasible'] and res['cost']<best-1e-6
        if accept: best=res['cost'];routes=cand
        print(json.dumps(dict(step=i,accepted=accept,feasible=res['feasible'],cost=best,seconds=time.monotonic()-begin)),flush=True)
    a.output.parent.mkdir(exist_ok=True,parents=True);tmp=a.output.with_suffix('.partial.csv')
    if best==start: shutil.copyfile(a.input,tmp)
    else:
        with tmp.open('w',newline='') as f:
            w=csv.writer(f);w.writerow(['src','dst','volume','path_nodes']);w.writerows((k[0],k[1],q,list(path)) for k,parts in routes.items() for path,q in parts.items())
    chk=evaluate(*ins,load_solution(tmp));
    if not chk['feasible'] or abs(chk['cost']-best)>1e-5: raise ValueError(chk)
    os.replace(tmp,a.output)
if __name__=='__main__':main()

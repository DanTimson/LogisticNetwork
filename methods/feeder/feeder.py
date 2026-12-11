"""Jointly choose last direct trucks to cancel and feeder trips to purchase (LP heuristic)."""
import argparse
import csv
import json
import math
import os
import random
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import highspy as hs
import numpy as np
from scipy.sparse import coo_matrix

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'contest'))
from validator import evaluate, load_instance, load_solution
C=50
TOL=1e-8

def trips(q): return max(0,math.ceil((q-TOL)/C))

def check(s):
    if s==hs.HighsStatus.kError: raise RuntimeError('HiGHS call failed')


def solve(instance, args):
    offices,demand,prices=instance; rng=random.Random(args.seed); cap={h:w for h,(f,w) in offices.items()}
    tail={e:d-(trips(d)-1)*C for e,d in demand.items() if d>TOL}
    spare={e:trips(demand.get(e,0))*C-demand.get(e,0) for e in prices}
    pool=[]; vpool=0.0; maxvol=sum(cap.values())*args.pool_factor
    for e in sorted(tail,key=lambda k:-prices[k]/tail[k]):
        pool.append(e); vpool+=tail[e]
        if vpool>=maxvol: break
    kidx={k:i for i,k in enumerate(pool)}; sz=len(pool); m=len(cap)
    office_id={h:sz+i for i,h in enumerate(cap)}
    # Use free space conservatively: a target that is removed cannot ALSO provide a free leg.
    # A purchased feeder on that leg buys one trip above the assumed post-removal count.
    basefree={e: (0.0 if e in kidx else w) for e,w in spare.items()}
    cols=[]; vcost=[]
    for i,k in enumerate(pool):
        s,t=k; r=tail[k]; weighted=[]
        for h in cap:
            if h in k or cap[h]<TOL: continue
            a,b=(s,h),(h,t)
            # Rank feasible transmissions of the last load. A zero-spare but short
            # leg can be useful to many demands if one extra truck is purchased.
            marginal=sum(prices[e]/C * max(0,1-basefree[e]/r) for e in (a,b))
            paid=sum(prices[e] for e in (a,b) if basefree[e]+TOL<r)
            weighted.append((marginal,paid,prices[a]+prices[b],rng.random(),h))
        weighted.sort(key=lambda t:(t[0],t[1],t[3]))
        chosen={v[-1] for v in weighted[:args.hubs]}
        cheap=sorted(weighted,key=lambda t:t[2]); chosen.update(v[-1] for v in cheap[:args.hubs//2])
        # Include low-cost feeder options even where free options fill the shortlist.
        buys=[v for v in weighted if v[1]>0]; chosen.update(v[-1] for v in buys[:args.hubs//2]);
        chosen.update(v[-1] for v in rng.sample(weighted, min(2, len(weighted))))
        for h in sorted(chosen):
            cols.append((k,h)); vcost.append(offices[h][0] - prices[k]/r)
    legs=sorted({e for (a,b),h in cols for e in ((a,h),(h,b))}); ri={e:sz+m+j for j,e in enumerate(legs)}
    nx=len(cols); ne=len(legs); rhs=[tail[k] for k in pool]+list(cap.values())+[basefree[e] for e in legs]; nrow=len(rhs)
    ii=[]; jj=[]; vv=[]
    for j,(k,h) in enumerate(cols):
        for i in [kidx[k],office_id[h],ri[k[0],h],ri[h,k[1]]]:
            ii.append(i);jj.append(j);vv.append(1)
    for j,e in enumerate(legs):
        ii.append(ri[e]);jj.append(nx+j);vv.append(-C)
    mat=coo_matrix((vv,(ii,jj)),shape=(nrow,nx+ne)).tocsc(); del ii,jj,vv
    model=hs.Highs();model.silent()
    for key,value in dict(threads=1,solver='simplex',random_seed=args.seed,primal_feasibility_tolerance=1e-8,dual_feasibility_tolerance=1e-8).items(): check(model.setOptionValue(key,value))
    costs=np.array([prices[e] for e in legs]); dual_cost=np.asarray(vcost+list(costs)); ci=np.arange(nx,nx+ne,dtype=np.int32)
    check(model.addRows(nrow,np.full(nrow,-np.inf),rhs,0,[],[],[]))
    check(model.addCols(nx+ne,dual_cost,np.zeros(nx+ne),np.full(nx+ne,np.inf),mat.nnz,mat.indptr,mat.indices,mat.data))
    best={k:{k:q} for k,q in demand.items() if q>TOL}; best_cost=sum(prices[e]*trips(q) for e,q in demand.items());
    for step in range(args.steps):
        t0=time.monotonic();check(model.run())
        if model.getModelStatus()!=hs.HighsModelStatus.kOptimal: raise RuntimeError(model.modelStatusToString(model.getModelStatus()))
        x=model.getSolution().col_value; use=defaultdict(dict)
        for (k,h),q in zip(cols,x):
            if q>TOL: use[k][h]=q
        flows={k:{k:q} for k,q in demand.items() if q>TOL}; full=0; partial=0
        for k,alloc in use.items():
            if sum(alloc.values())<tail[k]-1e-7:
                partial+=1; continue
            flows[k]={k: demand[k]-tail[k]} if demand[k]-tail[k]>TOL else {}
            flows[k].update({(k[0],h,k[1]):q for h,q in alloc.items()}); full+=1
        rows=[(0,*k,q,p) for k,parts in flows.items() for p,q in parts.items()]; res=evaluate(*instance,rows)
        if not res['feasible'] or not math.isfinite(res['cost']): raise ValueError(res['errors'][:3])
        if res['cost']<best_cost:best,best_cost=flows,res['cost']
        y=np.maximum(0,np.array(x[nx:])); counts=np.ceil(y-1e-8); opened=y>1e-8
        print(json.dumps(dict(step=step,cost=res['cost'],best=best_cost,full=full,partial=partial,pool=sz,columns=nx,
            active_feeders=int(opened.sum()),lp_seconds=round(time.monotonic()-t0,3))),flush=True)
        if step+1==args.steps: break
        # First use slope scaling to discourage paying for small fractional trips.
        # Last solve fixes purchased capacities instead: revert fractional drops to
        # direct shipping, which cannot overload those legs after recomputing counts.
        if step==args.steps-2:
            ub=np.floor(y+args.round_up); check(model.changeColsBounds(ne,ci,np.zeros(ne),ub))
            check(model.changeColsCost(ne,ci,np.zeros(ne)))
        else:
            ratio=np.full(ne, 3.0+step)
            ratio[opened]=np.minimum(14.,counts[opened]/np.maximum(.05,y[opened]))
            check(model.changeColsCost(ne,ci,costs*ratio))
    return best,best_cost


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--instance',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--seed',type=int,default=142);parser.add_argument('--hubs',type=int,default=12)
    parser.add_argument('--pool-factor',type=float,default=1.15);parser.add_argument('--steps',type=int,default=4)
    parser.add_argument('--round-up',type=float,default=.7)
    a=parser.parse_args()
    if a.output.exists() or min(a.hubs,a.steps)<1 or a.pool_factor<=0 or not 0<=a.round_up<1: parser.error('Invalid budget/output')
    inst=load_instance(a.instance); flows,best=solve(inst,a);a.output.parent.mkdir(exist_ok=True,parents=True);tmp=a.output.with_suffix('.partial.csv')
    with tmp.open('w',newline='') as f:
        w=csv.writer(f);w.writerow(['src','dst','volume','path_nodes'])
        w.writerows((k[0],k[1],format(q,'.10f'),list(p)) for k,parts in flows.items() for p,q in parts.items())
    res=evaluate(*inst,load_solution(tmp));
    if not res['feasible'] or abs(res['cost']-best)>1e-4: raise ValueError(res)
    os.replace(tmp,a.output)

if __name__=='__main__': main()

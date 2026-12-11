"""Cancel paid trips, using a warm LP and its dual prices to find replacement capacity."""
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

import highspy as hs
import numpy as np
from scipy.sparse import coo_matrix

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'contest'))
from validator import evaluate, load_instance, load_solution
C=50.
INF=hs.kHighsInf


def count(load):
    return np.maximum(0,np.ceil(load-1e-9))  # load in trucks


def ok(status):
    if status==hs.HighsStatus.kError: raise RuntimeError('HiGHS call failed')


def path_pool(ins, incumbent, limit, seed):
    offices,demand,price=ins; rng=random.Random(seed)
    loads=Counter(); own=defaultdict(set)
    for p,q in incumbent.items():
        own[p[0],p[-1]].add(p)
        for e in zip(p,p[1:]):loads[e]+=q/C
    slack={e:max(0,math.ceil(q-1e-9)-q) for e,q in loads.items()}; verts=sorted(offices)
    paths=[]
    for s,t in demand:
        k=s,t; short=(s,t); opts=own[k].copy();opts.add(short)
        q=demand[k]/C; probe=max(.03,min(.6,q-(int(count(q))-1)))
        paid=[]; new=[]
        for h in verts:
            if h in k:continue
            a,b=(s,h),(h,t); ca,cb=price[a],price[b]
            # Keep both slack-priced paths and, to permit exchanges, some busy cheap paths.
            keep=slack.get(a,0);last=slack.get(b,0);ab=a not in loads;bb=b not in loads
            rate=(ca*(.12+max(0,1-keep/probe))+cb*(.12+max(0,1-last/probe)))*rng.uniform(.83,1.17)
            if ab or bb: new.append((rate+(ca*ab+cb*bb),h))
            else: paid.append((rate,h))
        paid.sort();new.sort()
        for _,h in paid[:limit]+new[:max(2,limit//2)]:opts.add((s,h,t))
        # Two-transfer routes through PAID short endpoint legs only; useful when
        # no single transfer can avoid the target. Existing long paths always stay.
        first=sorted((price[s,h]*(.2+max(0,1-slack[s,h]/probe)),h) for h in verts if h not in k and (s,h) in slack)[:5]
        final=sorted((price[h,t]*(.2+max(0,1-slack[h,t]/probe)),h) for h in verts if h not in k and (h,t) in slack)[:5]
        pairs=sorted((v+w+price[a,b]*(.2+max(0,1-slack[a,b]/probe)),a,b) for v,a in first for w,b in final if a!=b and (a,b) in slack)
        opts.update((s,a,b,t) for _,a,b in pairs[:max(1,limit//4)])
        paths.extend(sorted(opts))
    return paths


class Cancel:
    def __init__(self, ins, best, bestcost, a, seed):
        offices,demand,price=ins;self.ins=ins;self.args=a;self.best=best;self.cost=bestcost
        self.paths=paths=path_pool(ins,best,a.hubs,seed);self.nx=nx=len(paths)
        es=self.es=sorted({e for p in paths for e in zip(p,p[1:])});self.ne=ne=len(es);self.eid=eid={e:i for i,e in enumerate(es)}
        self.prices=np.array([price[e] for e in es]);self.fees=np.array([C*f for f,_ in offices.values()]);self.verts=len(offices)
        krow={k:i for i,k in enumerate(demand)};hh={v:len(demand)+i for i,v in enumerate(offices)}
        self.hoff=len(krow);self.off=off= len(krow)+len(hh);self.ids=np.arange(ne,dtype=np.int32)
        self.erows=self.ids+off;self.bcols=self.ids+nx
        # Borrow columns make a targeted reduction feasible for pricing, but their
        # penalty never enters the accepted cost. Normally all of them are fixed to zero.
        matrix_r=[];matrix_c=[];val=[];cost=[];x0=[];self.load=np.zeros(ne)
        for j,p in enumerate(paths):
            q=best.get(p,0)/C;x0.append(q);cost.append(C*sum(offices[h][0] for h in p[1:-1]))
            rs=[krow[p[0],p[-1]],*(hh[h] for h in p[1:-1])]
            for e in zip(p,p[1:]):
                ei=eid[e];rs.append(off+ei);self.load[ei]+=q
            matrix_r.extend(rs);matrix_c.extend([j]*len(rs));val.extend([1.]*len(rs))
        self.T=count(self.load);self.live=self.T.copy();self.borrow=None
        matrix_r.extend(self.erows);matrix_c.extend(self.bcols);val.extend([-1.]*ne)
        n=nx+ne;m=off+ne;Q=np.array(list(demand.values()))/C
        pen=1E3*max(self.prices)
        lower=np.r_[Q,np.full(m-len(Q),-INF)];upper=np.r_[Q,[w/C for _,w in offices.values()],self.T]
        A=coo_matrix((val,(matrix_r,matrix_c)),shape=(m,n)).tocsc();self.m=g=hs.Highs();g.silent()
        for key,v in dict(threads=1,solver='simplex',simplex_strategy=1,random_seed=seed,simplex_iteration_limit=a.iterations,primal_feasibility_tolerance=1e-8).items():ok(g.setOptionValue(key,v))
        ok(g.addRows(m,lower,upper,0,[],[],[]))
        ok(g.addCols(n,np.r_[cost,np.full(ne,pen)],np.zeros(n),np.r_[np.full(nx,INF),np.zeros(ne)],A.nnz,A.indptr,A.indices,A.data))
        ok(g.setSolution(n,np.arange(n,dtype=np.int32),np.r_[x0,np.zeros(ne)]))
        self.solves=0;self.its=0;self.accepts=0

    def bounds(self,drops,adds):
        nt=self.T.copy()
        for i in drops:nt[i]-=1
        for i in adds:nt[i]+=1
        ids=np.flatnonzero(nt!=self.live).astype(np.int32)
        for i in ids:ok(self.m.changeRowBounds(int(self.erows[i]),-INF,float(nt[i])))
        target=drops[0] if drops else None
        if self.borrow!=target:
            if self.borrow is not None:ok(self.m.changeColBounds(int(self.bcols[self.borrow]),0.,0.))
            if target is not None:ok(self.m.changeColBounds(int(self.bcols[target]),0.,1.))
        self.live,self.borrow=nt,target

    def trial(self,drops,adds):
        self.bounds(drops,adds);g=self.m;ok(g.run());self.solves+=1;info=g.getInfo();self.its+=max(0,info.simplex_iteration_count)
        sol=g.getSolution()
        if not sol.value_valid or info.primal_solution_status!=hs.SolutionStatus.kSolutionStatusFeasible: return False,None
        activity=np.asarray(sol.row_value);actual=activity[self.off:]+np.asarray(sol.col_value[self.nx:]);T=count(actual)
        obj=np.dot(self.prices,T)+np.dot(self.fees,activity[self.hoff:self.off]); changed=False
        if obj<self.cost-1e-6:
            x={p:q*C for p,q in zip(self.paths,sol.col_value[:self.nx]) if q>1e-11}
            r=evaluate(*self.ins,[(0,p[0],p[-1],q,p) for p,q in x.items()]);
            if r['feasible'] and math.isfinite(r['cost']) and r['cost']<self.cost-1e-6:
                self.best,self.cost=x,r['cost'];self.load=np.zeros(len(T))
                for p,q in x.items():
                    for e in zip(p,p[1:]):self.load[self.eid[e]]+=q/C
                self.T=count(self.load);self.accepts+=1;changed=True
        dual=np.asarray(sol.row_dual[self.off:]) if sol.dual_valid else None
        return changed,dual

    def search(self, tries, extra, rng):
        self.trial([],[]); shuffled=lambda:np.asarray([rng.uniform(.65,1.35) for e in self.es]);pool=[]
        for i in range(tries):
            if not pool:
                active=np.flatnonzero(self.T>0);tail=np.maximum(.02,self.load-self.T+1)
                rank=self.prices*shuffled()/tail;pool=list(sorted(active,key=lambda e:rank[e]))
            if not pool:break
            e=pool.pop()
            if self.T[e]<1:continue
            yes,dual=self.trial([e],[])
            if yes or dual is None or extra==0:continue
            # A large negative capacity dual says that more seats on this arc
            # can help the failed cancellation. Buy an entire replacement trip,
            # never a fractional one, and retry the continuous assignment.
            mask=(dual<-.001)&(self.prices<self.prices[e]-.001);mask[e]=False
            choices=sorted(np.flatnonzero(mask),key=lambda j:dual[j]/self.prices[j])[:extra]
            for j in choices:
                yes,_=self.trial([e],[j])
                if yes:break
            if not yes and len(choices)>1 and self.prices[choices[0]]+self.prices[choices[1]]<self.prices[e]:
                self.trial([e],choices[:2])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('instance','input','output'):p.add_argument('--'+k,type=Path,required=True)
    p.add_argument('--seed',type=int,default=142);p.add_argument('--steps',type=int,default=4,help='route pool rebuilds')
    p.add_argument('--hubs',type=int,default=12);p.add_argument('--tries',type=int,default=80);p.add_argument('--extra',type=int,default=3);p.add_argument('--iterations',type=int,default=6000)
    a=p.parse_args();
    if a.output.exists() or min(a.hubs,a.steps,a.tries,a.extra)<0 or a.iterations<1:p.error('Invalid budget/output')
    ins=load_instance(a.instance); rows=load_solution(a.input);chk=evaluate(*ins,rows)
    if not chk['feasible'] or not math.isfinite(chk['cost']):raise ValueError(chk)
    old=bestcost=chk['cost'];best=Counter();
    for _,s,t,q,path in rows:
        if q>1e-9:best[tuple(path)]+=q
    for i in range(a.steps):
        t=time.monotonic();seed=(a.seed+i*7919)%2147483647;lp=Cancel(ins,best,bestcost,a,seed);lp.search(a.tries,a.extra,random.Random(seed))
        best,bestcost=lp.best,lp.cost
        print(json.dumps(dict(step=i,best=bestcost,paths=lp.nx,accepts=lp.accepts,solves=lp.solves,pivots=lp.its,seconds=time.monotonic()-t)),flush=True)
    a.output.parent.mkdir(exist_ok=True,parents=True);tmp=a.output.with_suffix('.partial.csv')
    if bestcost==old:shutil.copyfile(a.input,tmp)
    else:
        with tmp.open('w',newline='') as f:
            w=csv.writer(f);w.writerow(['src','dst','volume','path_nodes']);w.writerows((p[0],p[-1],q,list(p)) for p,q in best.items())
    chk=evaluate(*ins,load_solution(tmp));
    if not chk['feasible'] or abs(chk['cost']-bestcost)>1e-5:raise ValueError(chk)
    os.replace(tmp,a.output)
if __name__=='__main__':main()

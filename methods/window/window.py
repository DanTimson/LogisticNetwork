"""Restricted path MILPs around a shared feeder leg and two competing transfer offices."""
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
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'methods/design'),str(ROOT/'contest')]
from design import Master, ok
from validator import evaluate, load_instance, load_solution
C=50.

def trips(q): return max(0,math.ceil((q-1e-8)/C))
def tail(q): return q-C*(trips(q)-1)
def slack(q): return C*trips(q)-q

def step(ins, incumbent, current, args, index):
    offices,demand,price=ins;seed=(args.seed+7919*index)%2147483647;rng=random.Random(seed)
    verts=sorted(offices);order=verts.copy(); random.Random(args.seed+index//(2*len(verts))).shuffle(order)
    anchor=order[(index//2)%len(order)];side=index%2
    load=Counter();hubusers=defaultdict(Counter);legusers=defaultdict(set);current_paths=defaultdict(list)
    for p,q in incumbent.items():
        k=p[0],p[-1];current_paths[k].append(p)
        for h in p[1:-1]: hubusers[h][k]+=q
        for e in zip(p,p[1:]):load[e]+=q;legusers[e].add(k)
    focus=[k for k in demand if k[side]==anchor]
    def corridor(h):
        # Optimistically pool many removable last loads onto the same first/last
        # leg. Charge one, whole new feeder trip if the shared leg needs it.
        leg=(anchor,h) if side==0 else (h,anchor)
        offers=[]
        for k in focus:
            if h in k or load[k]<=1e-8:continue
            v=tail(load[k])
            if incumbent.get(k,0)+1e-8<v:continue
            other=(h,k[1]) if side==0 else (k[0],h)
            cost2=price[other]*(1 if slack(load[other])<v-1e-8 else 0)
            gain=price[k]-cost2-v*offices[h][0]
            if gain>0:offers.append((gain/v,gain,v,k))
        w=slack(load[leg]); qty=0.;profit=0.;best=0.;bestn=0;added=[]
        for _,gain,v,k in sorted(offers,reverse=True):
            if qty+v>min(w+C,offices[h][1])+1e-8:continue
            added.append(k);qty+=v;profit+=gain
            val=profit-price[leg]*(qty>w+1e-8)
            if val>best:best,bestn=val,len(added)
        return best*rng.uniform(.75,1.25),h,added[:bestn]
    ranked=sorted((corridor(h) for h in verts if h!=anchor),reverse=True)
    targets=[(h,affected) for reward,h,affected in ranked[:args.target_hubs]]
    # Free all endpoint demands and users of the chosen hubs, including those
    # outside the anchor's old traffic. Otherwise a saturated hub could not swap cargo.
    rng.shuffle(focus);picked=set(focus[:args.size]);slots=max(0,args.size-len(picked))
    for h,affected in targets:
        owners=list(hubusers[h]);rng.shuffle(owners)
        owners.sort(key=lambda k:price[k]/hubusers[h][k]*rng.uniform(.8,1.2))
        room=min(max(0,args.size-len(picked)),math.ceil(slots/max(1,len(targets))))
        picked.update([k for k in owners if k not in picked][:room])
    extra=set()
    for h,affected in targets:
        for k in affected: extra.update(legusers[k]);extra.update(legusers[h,k[1]] if side==0 else legusers[k[0],h])
        extra.update(legusers[anchor,h] if side==0 else legusers[h,anchor])
    extra=sorted(extra-picked);rng.shuffle(extra);picked.update(extra[:max(0,args.size-len(picked))])
    # Identify cargo that cannot move this step. Hold its transit charges fixed.
    frozen={p:q for p,q in incumbent.items() if (p[0],p[-1]) not in picked}
    outside=Counter();via=Counter()
    for p,q in frozen.items():
        for e in zip(p,p[1:]):outside[e]+=q
        for h in p[1:-1]:via[h]+=q
    caps={h:(f,max(0.,w-via[h])) for h,(f,w) in offices.items()}
    paths=[];paid={e:slack(q) for e,q in load.items()};paid_out={e:slack(q) for e,q in outside.items()}
    for s,t in sorted(picked):
        k=s,t;alts=set(current_paths[k]);alts.add(k);v=max(1.,tail(demand[k]));
        hubs=[h for h in verts if h not in k and caps[h][1]>1e-8]
        def estimate(h,space):
            return v*caps[h][0]+sum(price[e]*(.12+max(0,1-space.get(e,0)/v)) for e in ((s,h),(h,t)))
        top=set(h for h,_ in targets if h in hubs)
        for space in (paid,paid_out):top.update(sorted(hubs,key=lambda h:estimate(h,space))[:args.hubs])
        top.update(sorted(hubs,key=lambda h:price[s,h]+price[h,t])[:2]); alts.update((s,h,t) for h in top)
        paths.extend(sorted(alts))
    # The old Master prices total flow, not residual flow. Represent just the
    # modulo-C outside cargo on each relevant arc by an IMMUTABLE direct flow.
    # Other whole outside trucks and outside transfer costs are constants.
    es=sorted({e for p in paths for e in zip(p,p[1:])});fake={};warm={p:incumbent[p] for p in paths if p in incumbent and (p[0],p[-1]) in picked}
    limited={k:demand[k] for k in sorted(picked)};pathset=set(paths)
    for e in es:
        residual=outside[e]-C*math.floor((outside[e]+1e-8)/C)
        if residual<=1e-8:continue
        fake[e]=residual;limited[e]=limited.get(e,0.)+residual;warm[e]=warm.get(e,0.)+residual
        if e not in pathset:paths.append(e);pathset.add(e)
    m=Master((caps,limited,price),paths,warm,args.radius,seed,args.lp_iterations)
    pidx={p:j for j,p in enumerate(paths)}
    for e,q in fake.items():
        ok(m.m.changeColBounds(pidx[e],q/C,limited[e]/C)); i=m.eid[e];m.low[i]=max(1.,m.low[i]);ok(m.m.changeColBounds(int(m.yids[i]),m.low[i],m.high[i]))
    sol=m.solve();x,y=sol if sol is not None else (m.x0,m.t0)
    if args.cuts and sol is not None:
        ec,dc=m.cut_round(x,y,args.cuts)
        if ec or dc:
            sol=m.solve(); x,y=sol if sol is not None else (x,y)
    drops,links,ids=m.recommendations(x,y,args.free,rng)
    # Keep a few shared feeder decisions even when the fractional guide
    # spreads across several competing arcs. The solver still prices them in full.
    ids=set(ids)
    for h,affected in targets:
        leg=(anchor,h) if side==0 else (h,anchor)
        for e in [leg,*affected]:
            i=m.eid.get(e)
            if i is not None and m.high[i]>m.low[i]:ids.add(i)
    ids=sorted(ids);lo=m.t0.copy();hi=m.t0.copy();lo[ids]=m.low[ids];hi[ids]=m.high[ids]
    ok(m.m.clearSolver());ok(m.m.changeColsBounds(len(m.yids),m.yids,lo,hi))
    if ids:ok(m.m.changeColsIntegrality(len(ids),m.yids[ids],np.ones(len(ids),dtype=np.uint8)))
    for key,v in dict(solver='choose',simplex_iteration_limit=2147483647,mip_max_nodes=args.nodes,mip_rel_gap=1e-6).items():ok(m.m.setOptionValue(key,v))
    ok(m.m.setSolution(len(m.ids),m.ids,np.r_[m.x0,m.t0]));sol=m.solve()
    info=dict(anchor=anchor,side=side,hubs=[h for h,_ in targets],ods=len(picked),columns=m.nx,free=len(ids),status=m.m.modelStatusToString(m.m.getModelStatus()))
    if sol is None:return incumbent,current,info
    out=Counter(frozen)
    for p,xx in zip(paths,sol[0]):
        q=C*xx-fake.get(p,0.)
        if q<-1e-5:return incumbent,current,dict(info,skip='locked outside flow')
        if q>1e-8:out[p]+=q
    res=evaluate(*ins,[(0,p[0],p[-1],q,p) for p,q in out.items()]);
    if res['feasible'] and res['cost']<current-1e-6:return out,res['cost'],info
    return incumbent,current,dict(info,errors=res['errors'][:2])


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for k in ['instance','input','output']:ap.add_argument('--'+k,type=Path,required=True)
    ap.add_argument('--seed',type=int,default=142);ap.add_argument('--steps',type=int,default=10);ap.add_argument('--nodes',type=int,default=1);ap.add_argument('--free',type=int,default=96)
    ap.add_argument('--size',type=int,default=180);ap.add_argument('--hubs',type=int,default=6);ap.add_argument('--target-hubs',type=int,default=2)
    ap.add_argument('--cuts',type=int,default=128);ap.add_argument('--radius',type=int,default=2);ap.add_argument('--lp-iterations',type=int,default=6000);a=ap.parse_args()
    if a.output.exists() or min(a.radius,a.nodes,a.size,a.lp_iterations,a.target_hubs)<1 or min(a.hubs,a.steps,a.free,a.cuts)<0:ap.error('Invalid budget/output')
    ins=load_instance(a.instance);rows=load_solution(a.input);chk=evaluate(*ins,rows)
    if not chk['feasible'] or not math.isfinite(chk['cost']):raise ValueError(chk)
    incumbent=Counter();
    for _,s,t,q,p in rows:
        if q>1e-9:incumbent[tuple(p)]+=q
    first=best=chk['cost']
    for i in range(a.steps):
        start=time.monotonic();incumbent,best,rec=step(ins,incumbent,best,a,i);print(json.dumps(dict(rec,step=i,cost=best,seconds=time.monotonic()-start)),flush=True)
    a.output.parent.mkdir(exist_ok=True,parents=True);tmp=a.output.with_suffix('.partial.csv')
    if best==first:shutil.copyfile(a.input,tmp)
    else:
        with tmp.open('w',newline='') as f:
            w=csv.writer(f);w.writerow(['src','dst','volume','path_nodes']);w.writerows((p[0],p[-1],q,list(p)) for p,q in incumbent.items())
    chk=evaluate(*ins,load_solution(tmp));
    if not chk['feasible'] or abs(chk['cost']-best)>1e-5:raise ValueError(chk)
    os.replace(tmp,a.output)
if __name__=='__main__': main()

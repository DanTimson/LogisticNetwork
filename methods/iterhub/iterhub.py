"""Warm-start destroy/rebuild of arbitrary simple path routes with grouped-hub MILP repairs."""
import argparse
import csv
import itertools
import json
import math
import os
import random
import shutil
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'methods'/'hubset'), str(ROOT/'contest')]
from hubset import hubset, flat, trucks, TOL
from validator import evaluate, load_instance, load_solution


def destroy(instance, routes, rng, past, cycle):
    """Remove a segment's interior on some paths. Demand and endpoints are unchanged."""
    offices, _, price = instance
    loads, transit, users = Counter(), Counter(), defaultdict(list)
    for p,q in routes.items():
        for e in zip(p,p[1:]): loads[e] += q
        for i in range(1,len(p)-1):
            v=p[i]; transit[v] += q; users[v].append((p,i))
    occupied=sorted(users)
    # Avoid hammering the same hubs; among the rest, concentrate on those
    # with little free cap, but also try less busy hubs in some cycles.
    pool=[v for v in occupied if v not in past[-3:]] or occupied
    if not pool:
        pool=sorted(offices); return routes,[rng.choice(pool)], dict(moves=0,released=0.)
    scores={v:(.35+(transit[v]/offices[v][1])**2)*rng.uniform(.65,1.35) for v in pool}
    h=max(pool,key=scores.get); hubs=[h]
    if cycle%2 and len(occupied)>1:
        near=[v for v in pool if v!=h] or [v for v in occupied if v!=h]
        hubs.append(min(near,key=lambda g:(price[h,g]+price[g,h])*rng.uniform(.7,1.3)))
    result=routes.copy(); done=0; released=Counter()
    cap_moves=rng.randint(3,8)
    for anchor in hubs:
        want=transit[anchor]*rng.uniform(.08,.22)
        candidates=[]
        for p,i in users[anchor]:
            if p not in result: continue
            # Consider removing the selected hub alone, or a contiguous
            # two-hub segment that contains it. This applies to paths of any length.
            best=None
            for u,v in ((i,i),(i-1,i),(i,i+1)):
                if u<1 or v>=len(p)-1: continue
                qmax=min(result[p],want)
                shortcut=(p[u-1],p[v+1]); old=list(zip(p[u-1:v+1],p[u:v+2]))
                seats=max(0.,50*trucks(loads[shortcut])-loads[shortcut]);
                fees=sum(offices[node][0] for node in p[u:v+1])
                for q in (qmax,min(qmax,seats),result[p]):
                    if q<=TOL or q>max(want*1.6,qmax)+TOL: continue
                    delta=price[shortcut]*(trucks(loads[shortcut]+q)-trucks(loads[shortcut]))-q*fees
                    delta+=sum(price[e]*(trucks(loads[e]-q)-trucks(loads[e])) for e in old)
                    rate=delta/(q*(v-u+1)); item=(rate,u,v,q)
                    if best is None or item<best: best=item
            if best is not None:
                rate,u,v,q=best
                # Independent per-piece priority perturbation; objective never changes.
                candidates.append((rate*rng.uniform(.75,1.25),p,u,v,q))
        for _,p,u,v,q in sorted(candidates):
            if want<=TOL or done>=cap_moves*len(hubs): break
            if p not in result: continue
            q=min(q,result[p],want); shortcut=(p[u-1],p[v+1]); new=p[:u]+p[v+1:]
            for e in zip(p[u-1:v+1],p[u:v+2]): loads[e]-=q
            loads[shortcut]+=q
            for g in p[u:v+1]: released[g]+=q
            result[p]-=q; result[new]+=q
            if result[p]<=0: del result[p]
            done+=1; want-=q
    ordered=sorted(released,key=lambda v:-released[v]); hints=list(dict.fromkeys([*hubs,*ordered]))
    return result,hints,dict(moves=done,released=sum(released.values()),released_by_hub=dict(released))


def groups(instance, hints, past, width, steps, rng):
    offices,_,price=instance; nodes=sorted(offices); seen=set()
    order=list(dict.fromkeys([*hints,*reversed(past[-5:])]))
    if len(order)==1 and steps>1:
        h=order[0]; near=sorted((g for g in nodes if g!=h),key=lambda g:price[h,g]+price[g,h]); order.append(near[0])
    for i in range(steps):
        h=order[i%len(order)]; peers=[g for g in nodes if g!=h]
        # Prefer nearby replacements; change the pair/triple across repairs.
        rs={g:(price[h,g]+price[g,h])*rng.uniform(.66,1.34) for g in peers}
        ranked=sorted(peers,key=rs.get); w=min(len(nodes),2+i%2) if width==0 else width
        if i%3==2: rng.shuffle(ranked)
        best=None
        # Usually the first combination is new. Stop at the first new set
        # in ranked order, without materializing triples of all nodes.
        for sub in itertools.combinations(ranked,w-1):
            candidate=(h,*sub); key=tuple(sorted(candidate));
            if best is None: best=candidate
            if key not in seen:
                seen.add(key); best=candidate; break
        yield list(best)


class Search:
    def __init__(self,instance,routes,input_cost):
        self.instance=instance; self.current=routes; self.cost=input_cost
        # Working iterates are never modified in place; keep a distinct best.
        self.best=routes.copy(); self.best_cost=input_cost

    def offer(self,routes,allow_worse=False):
        # Do not let flat() drop a negative/NaN volume before checking it.
        if any(not math.isfinite(q) or q<0 for q in routes.values()):
            return dict(feasible=False,accepted=False,cost=self.cost,best=self.best_cost,errors=['invalid volume'])
        ev=evaluate(*self.instance,flat(routes)); cost=ev['cost']; feasible=ev['feasible'] and math.isfinite(cost)
        take=feasible and (allow_worse or cost < self.cost-1e-6)
        if take: self.current=routes; self.cost=cost
        if feasible and cost < self.best_cost-1e-6:
            self.best=routes.copy(); self.best_cost=cost
        return dict(feasible=feasible,accepted=take,cost=self.cost,best=self.best_cost,
                    **({} if feasible else {'errors':ev['errors'][:3]}))

    def restore(self):
        self.current=self.best.copy(); self.cost=self.best_cost


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--instance',required=True,type=Path); ap.add_argument('--input',required=True,type=Path)
    ap.add_argument('--output',required=True,type=Path); ap.add_argument('--seed',type=int,default=91)
    ap.add_argument('--cycles',type=int,default=4); ap.add_argument('--steps',type=int,default=2,help='MILP repairs per cycle (0 tests best-only fallback)')
    ap.add_argument('--edges',type=int,default=80,help='extra non-incumbent bypass edges, 0=all')
    ap.add_argument('--width',type=int,default=0,choices=(0,2,3),help='0 alternates pairs and triples within a cycle')
    ap.add_argument('--nodes',type=int,default=1); a=ap.parse_args(argv)
    if min(a.cycles,a.steps,a.edges)<0 or a.nodes<1 or a.output.exists(): ap.error('Use nonnegative budgets, positive nodes, and a fresh output')
    ins=load_instance(a.instance); n=len(ins[0]); rows=load_solution(a.input); ev=evaluate(*ins,rows)
    if not ev['feasible'] or not math.isfinite(ev['cost']): raise ValueError(ev['errors'][:3])
    if n<2 or a.width>n: ap.error('Fewer offices than required width')
    routes=Counter()
    for _,_,_,q,p in rows:
        if q>0: routes[tuple(p)]+=q
    state=Search(ins,routes,ev['cost']); t0=time.monotonic(); past=[]; uphill=0
    for c in range(a.cycles):
        t1=time.monotonic(); rng=random.Random(a.seed+104729*c)
        if c%3==0 or state.cost>state.best_cost*1.005: state.restore()
        base=state.cost; trial,anchors,inf=destroy(ins,state.current,rng,past,c)
        out=state.offer(trial,True); uphill+=int(out['accepted'] and out['cost']>base+1e-6)
        print(json.dumps(dict(stage='destroy',cycle=c+1,anchors=anchors,seconds=round(time.monotonic()-t1,4),**inf,**out)),flush=True)
        for i,H in enumerate(groups(ins,anchors,past,a.width,a.steps,rng)):
            t1=time.monotonic(); s=(a.seed+104729*c+7919*i)%2147483647
            candidate,info=hubset(ins,state.current,H,a.edges,a.nodes,s)
            status=state.offer(candidate)
            print(json.dumps(dict(stage='repair',cycle=c+1,step=i+1,seed=s,seconds=round(time.monotonic()-t1,4),**info,**status)),flush=True)
        past.extend(anchors)
    # Publish only a re-validated best. Preserve original bytes if the search
    # (or CSV write/read) never gives a strict validated improvement.
    a.output.parent.mkdir(exist_ok=True,parents=True); tmp=a.output.with_name(a.output.name+'.partial')
    improved=state.best_cost<ev['cost']-1e-6
    if improved:
        with tmp.open('w',newline='') as f:
            w=csv.writer(f); w.writerow(['src','dst','volume','path_nodes'])
            for p,q in state.best.items(): w.writerow([p[0],p[-1],q,list(p)])
        final=evaluate(*ins,load_solution(tmp)); improved=(final['feasible'] and math.isfinite(final['cost']) and
                                                             final['cost']<ev['cost']-1e-6 and abs(final['cost']-state.best_cost)<1e-5)
    if not improved:
        shutil.copyfile(a.input,tmp); final=evaluate(*ins,load_solution(tmp))
        if not final['feasible'] or final['cost']!=ev['cost']: raise ValueError('Input fallback failed re-validation')
    os.replace(tmp,a.output)
    print(json.dumps(dict(cost=final['cost'],improved=improved,uphill_destroys=uphill,seconds=time.monotonic()-t0)),flush=True)


if __name__=='__main__': main()

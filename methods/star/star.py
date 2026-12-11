"""Optimize the freight assigned to one transfer warehouse at a time."""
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

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'contest'))
from validator import evaluate, load_instance, load_solution

C = 50
TOL = 1e-8

def arcs(path):
    return zip(path, path[1:])

def trucks(q):
    return max(0, math.ceil((q - TOL) / C))

def need(f, j):
    return max(0.0, f - (trucks(f)-j)*C) if j else 0.0

def flat(routes):
    return [(0, p[0], p[-1], q, p) for p,q in routes.items() if q > TOL]

def ok(status):
    if status == hs.HighsStatus.kError:
        raise ValueError('Invalid HiGHS operation')


def star(instance, routes, h, budget, nodes, seed):
    offices, _, price = instance
    rng = random.Random(seed)
    fee, cap = offices[h]
    # Remove h, remember the shortcut of each former user. Each piece will be
    # allotted to at most one shortcut so afterwards its split is unambiguous.
    pieces = []
    F, old = Counter(), Counter()
    for path, q in routes.items():
        if h in path[1:-1]:
            i = path.index(h); p = path[:i] + path[i+1:]
            e = p[i-1:i+1]; old[e] += q
        else:
            p = path; e = None
        pieces.append((p, q, e))
        for a in arcs(p):
            F[a] += q
    def slack(e):
        return max(0, C*trucks(F[e])-F[e])
    gain = {}
    def priority(e):
        if e not in gain:
            a,b = e; r = need(F[e], 1)
            # Score the first drop: actual charge saving, plus expected cost
            # on its spokes when this and other diversions share new trucks.
            shared = sum(price[x] * max(0, r-slack(x))/C for x in ((a,h),(h,b)))
            gain[e] = (price[e]-shared)/r - fee
        return gain[e]
    free = defaultdict(list); available = Counter()
    for i, (p, q, was) in enumerate(pieces):
        if h in (p[0], p[-1]):
            continue
        e = was if was else (p if len(p)==2 else max(arcs(p), key=priority))
        free[e].append(i); available[e] += q
    eligible = {e: trucks(F[e])-trucks(F[e]-min(available[e], cap)) for e in free}
    active = [e for e,n in eligible.items() if n > 0]
    # The compressed incumbent never uses MORE warehouse/spoke capacity than
    # the original. Include every shortcut needed by that incumbent.
    inc = {e: trucks(F[e])-trucks(F[e]-old[e]) for e in old}
    must = {e for e, v in inc.items() if v}
    if not must.issubset(active):
        raise ValueError('Incumbent shortcut incorrectly excluded')
    scored = sorted((e for e in active if e not in must), key=lambda e: -priority(e)*rng.uniform(.85,1.15))
    choices = sorted(must.union(scored[:max(0,budget-len(must))] if budget else scored))
    y = {e: j for j,e in enumerate(sorted({leg for a,b in choices for leg in ((a,h),(h,b))}))}
    info = dict(hub=h, eligible=len(active), shortcuts=len(choices), previous=len(must))
    if not choices:
        return routes, info
    rhs = [cap, *(slack(e) for e in y)]
    rows, cols, coeff, lo, hi, obj, initial = [], [], [], [], [], [], []
    def newvar(cost, ub, start, entries):
        j = len(obj); lo.append(0); hi.append(ub); obj.append(cost); initial.append(start)
        for i,v in entries:
            rows.append(i); cols.append(j); coeff.append(v)
        return j
    volumes = Counter(); span = {}
    for e in choices:
        a,b = e; r = need(F[e], 1); k = eligible[e]; j0 = inc.get(e,0)
        ar, br = 1+y[a,h], 1+y[h,b]
        entries = [(i,r) for i in (0, ar, br)]
        if k>1:
            entries.append((len(rhs),-(k-1)))
        v1 = newvar(fee*r-price[e],1,int(j0>0),entries)
        vm = None
        if k>1:
            vm = newvar(fee*C-price[e], k-1, max(0,j0-1), [(0,C),(ar,C),(br,C),(len(rhs),1)])
            rhs.append(0)
        span[e] = v1,vm
        for leg in ((a,h),(h,b)):
            volumes[leg] += need(F[e],j0)
    for e,j in y.items():
        newvar(price[e], trucks(cap), max(0,trucks(F[e]+volumes[e])-trucks(F[e])), [(1+j,-C)])
    n,m = len(obj),len(rhs)
    mat = coo_matrix((coeff,(rows,cols)),shape=(m,n)).tocsc()
    model = hs.Highs(); model.silent()
    for key,value in dict(threads=1, random_seed=seed, mip_max_nodes=nodes, mip_rel_gap=0.00001).items():
        ok(model.setOptionValue(key,value))
    ok(model.addRows(m, np.full(m,-np.inf), np.array(rhs), 0, [],[],[]))
    ok(model.addCols(n,obj,lo,hi,mat.nnz,mat.indptr,mat.indices,mat.data))
    ok(model.changeColsIntegrality(n,np.arange(n,dtype=np.int32),np.ones(n,dtype=np.uint8)))
    ok(model.setSolution(n,np.arange(n,dtype=np.int32),np.asarray(initial,dtype=float)))
    ok(model.run()); sol = model.getSolution(); stats = model.getInfo()
    if not sol.value_valid or stats.primal_solution_status != hs.SolutionStatus.kSolutionStatusFeasible:
        raise RuntimeError(f'Star MILP lost feasible start: {model.modelStatusToString(model.getModelStatus())}')
    info.update(nodes=stats.mip_node_count, status=model.modelStatusToString(model.getModelStatus()))
    insert = {}
    for e,(v1,vm) in span.items():
        k = round(sol.col_value[v1]) + (round(sol.col_value[vm]) if vm is not None else 0)
        left = need(F[e], k)
        if left <= TOL:
            continue
        for i in sorted(free[e], key=lambda i: (pieces[i][2] is None, i)):
            if left <= TOL: break
            q = min(left, pieces[i][1]); left -= q; insert[i] = e,q
        if left > 1e-6:
            raise ValueError('Assignment exceeds eligible cargo')
    candidate = Counter()
    for i, (p,q,_) in enumerate(pieces):
        if i in insert:
            (a,b), v = insert[i]; j = p.index(a)+1
            candidate[p[:j]+(h,)+p[j:]] += v; q -= v
        if q > TOL:
            candidate[p] += q
    return candidate, info


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--instance', required=True, type=Path); ap.add_argument('--input',required=True,type=Path)
    ap.add_argument('--output',required=True,type=Path); ap.add_argument('--seed',type=int,default=142)
    ap.add_argument('--steps',type=int,default=12); ap.add_argument('--edges',type=int,default=160,help='shortcut budget per hub, in addition to any required for a feasible start if over budget; 0=all')
    ap.add_argument('--nodes',type=int,default=3); a=ap.parse_args()
    if a.output.exists() or min(a.steps,a.edges)<0 or a.nodes < 1:
        ap.error('Use a new output and positive node budget')
    instance=load_instance(a.instance); rows=load_solution(a.input)
    res=evaluate(*instance,rows)
    if not res['feasible'] or not math.isfinite(res['cost']): raise ValueError(res)
    best=res['cost']; routes=Counter()
    for _,s,t,q,p in rows:
        if q>TOL: routes[tuple(p)] += q
    offices=sorted(instance[0]); t0=time.monotonic()
    for i in range(a.steps):
        if i%len(offices)==0:
            order=offices.copy(); random.Random(a.seed+i).shuffle(order)
        h=order[i%len(offices)]; t1=time.monotonic()
        candidate,info=star(instance,routes,h,a.edges,a.nodes,(a.seed+7919*i)%2147483647)
        res=evaluate(*instance,flat(candidate)); price=res['cost']
        if not res['feasible'] or not math.isfinite(price):
            raise ValueError(res['errors'][:3])
        if price<best-1e-6:
            routes,best=candidate,price
        info.update(step=i+1,cost=best,seconds=round(time.monotonic()-t1,4)); print(json.dumps(info),flush=True)
    a.output.parent.mkdir(exist_ok=True,parents=True); tmp=a.output.with_suffix('.partial.csv')
    with tmp.open('w',newline='') as f:
        w=csv.writer(f); w.writerow(['src','dst','volume','path_nodes'])
        for p,q in routes.items():
            w.writerow([p[0],p[-1],q,list(p)])
    checked=evaluate(*instance,load_solution(tmp))
    if not checked['feasible'] or abs(checked['cost']-best)>1e-5: raise ValueError(checked)
    os.replace(tmp,a.output); print(json.dumps(dict(cost=best,seconds=time.monotonic()-t0)))


if __name__=='__main__':
    main()

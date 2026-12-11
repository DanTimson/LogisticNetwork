"""Jointly assign traffic on bypass edges to a small group of transfer warehouses."""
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

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'contest'))
from validator import evaluate, load_instance, load_solution

C = 50
TOL = 1e-8  # ignore accumulated arithmetic noise, not the validator's 1e-4 allowance


def trucks(q):
    return max(0, math.ceil((q - TOL) / C))


def need(f, j):
    return max(0., f - C*(trucks(f)-j)) if j else 0.


def flat(routes):
    return [(0, p[0], p[-1], q, p) for p, q in routes.items() if q > 0]


def ok(s):
    if s == hs.HighsStatus.kError:
        raise RuntimeError('HiGHS operation failed')


def hubset(instance, routes, hubs, edges, nodes, seed):
    """One group MILP. Return an expanded candidate for official validation."""
    offices, _, price = instance
    H = set(hubs)
    if len(H) != len(hubs) or not 2 <= len(H) <= 4:
        raise ValueError('Need 2-4 distinct hubs')
    hubs = sorted(H)
    frozen, frozen_transit = Counter(), Counter()
    F, old, old_total = Counter(), Counter(), Counter()
    pieces = []
    for path, q in routes.items():
        internal = [v for v in path[1:-1] if v in H]
        if path[0] in H or path[-1] in H or len(internal) > 1:
            p = path; frozen[p] += q
            for v in internal:
                frozen_transit[v] += q
        elif internal:
            h = internal[0]; i = path.index(h); p = path[:i] + path[i+1:]
            e = p[i-1:i+1]; old[e,h] += q; old_total[e] += q
            pieces.append((p, q, e, h))
        else:
            p = path; pieces.append((p, q, None, None))
        for e in zip(p,p[1:]):
            F[e] += q
    cap = {h:max(0., offices[h][1]-frozen_transit[h]) for h in hubs}
    total_cap = sum(cap.values())
    def slack(leg):
        return max(0., trucks(F[leg])*C-F[leg])
    # Estimate the cost per unit of the first truck drop. For ranking only,
    # share the last load across the best-priced hubs up to their residual caps.
    gains = {}
    def priority(e):
        if e not in gains:
            a,b = e; r = need(F[e],1)
            if r <= TOL or r > total_cap+TOL:
                gains[e] = -math.inf
            else:
                quotes = []
                for h in hubs:
                    q = min(r, cap[h]);
                    if q <= TOL: continue
                    expected = sum(price[l]*max(0., q-slack(l))/C for l in ((a,h),(h,b)))
                    quotes.append((offices[h][0]+expected/q, h))
                left = r; cost = 0.
                for rate,h in sorted(quotes):
                    q = min(left,cap[h]); cost += q*rate; left -= q
                    if left <= TOL: break
                gains[e] = (price[e]-cost)/r
        return gains[e]
    free, available = defaultdict(list), Counter()
    for i,(p,q,was,_) in enumerate(pieces):
        e = was if was is not None else (p if len(p)==2 else max(zip(p,p[1:]),key=priority))
        free[e].append(i); available[e] += q
    kmax = {e:trucks(F[e])-trucks(F[e]-min(a,total_cap)) for e,a in available.items()}
    prior = {e:trucks(F[e])-trucks(F[e]-q) for e,q in old_total.items()}
    must = {e for e,j in prior.items() if j>0}
    if any(kmax[e]<prior[e] for e in must):
        # An outside solver can use a tiny part of the validator's tolerance.
        # Do not enlarge our capacity limits to force such a warm start.
        return routes, dict(hubs=hubs, skipped='compressed incumbent exceeds strict group limits')
    extras = [e for e,k in kmax.items() if k>0 and e not in must]
    rng = random.Random(seed)
    extras.sort(key=lambda e:-priority(e)*rng.uniform(.85,1.15))
    choices = sorted(must.union(extras[:edges] if edges else extras))
    info = dict(hubs=hubs, eligible=len(extras)+len(must), choices=len(choices), mandatory=len(must),
                frozen_paths=len(frozen), frozen_transit=[frozen_transit[h] for h in hubs])
    split = {}
    if choices:
        # Continuous x[e,h] allocate the chosen bypass load. One integer y
        # per actual directed spoke prices trucks shared across *all* its x's.
        legs = sorted({leg for a,b in choices for h in hubs if cap[h]>TOL for leg in ((a,h),(h,b))})
        hrow = {h:i for i,h in enumerate(hubs)}
        lrow = {leg:len(hubs)+i for i,leg in enumerate(legs)}
        upper = [cap[h] for h in hubs] + [slack(l) for l in legs]
        lower = [-math.inf]*len(upper)
        rows,cols,data,obj,ub,start,integer = [],[],[],[],[],[],[]
        def row(lo,hi):
            i = len(upper); lower.append(lo); upper.append(hi); return i
        def col(c,hi,warm,entries,is_int=False):
            j = len(obj); obj.append(c); ub.append(hi); start.append(warm)
            if is_int: integer.append(j)
            for i,v in entries:
                rows.append(i); cols.append(j); data.append(v)
            return j
        span = {}; xcol = {}; added = Counter()
        for e in choices:
            a,b = e; r = need(F[e],1); k = kmax[e]; j0 = prior.get(e,0)
            eq = row(0.,0.); first_terms = [(eq,-r)]
            if k>1:
                link = row(-math.inf,0.); first_terms.append((link,-(k-1)))
            first = col(-price[e],1,int(j0>0),first_terms,True)
            more = None if k==1 else col(-price[e],k-1,max(0,j0-1),[(eq,-C),(link,1.)],True)
            span[e] = first, more
            target0 = need(F[e],j0)
            # Compression never increases any former e,h shift: computing
            # this allocation proportionally preserves each local capacity.
            for h in hubs:
                if cap[h]<=TOL: continue
                q0 = target0 * old[e,h]/old_total[e] if target0 else 0.
                l1,l2 = (a,h),(h,b)
                xcol[e,h] = col(offices[h][0],min(need(F[e],k),cap[h]),q0,
                                [(eq,1.),(hrow[h],1.),(lrow[l1],1.),(lrow[l2],1.)])
                added[l1] += q0; added[l2] += q0
        for l in legs:
            h = l[0] if l[0] in H else l[1]
            y0 = max(0,trucks(F[l]+added[l])-trucks(F[l]))
            col(price[l],trucks(cap[h]),y0,[(lrow[l],-C)],True)
        n,m = len(obj),len(upper); index = np.arange(n,dtype=np.int32)
        mat = coo_matrix((data,(rows,cols)),shape=(m,n)).tocsc()
        mdl = hs.Highs(); mdl.silent()
        for key,val in dict(threads=1,random_seed=seed,mip_max_nodes=nodes,mip_rel_gap=1e-5).items():
            ok(mdl.setOptionValue(key,val))
        ok(mdl.addRows(m,np.array(lower),np.array(upper),0,[],[],[]))
        ok(mdl.addCols(n,obj,np.zeros(n),ub,mat.nnz,mat.indptr,mat.indices,mat.data))
        ok(mdl.changeColsIntegrality(len(integer),np.asarray(integer,dtype=np.int32),np.ones(len(integer),dtype=np.uint8)))
        ok(mdl.setSolution(n,index,np.asarray(start,dtype=float))); ok(mdl.run())
        sol,stats = mdl.getSolution(),mdl.getInfo()
        info.update(model_status=mdl.modelStatusToString(mdl.getModelStatus()), nodes=stats.mip_node_count,
                    integers=len(integer), continuous=len(xcol), shared_spokes=len(legs))
        if not sol.value_valid or stats.primal_solution_status!=hs.SolutionStatus.kSolutionStatusFeasible:
            return routes, dict(info, skipped='no primal solution')
        vals = sol.col_value
        for e,(first,more) in span.items():
            j = round(vals[first])+(round(vals[more]) if more is not None else 0)
            target = need(F[e],j)
            if target<=TOL: continue
            xs = {h:max(0.,vals[xcol[e,h]]) if (e,h) in xcol else 0. for h in hubs}
            amt = sum(xs.values())
            if amt<=TOL or abs(amt-target)>1e-5:
                return routes,dict(info,skipped='numerically inconsistent bypass assignment')
            split[e] = {h:v*target/amt for h,v in xs.items() if v>0}
    # Each piece owns a single segment. All nodes of that piece are outside
    # H, so inserting any one selected warehouse gives another simple path.
    insert = defaultdict(list)
    for e,rem in split.items():
        for i in free[e]:
            if not rem: break
            p,left,_,was = pieces[i]
            for h in sorted(rem,key=lambda h:(h!=was,h)):
                q = min(left,rem[h]); rem[h] -= q; left -= q
                if q>0: insert[i].append((h,q,e))
                if rem[h]<=TOL: del rem[h]
                if left<=TOL: break
        if sum(rem.values())>1e-6:
            return routes,dict(info,skipped='assignment exceeds movable pieces')
    out = frozen.copy()
    for i,(p,q,_,_) in enumerate(pieces):
        for h,x,e in insert.get(i,()):
            j = p.index(e[0])+1
            out[p[:j]+(h,)+p[j:]] += x; q -= x
        if q>0: out[p] += q
    return out, info


def group_order(offices,price,width,steps,seed):
    # Rotate a shuffled anchor; generally pair it with nearby hubs likely to
    # compete for the same cargo, but every fourth step probes a distant set.
    for i in range(steps):
        if i%len(offices)==0:
            anchors = offices.copy(); random.Random(seed+i).shuffle(anchors)
        h = anchors[i%len(offices)]; peers = [g for g in offices if g!=h]
        rs = random.Random((seed+7919*i)%2147483647)
        if i%4==3: rs.shuffle(peers)
        else: peers.sort(key=lambda g:(price[g,h]+price[h,g])*rs.uniform(.70,1.30))
        yield [h,*peers[:width-1]]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--instance',type=Path,required=True); ap.add_argument('--input',type=Path,required=True)
    ap.add_argument('--output',type=Path,required=True); ap.add_argument('--seed',type=int,default=142)
    ap.add_argument('--steps',type=int,default=8); ap.add_argument('--edges',type=int,default=120,help='max non-incumbent bypass edges per group; 0=all')
    ap.add_argument('--nodes',type=int,default=1); ap.add_argument('--width',type=int,default=2,choices=(2,3,4))
    a = ap.parse_args(argv)
    if a.output.exists() or min(a.steps,a.edges)<0 or a.nodes<1: ap.error('Use a new output and positive node budget')
    instance = load_instance(a.instance); rows = load_solution(a.input)
    baseline = evaluate(*instance,rows)
    if not baseline['feasible'] or not math.isfinite(baseline['cost']): raise ValueError(baseline)
    routes = Counter(); best = baseline['cost']; offices = sorted(instance[0]); t0 = time.monotonic()
    if a.width>len(offices): ap.error('More hubs than offices')
    for _,_,_,q,p in rows:
        if q>0: routes[tuple(p)] += q
    for i,hubs in enumerate(group_order(offices,instance[2],a.width,a.steps,a.seed)):
        tse = time.monotonic(); s = (a.seed+i*7919)%2147483647
        candidate,info = hubset(instance,routes,hubs,a.edges,a.nodes,s)
        verdict = evaluate(*instance,flat(candidate)); price = verdict['cost']
        accepted = verdict['feasible'] and math.isfinite(price) and price<best-1e-6
        if accepted: routes,best = candidate,price
        if not verdict['feasible']: info['errors']=verdict['errors'][:3]
        print(json.dumps(dict(info,step=i+1,seed=s,feasible=verdict['feasible'],accepted=accepted,cost=best,
                              seconds=round(time.monotonic()-tse,4))),flush=True)
    a.output.parent.mkdir(exist_ok=True,parents=True); tmp = a.output.with_name(a.output.name+'.partial')
    if best==baseline['cost']:
        shutil.copyfile(a.input,tmp)
    else:
        with tmp.open('w',newline='') as f:
            w=csv.writer(f); w.writerow(['src','dst','volume','path_nodes'])
            for p,q in routes.items(): w.writerow([p[0],p[-1],q,list(p)])
    checked = evaluate(*instance,load_solution(tmp))
    if not checked['feasible'] or abs(checked['cost']-best)>1e-5: raise ValueError(checked)
    os.replace(tmp,a.output)
    print(json.dumps(dict(cost=best,seconds=time.monotonic()-t0)),flush=True)


if __name__=='__main__':
    main()

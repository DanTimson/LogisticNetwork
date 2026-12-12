#!/usr/bin/env python3
"""Global path MILP with edge-flow cuts, capacity-priced detours and LP truck moves."""

import argparse
import csv
import json
import math
import os
import random
import shutil
import sys
import tempfile
import time
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

sys.dont_write_bytecode = True
import highspy as hs
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "contest"))
from validator import VEHICLE_CAPACITY as C
from validator import evaluate, load_instance, load_solution

# The model's continuous variables are in truckloads, not cargo units.
INF = hs.kHighsInf
TOL = 1e-9


def arcs(path):
    return zip(path, path[1:])


def count(load):
    return max(0, math.ceil(load - TOL))


def od(p):
    return p[0], p[-1]


def assess(ins, routes):
    return evaluate(*ins, ((i, *od(p), q, p) for i, (p, q) in enumerate(routes.items())))


def route_pool(ins, incumbent, hubs, two, rng):
    offices, demand, prices = ins
    vertices = sorted(offices)
    loads, transit = Counter(), Counter()
    own_arcs, own_via, current = defaultdict(Counter), defaultdict(Counter), defaultdict(list)
    segments = defaultdict(set)
    for p, q in incumbent.items():
        k = od(p); current[k].append(p)
        for e in arcs(p):
            loads[e] += q; own_arcs[k][e] += q
        for h in p[1:-1]:
            transit[h] += q; own_via[k][h] += q
        # Incumbent multi-leg segments reveal connections not found by cheap-leg ranking.
        for i in range(len(p)):
            for j in range(i+2, min(len(p), i+4)):
                segments[p[i],p[j]].add(p[i:j+1])
    spare = {e: max(0., C*count(q/C)-q) for e, q in loads.items()}
    paths = []
    for k in sorted(demand):
        s, t = k; d = demand[k]
        if d <= 0:
            continue
        tail = min(C, max(0., d - C*(count(d/C)-1)))
        # Probe both small last-truck fragments and a substantial part of this OD.
        q = min(d, max(tail, .25*min(d,C)))
        usable = [h for h in vertices if h not in k and offices[h][1] > 0]
        h_cost = {h: q*offices[h][0] + .30*prices[k]*max(0., 1 - max(0., (
               offices[h][1] - transit[h] + own_via[k][h]))/q) for h in usable}

        def leg(e):
            if e not in prices:
                return INF
            gap = max(0., 1 - (spare.get(e, 0) + own_arcs[k][e]) / q)
            # Buying an extra trip for a short shipment is not a cheap fractional purchase.
            return prices[e] * (.09*q/C + gap*(.45 + .40*(e not in loads)))

        left = {h: leg((s, h)) for h in usable}
        right = {h: leg((h, t)) for h in usable}
        valid = [h for h in usable if (s, h) in prices and (h, t) in prices]
        paid = sorted(valid, key=lambda h: (left[h]+right[h]+h_cost[h])*rng.uniform(.90,1.1))
        distance = sorted(valid, key=lambda h: ((prices[s,h]+prices[h,t])*q/C +
                                                offices[h][0]*q)*rng.uniform(.90,1.1))
        selected = set(current[k]); selected.add(k)
        chosen = set(paid[:(2*hubs+2)//3]);
        for h in distance:
            if len(chosen) >= hubs:
                break
            chosen.add(h)
        selected.update((s, h, t) for h in chosen)
        if two:
            a = sorted((h for h in usable if (s,h) in prices), key=lambda h: left[h]+h_cost[h])[:5]
            b = sorted((h for h in usable if (h,t) in prices), key=lambda h: right[h]+h_cost[h])[:5]
            double = {(s,u,v,t) for u in a for v in b if u != v and (u,v) in prices}
            double.update(p for p in segments[k] if len(p)==4)
            def value(p):
                _, u, v, _ = p
                return (left[u]+leg((u,v))+right[v]+h_cost[u]+h_cost[v])*rng.uniform(.92,1.08)
            selected.update(sorted(sorted(double), key=value)[:two])
        paths.extend(sorted(selected))
    return paths


def feeder_frontier(ins, routes, paths, width, rng):
    """Find expensive last trips and price directed one-hub bypasses at *integer* cost."""
    offices, _, prices = ins
    load, via = Counter(), Counter()
    users = defaultdict(list)
    for p,q in routes.items():
        for h in p[1:-1]:
            via[h] += q
        for i,e in enumerate(arcs(p)):
            load[e] += q; users[e].append((p,i))
    rooms = {e:max(0., C*count(q/C)-q) for e,q in load.items()}
    tail = {e:q-C*(count(q/C)-1) for e,q in load.items() if count(q/C)>0}
    ranked = sorted(tail,key=lambda e:-prices[e]/(.2+tail[e]/C)*rng.uniform(.86,1.14))
    shortlist = []
    for e in ranked[:4*width]:
        a,b = e; options=[]; need = tail[e]
        for h,(fee,cap) in offices.items():
            l,r = (a,h),(h,b)
            if h in e or cap<=0 or l not in prices or r not in prices:
                continue
            okpaths = [(p,i) for p,i in users[e] if h not in p]
            possible = sum(routes[p] for p,i in okpaths)
            if possible<=0:
                continue
            extra = tuple(f for f in (l,r) if rooms.get(f,0.)+1e-8 < min(need,possible))
            # Price replacement trips, not the fractional volume of a last truck. A single
            # cheap feeder can let many ODs bypass the expensive shared leg simultaneously.
            penalty = max(0.,1-possible/need) + max(0.,1-max(0.,cap-via[h])/need)
            estimated = sum(prices[f] for f in extra) + fee*min(need,possible) + .5*prices[e]*penalty
            options.append((estimated, h, extra, okpaths))
        if options:
            options.sort(key=lambda z:(z[0],z[1]))
            # Penalize largely full last trips, but don't rule out a profitable full-truck move.
            score = (prices[e] - options[0][0])/(.3+need/C)
            shortlist.append((score,e,options[:3]))
    new_paths=set(paths); bundles={}
    for _,e,opts in sorted(shortlist,key=lambda z:(-z[0],z[1]))[:width]:
        bundles[e]=[]
        for estimated,h,extra,okpaths in opts:
            if extra not in bundles[e]:
                bundles[e].append(extra)
            for p,i in okpaths:
                new_paths.add(p[:i+1]+(h,)+p[i+1:])
    return sorted(new_paths,key=lambda p:(od(p),p)),bundles


def frontier_block(master, feeders, drops, free, cap):
    """Reserve part of the free set for drop+feeder bundles, keep the LP's other choices."""
    preferred=[]; priorities={}; anchors=[]
    for e,opts in feeders.items():
        i=master.eid[e]; anchors.append(i)
        pri = [tuple(master.eid[f] for f in group) for group in opts]
        priorities[i]=pri
        preferred.append(i)
        for group in pri:
            preferred.extend(group)
    if cap and len(free) < len(master.edges):
        pref=list(dict.fromkeys(preferred))[:max(1,(cap+1)//2)]
        # free is sorted by edge id, not merit. Preserve a price-ranked slice of the old
        # drop list plus the LP-supported expansions, instead of filling by endpoint id.
        free_set=set(free)
        old_drops=[i for i in drops if i in free_set]; old_drop_set=set(old_drops)
        retained=[i for i in free if i not in old_drop_set]
        front=list(dict.fromkeys(pref+retained[:cap//4]+old_drops+retained))[:cap]
        free=sorted(front)
    return list(dict.fromkeys(anchors+drops)),priorities,free


def trust_region(master, center, lo, hi, free, radius):
    """Enforce sum |y-center| <= radius. One auxiliary per two-sided free edge only."""
    indices=[]; signs=[]; rows=[]; rhs=float(radius)
    n=master.m.getNumCol(); aux=0
    for i in free:
        y=int(master.yids[i]); c=center[i]
        if lo[i]==hi[i]:
            continue
        if lo[i]>=c:
            indices.append(y); signs.append(1.); rhs+=c
        elif hi[i]<=c:
            indices.append(y); signs.append(-1.); rhs-=c
        else:
            a=n+aux; aux+=1
            # d >= y-c and d >= c-y. Continuous d suffices (y and c are integer).
            rows.extend([(-INF,c,[y,a],[1.,-1.]), (-INF,-c,[y,a],[-1.,-1.])])
            indices.append(a); signs.append(1.)
    if aux:
        ok(master.m.addCols(aux,np.zeros(aux),np.zeros(aux),np.full(aux,float(radius)),0,[],[],[]))
    rows.append((-INF,rhs,indices,signs)); add_rows(master.m,rows)
    return aux


def ok(status):
    if status == hs.HighsStatus.kError:
        raise RuntimeError("HiGHS call failed")


def add_rows(model, rows):
    if not rows:
        return
    lo, hi, starts, idx, vals = [], [], [0], [], []
    for lower, upper, columns, coefficients in rows:
        lo.append(lower); hi.append(upper); idx.extend(columns); vals.extend(coefficients)
        starts.append(len(idx))
    ok(model.addRows(len(rows), lo, hi, len(idx), starts, idx, vals))


def chord(q):
    """For fractional aggregate demand q, return r, b for x <= b + r*y."""
    m = math.floor(q); r = q - m
    return (r, m*(1-r)) if TOL < r < 1 - TOL else None


class Master:
    def __init__(self, ins, paths, incumbent, radius, seed, lp_limit):
        offices, demand, prices = ins
        self.paths = paths; self.nx = len(paths)
        self.edges = edges = sorted({e for p in paths for e in arcs(p)})
        self.eid = {e:i for i,e in enumerate(edges)}
        self.d = {k:q/C for k,q in demand.items() if q > 0}
        self.kpaths = defaultdict(list); self.parts = [defaultdict(list) for _ in edges]
        via = defaultdict(list)
        self.pe = []
        for j,p in enumerate(paths):
            k = od(p); self.kpaths[k].append(j)
            ei = [self.eid[e] for e in arcs(p)]; self.pe.append(ei)
            for i in ei:
                self.parts[i][k].append(j)
            for h in p[1:-1]:
                via[h].append(j)
        self.price = [prices[e] for e in edges]
        self.x0 = [incumbent.get(p,0)/C for p in paths]
        self.f0 = [sum(self.x0[j] for js in parts.values() for j in js) for parts in self.parts]
        self.t0 = np.array([count(f) for f in self.f0], dtype=float)
        self.low = np.maximum(0., self.t0 - radius); self.high = self.t0 + radius
        for i,parts in enumerate(self.parts):
            self.high[i] = min(self.high[i], max(self.t0[i], count(sum(self.d[k] for k in parts))))
        self.yids = self.nx + np.arange(len(edges), dtype=np.int32)
        self.ids = np.arange(self.nx + len(edges), dtype=np.int32)
        self.m = m = hs.Highs()
        for key, val in (("output_flag",False),("threads",1),("parallel","off"),("random_seed",seed),
                         ("solver","simplex"),("simplex_iteration_limit",lp_limit)):
            ok(m.setOptionValue(key,val))
        costs = [C*sum(offices[h][0] for h in p[1:-1]) for p in paths]+self.price
        # Demand equalities bound each x; no duplicate nonzero path upper bounds needed.
        ok(m.addCols(len(costs), costs, np.r_[np.zeros(self.nx),self.low],
                     np.r_[np.full(self.nx,INF),self.high], 0,[],[],[]))
        rows = [(self.d[k], self.d[k], js, [1.]*len(js)) for k,js in self.kpaths.items()]
        for h,js in via.items():
            rows.append((-INF, offices[h][1]/C, js, [1.]*len(js)))
        for i,parts in enumerate(self.parts):
            js = [j for group in parts.values() for j in group]
            rows.append((-INF,0., js+[self.nx+i], [1.]*len(js)+[-1.]))
        # For singleton cuts every direct OD has just one path containing its direct edge.
        self.covers = set(); self.degrees = set()
        for k in self.kpaths:
            i = self.eid[k]; coef = chord(self.d[k])
            if coef:
                rows.append(self.cover_row(i,(k,),coef)); self.covers.add((i,(k,)))
        self.out_arcs, self.in_arcs = defaultdict(list), defaultdict(list)
        self.out_d, self.in_d = Counter(), Counter()
        for i,(a,b) in enumerate(edges):
            self.out_arcs[a].append(i); self.in_arcs[b].append(i)
        for (a,b), q in self.d.items():
            self.out_d[a] += q; self.in_d[b] += q
        self.vertices = sorted(offices)
        for v in self.vertices:
            for es,d in ((self.out_arcs[v], self.out_d[v]),(self.in_arcs[v],self.in_d[v])):
                if count(d):
                    rows.append((count(d),INF,[self.nx+i for i in es], [1.]*len(es)))
        add_rows(m,rows)

    def cover_row(self, i, subset, coef):
        r,b = coef
        js = [j for k in subset for j in self.parts[i][k]]
        return (-INF, b, js+[self.nx+i], [1.]*len(js)+[-r])

    def cut_round(self,x,y,limit):
        # Each candidate row below cuts the current LP point, never an integer design.
        proposed = {}
        for i, parts in enumerate(self.parts):
            m = math.floor(max(0.,y[i])); lam = y[i]-m
            if not 1e-7 < lam < 1-1e-7:
                continue
            items = []
            for k, js in parts.items():
                v = sum(x[j] for j in js); q = self.d[k]
                coef = chord(q); key = (i,(k,))
                if coef and key not in self.covers:
                    r,b = coef; viol = v - r*y[i] - b
                    if viol > 1e-7:
                        proposed[key] = (viol*self.price[i], coef)
                w = v-lam*q
                if w > 1e-7 and q < m+1-TOL:
                    items.append((k,q,v,w))
            # Knapsack screen: maximize sum(v-lam*q) with sum(q)<m+1. A violated cut
            # automatically has sum(q)>m. Two greedy orders, not exact separation.
            for sortkey in (lambda a:a[3]/a[1], lambda a:a[3]):
                subset, total, flow = [], 0., 0.
                best, record = 0., None
                for k, q, v, w in sorted(items,key=sortkey,reverse=True):
                    if total+q >= m+1-TOL:
                        continue
                    subset.append(k); total += q; flow += v
                    if len(subset)<2 or total<=m+TOL:
                        continue
                    coef = chord(total)
                    if not coef:
                        continue
                    r,b=coef; viol=flow-r*y[i]-b
                    if viol > best+1e-7:
                        key = (i, tuple(sorted(subset)))
                        if key not in self.covers:
                            best, record = viol, (key,coef)
                if record:
                    key,coef=record; proposed[key]=(best*self.price[i],coef)
        # Also screen 2-office crossing cuts using aggregate in/out degree sums.
        y_edges = dict(zip(self.edges,y)); outgoing, incoming = Counter(), Counter()
        for (a,b),z in y_edges.items():
            outgoing[a]+=z; incoming[b]+=z
        pairs = []
        for u,v in combinations(self.vertices,2):
            internal_y = y_edges.get((u,v),0.) + y_edges.get((v,u),0.)
            internal_d = self.d.get((u,v),0.) + self.d.get((v,u),0.)
            for side,d,z in (("out",self.out_d,outgoing),("in",self.in_d,incoming)):
                key=(side,u,v)
                rhs = count(d[u]+d[v]-internal_d)
                viol=rhs - (z[u]+z[v]-internal_y)
                if viol > 1e-7 and key not in self.degrees:
                    pairs.append((viol,key,rhs))
        rows = []
        for viol,(side,u,v),rhs in sorted(pairs,reverse=True)[:limit//8]:
            ar = self.out_arcs if side=="out" else self.in_arcs
            es = [self.nx+i for s in (u,v) for i in ar[s] if self.edges[i] not in ((u,v),(v,u))]
            rows.append((rhs,INF,es,[1.]*len(es))); self.degrees.add((side,u,v))
        n_pairs = len(rows)
        for (i,sub),(_,coef) in sorted(proposed.items(), key=lambda item:-item[1][0])[:limit-n_pairs]:
            rows.append(self.cover_row(i,sub,coef)); self.covers.add((i,sub))
        add_rows(self.m,rows)
        return len(rows)-n_pairs, n_pairs

    def solve(self):
        ok(self.m.run()); info = self.m.getInfo(); sol = self.m.getSolution()
        if info.primal_solution_status == int(hs.SolutionStatus.kSolutionStatusFeasible) and sol.value_valid:
            xs = sol.col_value
            return xs[:self.nx], xs[self.nx:]
        return None

    def recommendations(self,x,y,free,rng):
        delta = np.asarray(y)-self.t0
        dec, inc = defaultdict(list), defaultdict(list)
        for i,parts in enumerate(self.parts):
            for k,js in parts.items():
                change = sum(x[j] - self.x0[j] for j in js)
                if change > 1e-6 and delta[i] > 1e-6:
                    inc[k].append((i,change))
                if change < -1e-6 and self.t0[i] > 0:
                    dec[k].append((i,-change))
        link = defaultdict(Counter)
        for k, retreat in dec.items():
            for i,w in retreat:
                for j,q in inc[k]:
                    link[i][j] += min(w,q)
        removable = [i for i,n in enumerate(self.t0) if n>self.low[i]]
        tail = lambda i:self.f0[i]+1-self.t0[i]
        drops=sorted(removable,key=lambda i:-self.price[i]*(max(0.,-delta[i])+
                        .25/(.2+tail(i)))*rng.uniform(.86,1.14))
        adds=sorted((i for i,d in enumerate(delta) if d>1e-6),
                    key=lambda i:-delta[i]*rng.uniform(.86,1.14))
        eligible=[i for i in range(len(y)) if self.high[i]>self.low[i]]
        if free==0 or free>=len(eligible):
            return drops, link, eligible
        keep = set(drops[:(free+1)//2]); order = []
        # Enable new/expanded edges that carry traffic displaced from a target edge.
        for i in drops[:(free+1)//2]:
            order.extend(link[i].most_common(1))
        for j,q in sorted(order,key=lambda p:-p[1]):
            if len(keep) >= max(1,4*free//5):
                break
            keep.add(j)
        for i in adds+drops:
            if len(keep)>=free:
                break
            keep.add(i)
        return drops, link, sorted(keep)



def step(ins, incumbent, current_cost, a, seed):
    rng = random.Random(seed)
    paths = route_pool(ins, incumbent, a.hubs, a.two, rng)
    feeders={}; base_paths=len(paths)
    if a.frontier:
        paths,feeders=feeder_frontier(ins,incumbent,paths,a.frontier,rng)
    frontier_added=len(paths)-base_paths
    pricing_info=None
    if a.pricing:
        from pricing import add_priced_paths
        paths,pricing_info=add_priced_paths(ins,incumbent,paths,C,rounds=a.pricing,limit=a.price_limit,
            drops=a.price_drops,spoke_limit=a.price_spokes,lp_iterations=a.lp_iterations,seed=seed)
    dual_info = None
    if getattr(a,'dual_steps',0):
        from dual_bounds import augment
        a.output.parent.mkdir(exist_ok=True,parents=True)
        cert=a.output.parent / (a.output.name+f'.dual-{seed}.npz')
        paths,dual_info=augment(a.instance,paths,a.dual_steps,a.dual_pools,seed,cert)
    m = Master(ins,paths,incumbent,a.radius,seed,a.lp_iterations)
    log = dict(seed=seed, paths=len(paths), edges=len(m.edges), initial_direct_cuts=len(m.covers),
               separated=[], lp_solves=[], lp_dive=[], cost_before=current_cost)
    if pricing_info is not None:
        log["pricing"]=pricing_info
    if dual_info is not None:
        log["dual_bounds"]=dual_info
    guide_x,guide_y = m.x0,m.t0
    for k in range(a.cut_rounds+1):
        sol = m.solve()
        log["lp_solves"].append(dict(status=m.m.modelStatusToString(m.m.getModelStatus()),
                                     iterations=m.m.getInfo().simplex_iteration_count))
        if sol is None:
            break
        guide_x,guide_y = sol
        if k==a.cut_rounds or not a.cuts:
            break
        cov,deg = m.cut_round(*sol,a.cuts)
        log["separated"].append(dict(edge_rows=cov, crossing_rows=deg))
        if not (cov or deg):
            break
    drops,links,free = m.recommendations(guide_x,guide_y,a.free,rng)
    proposals={}
    if a.frontier:
        drops,proposals,free=frontier_block(m,feeders,drops,free,a.free)
        log.update(frontier_paths=frontier_added,frontier_drops=list(feeders),frontier_width=a.frontier)
    best,bestcost,bestx = incumbent,current_cost,m.x0
    design = m.t0.copy()

    def accept(x):
        nonlocal best,bestcost,bestx
        candidate={p:q*C for p,q in zip(paths,x) if q>1e-11}
        if any(not math.isfinite(q) for q in x):
            raise ValueError("Solver returned nonfinite path flow")
        res=assess(ins,candidate)
        if res["feasible"] and math.isfinite(res["cost"]) and res["cost"]<bestcost-1e-6:
            best,bestcost,bestx = candidate,res["cost"],x
            return True
        if not res["feasible"]:
            log.setdefault("rejected_validation",[]).append(res["errors"][:2])
        return False

    # Primal LP search. These are fully integer trial designs, not rounded LP flows.
    # On a failed cancellation, allow one cheaper replacement trip suggested by the LP.
    for i in drops:
        if len(log["lp_dive"])>=a.dive:
            break
        replacement = next((j for j,q in links[i].most_common() if m.price[j] < m.price[i] and
                            design[j]<m.high[j]),None)
        bundles=[()] + [group for group in proposals.get(i,()) if group and
                       sum(m.price[j] for j in group) < m.price[i]]
        if replacement is not None:
            bundles.append((replacement,))
        for group in dict.fromkeys(bundles):
            if len(log["lp_dive"])>=a.dive:
                break
            if any(design[j]>=m.high[j] for j in group):
                continue
            target=design.copy(); target[i]-=1
            for j in group:
                target[j]+=1
            ok(m.m.changeColsBounds(len(target),m.yids,target,target))
            sol=m.solve(); better = sol is not None and accept(sol[0])
            log["lp_dive"].append(dict(drop=m.edges[i], add=(None if not group else
                m.edges[group[0]] if len(group)==1 else [m.edges[j] for j in group]),
                status=m.m.modelStatusToString(m.m.getModelStatus()), accepted=better))
            if better:
                design=target
                break

    ok(m.m.clearSolver()); lo=design.copy(); hi=design.copy()
    lo[free]=m.low[free]; hi[free]=m.high[free]
    ok(m.m.changeColsBounds(len(design),m.yids,lo,hi))
    if free:
        ok(m.m.changeColsIntegrality(len(free),m.yids[free],np.ones(len(free),dtype=np.uint8)))
    for key,val in (("solver","choose"),("simplex_iteration_limit",2147483647),
                     ("mip_max_nodes",a.nodes),("mip_rel_gap",1e-6)):
        ok(m.m.setOptionValue(key,val))
    start=np.r_[bestx,design]; ids=m.ids
    if a.trust_radius:
        n_aux=trust_region(m,design,lo,hi,free,a.trust_radius)
        start=np.r_[start,np.zeros(n_aux)]; ids=np.arange(len(start),dtype=np.int32)
        log.update(trust_radius=a.trust_radius,trust_auxiliaries=n_aux)
    ok(m.m.setSolution(len(ids),ids,start))
    sol=m.solve()
    if sol is not None and a.trust_radius:
        # Trim/ignore continuous auxiliary variables when reporting the actual MIP move.
        change=np.asarray(sol[1][:len(design)])-design
        log["trust_move_trips"]=int(round(np.abs(change).sum()))
    log.update(integer_edges=len(free),mip_status=m.m.modelStatusToString(m.m.getModelStatus()),
               mip_nodes=m.m.getInfo().mip_node_count,mip_accepted=sol is not None and accept(sol[0]),
               cost_after=bestcost)
    return best,bestcost,log


def export(ins, routes, original, output, cost, changed):
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent,suffix=".csv",delete=False) as f:
        tmp=Path(f.name)
    try:
        if changed:
            with tmp.open("w",newline="") as f:
                w=csv.writer(f); w.writerow(("src","dst","volume","path_nodes"))
                w.writerows((*od(p),q,list(p)) for p,q in routes.items())
        else:
            shutil.copyfile(original,tmp)
        res=evaluate(*ins,load_solution(tmp))
        if not res["feasible"] or not math.isfinite(res["cost"]) or abs(res["cost"]-cost)>1e-5:
            raise ValueError(f"Serialized solution failed recheck: {res}")
        os.link(tmp,output)
    finally:
        tmp.unlink()


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument("--instance",type=Path,required=True,help="instance directory")
    ap.add_argument("--input",type=Path,required=True,help="feasible project incumbent CSV")
    ap.add_argument("--output",type=Path,required=True,help="new candidate CSV")
    ap.add_argument("--seed",type=int,default=142); ap.add_argument("--steps",type=int,default=1)
    ap.add_argument("--nodes",type=int,default=5,help="B&B nodes per restricted MILP")
    ap.add_argument("--hubs",type=int,default=6,help="new one-transfer alternatives per OD")
    ap.add_argument("--two",type=int,default=2,help="new two-transfer alternatives per OD")
    ap.add_argument("--free",type=int,default=100,help="free truck-count variables per MILP; zero = all")
    ap.add_argument("--radius",type=int,default=2,help="max change per edge around its initial count per step")
    ap.add_argument("--cut-rounds",type=int,default=2,help="LP rounds with violated flow/crossing cuts")
    ap.add_argument("--cuts",type=int,default=384,help="max rows per separation round")
    ap.add_argument("--lp-iterations",type=int,default=12000,help="simplex cap per screening or dive LP")
    ap.add_argument("--dive",type=int,default=3,help="fixed-design LP cancellation/swap attempts per step")
    ap.add_argument("--frontier",type=int,default=0,help="target this many expensive occupied arcs for new bypasses (0: off)")
    ap.add_argument("--trust-radius",type=int,default=0,help="limit total +/- truck moves in the final MIP from the best dive design (0: off)")
    ap.add_argument("--pricing",type=int,default=0,help="paid-capacity routing LP + shortest-path pricing passes per step (0: off)")
    ap.add_argument("--price-limit",type=int,default=144,help="total priced paths per step")
    ap.add_argument("--price-drops",type=int,default=2,help="temporarily remove a truck on this many occupied edges (0-4)")
    ap.add_argument("--price-spokes",type=int,default=0,help="additional one-truck feeder arcs allowed by the routing LP")
    ap.add_argument("--dual-steps",type=int,default=0,help="add global Lagrangian detour columns from this many integer-checked price iterations")
    ap.add_argument("--dual-pools",type=int,default=4,help="take detours from the best multipliers per segment")
    ap.add_argument("--allow-large",action="store_true",help="permit global path model above 60 offices")
    a=ap.parse_args(argv)
    if min(a.steps,a.hubs,a.two,a.free,a.cuts,a.cut_rounds,a.dive,a.trust_radius,a.frontier)<0 or min(a.radius,a.nodes,a.lp_iterations)<1:
        ap.error("bad search budgets")
    if a.dual_steps<0 or a.dual_pools<1:ap.error("Invalid dual budget")
    if a.pricing<0 or a.price_limit<1 or a.price_spokes<0 or not 0<=a.price_drops<=4:
        ap.error("bad paid-capacity pricing budgets")
    if not 0<=a.seed<2147483647 or a.output.exists():
        ap.error("seed must be in [0,2147483647) and output must not exist")
    begun=time.monotonic(); ins=load_instance(a.instance)
    if len(ins[0])>60 and not a.allow_large:
        ap.error("global design is aimed at A/B; use --allow-large to opt into larger models")
    if any(k not in ins[2] for k,q in ins[1].items() if q>0):
        ap.error("this method needs a direct arc for each OD")
    rows=load_solution(a.input)
    if any(not math.isfinite(q) for _,_,_,q,_ in rows):
        raise ValueError("Nonfinite incumbent volume")
    check=evaluate(*ins,rows)
    if not check["feasible"] or not math.isfinite(check["cost"]):
        raise ValueError(f"Invalid incumbent: {check}")
    routes=Counter()
    for _,s,t,q,p in rows:
        if q>0:
            routes[tuple(p)]+=q
    start=cost=check["cost"]
    print(json.dumps(dict(arguments={k:str(v) if isinstance(v,Path) else v for k,v in vars(a).items()},
                          cost=start)),flush=True)
    for stepno in range(a.steps):
        t=time.monotonic()
        routes,cost,rec=step(ins,routes,cost,a,(a.seed+7919*stepno)%2147483647)
        rec.update(step=stepno,seconds=round(time.monotonic()-t,4)); print(json.dumps(rec),flush=True)
    export(ins,routes,a.input,a.output,cost,cost<start)
    print(json.dumps(dict(cost=cost,gain=start-cost,feasible=True,seconds=round(time.monotonic()-begun,4))),flush=True)


if __name__=="__main__":
    main()

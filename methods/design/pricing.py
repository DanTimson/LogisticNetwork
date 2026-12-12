"""Generate extra paths by LP dual pricing on one proposed integer truck design.

This is a routing surrogate for choosing columns, not a relaxation of the full
network design problem. All volumes, including diagnostic shortage, are in trucks.
"""

import heapq
import math
import random
import time
from collections import Counter, defaultdict

import highspy as hs


def arcs(path):
    return zip(path, path[1:])


def ok(status):
    if status == hs.HighsStatus.kError:
        raise RuntimeError("HiGHS rejected pricing LP")


def price_graph(instance, incumbent, capacity, drops, spoke_limit, seed):
    offices, _, prices = instance
    load, transit = Counter(), Counter()
    for path, q in incumbent.items():
        x = q / capacity
        for e in arcs(path):
            load[e] += x
        for h in path[1:-1]:
            transit[h] += x
    paid = {e:math.ceil(x - 1e-9) for e,x in load.items() if x > 1e-9}
    tail = {e:x-paid[e]+1 for e,x in load.items() if e in paid}
    rng = random.Random(seed)
    targets = sorted(sorted(paid), key=lambda e:-prices[e]/(.2+tail[e])*rng.uniform(.85,1.15))[:drops]
    # Offer at most `spoke_limit` absent legs that might replace a lost last truck.
    # Charge one full trip in this ranking, not one fractional averaged purchase.
    spokes = set()
    if spoke_limit:
        by_target = []
        for e in targets:
            a,b = e; options=[]; need=tail[e]
            for h,(fee,cap) in sorted(offices.items()):
                alt = (a,h), (h,b)
                if h in e or cap <= 0 or any(f not in prices for f in alt):
                    continue
                missing = tuple(f for f in alt if f not in paid)
                inv = sum(prices[f] for f in missing)
                if not missing or inv >= prices[e]:
                    continue
                blocked = sum(max(0., need-(paid[f]-load[f])) for f in alt if f in paid)
                blocked += max(0., need-(cap/capacity-transit[h]))
                score = inv + fee*capacity*need + .6*prices[e]*blocked/max(need,1e-8)
                options.append((score,missing))
            by_target.append(sorted(options))
        for rank in range(max(map(len,by_target), default=0)):
            for opts in by_target:
                if rank >= len(opts):
                    continue
                missing = opts[rank][1]
                if len(spokes.union(missing)) <= spoke_limit:
                    spokes.update(missing)
            if len(spokes) == spoke_limit:
                break
    return paid, targets, tail, sorted(spokes)


def shortest(source, adj, hub):
    # Charge handling upon DEPARTURE from a non-source, never at the final sink.
    # Strict improvement prevents zero-cost cycles in the predecessor tree.
    dist, prev = {source:0.}, {}
    heap = [(0.,source)]
    while heap:
        d,u=heapq.heappop(heap)
        if d != dist[u]:
            continue
        d += 0. if u == source else hub[u]
        for v,edge in adj[u]:
            nd = d + edge
            if nd < dist.get(v,math.inf):
                dist[v] = nd; prev[v] = u
                heapq.heappush(heap,(nd,v))
    return dist,prev


def add_priced_paths(instance, incumbent, base_paths, capacity, *, rounds, limit, drops,
                     spoke_limit, lp_iterations, seed):
    start = time.monotonic()
    offices,demand,prices = instance
    paid,targets,tail,spokes = price_graph(instance,incumbent,capacity,drops,spoke_limit,seed)
    # Dijkstra assumes nonnegative lengths. Never silently clamp a handling subsidy.
    if any(fee < 0 for fee,_ in offices.values()):
        raise ValueError("Paid-capacity pricing requires nonnegative handling fees")
    keys=sorted(k for k,q in demand.items() if q>0); hubs=sorted(offices); edges=sorted([*paid,*spokes])
    kd={k:i for i,k in enumerate(keys)}; hv={h:i+len(keys) for i,h in enumerate(hubs)}
    ec={e:i+len(keys)+len(hubs) for i,e in enumerate(edges)}
    toll={e:prices[e] for e in spokes}  # Linear surrogate per truckload on a capped, unpaid leg.
    ht={h:offices[h][0]*capacity for h in hubs}
    hi=[demand[k]/capacity for k in keys] + [offices[h][1]/capacity for h in hubs]
    hi.extend(paid.get(e,1) - (e in targets) for e in edges)
    lo=hi[:len(keys)] + [-hs.kHighsInf]*(len(hubs)+len(edges))
    m=hs.Highs()
    for k,v in (("output_flag",False),("threads",1),("parallel","off"),("solver","simplex"),
                ("simplex_iteration_limit",lp_iterations),("random_seed",seed)):
        ok(m.setOptionValue(k,v))
    ok(m.addRows(len(hi),lo,hi,0,[],[],[]))
    # Each +1 elastic restores exactly its one removed trip. A finite penalty directs
    # the LP to use a bypass without mixing these surrogate charges into MIP costs.
    penalty=[4*max(prices[e],max(ht.values(),default=0.),1.)/max(tail[e],.20) for e in targets]
    if targets:
        ok(m.addCols(len(targets),penalty,[0.]*len(targets),[1.]*len(targets),len(targets),
                     list(range(len(targets)+1)),[ec[e] for e in targets],[-1.]*len(targets)))

    def add_columns(paths):
        starts=[0]; rowids=[]; costs=[]
        for p in paths:
            path_edges=list(arcs(p)); k=p[0],p[-1]
            costs.append(sum(ht[h] for h in p[1:-1])+sum(toll.get(e,0.) for e in path_edges))
            rowids.append(kd[k]); rowids.extend(hv[h] for h in p[1:-1]); rowids.extend(ec[e] for e in path_edges)
            starts.append(len(rowids))
        if costs:
            ok(m.addCols(len(costs),costs,[0.]*len(costs),[hs.kHighsInf]*len(costs),len(rowids),
                         starts,rowids,[1.]*len(rowids)))

    base=[p for p in base_paths if all(e in ec for e in arcs(p))]
    add_columns(base); known=set(base); additions=[]
    by_source=defaultdict(list)
    for s,t in keys:
        by_source[s].append(t)
    info=dict(paid_edges=len(paid),spokes=spokes,targets=targets,shortage_penalties=penalty,
              initial_paths=len(base),passes=[])
    for it in range(rounds):
        tick=time.monotonic(); ok(m.run()); status=m.getModelStatus(); sol=m.getSolution()
        report=dict(status=m.modelStatusToString(status),iterations=m.getInfo().simplex_iteration_count,
                    solve_seconds=round(time.monotonic()-tick,4))
        info["passes"].append(report)
        if status != hs.HighsModelStatus.kOptimal or not sol.dual_valid:
            # e.g. an iteration limit or an input feasible only within checker tolerance.
            # Without an optimal dual we do not claim a negative reduced-cost column.
            break
        dy=sol.row_dual
        # For a minimization LP, a <= capacity row has a non-positive dual. Clamp
        # tiny positive numerical noise so Dijkstra never receives negative lengths.
        hub_len={h:ht[h]+max(0.,-dy[r]) for h,r in hv.items()}
        adj=defaultdict(list)
        for e,r in ec.items():
            adj[e[0]].append((e[1],toll.get(e,0.)+max(0.,-dy[r])))
        opts=[]
        for s,ends in by_source.items():
            dist,prev=shortest(s,adj,hub_len)
            for t in ends:
                pi=dy[kd[s,t]]; rc=dist.get(t,math.inf)-pi
                if rc >= -1e-7*max(1.,abs(pi)):
                    continue
                path=[t]
                while path[-1]!=s:
                    path.append(prev[path[-1]])
                p=tuple(reversed(path))
                if p not in known:
                    opts.append((rc*min(1.,demand[s,t]/capacity),rc,p))
        # Reserve slots for repricing after duals move, rather than taking them all on pass one.
        cap=math.ceil((limit-len(additions))/(rounds-it)); opts.sort()
        picked=[p for _,_,p in opts[:cap]]
        report.update(shortage_truckloads=sol.col_value[:len(targets)],
                      surrogate_cost=m.getInfo().objective_function_value,
                      negative_new=len(opts),added=len(picked),min_new_rc=min((rc for _,rc,_ in opts),default=None))
        if not picked:
            break
        additions.extend(picked); known.update(picked)
        if len(additions)>=limit or it+1==rounds:
            break
        add_columns(picked)
    info.update(added=len(additions),seconds=round(time.monotonic()-start,4))
    return base_paths+additions,info

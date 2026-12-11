"""Remove complete last trucks, then assign their loads to space in retained trucks."""
import argparse
import csv
import json
import math
import os
import random
import sys
import time
from collections import defaultdict
from pathlib import Path

import highspy as hs
import numpy as np
from scipy.sparse import coo_matrix

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "contest"))
from validator import evaluate, load_instance, load_solution

C = 50
TOL = 1e-8


def trucks(q):
    return math.ceil((q - TOL) / C)


def last(q):
    return q - C * (trucks(q) - 1)


def capacity_bound(demand, prices, capacity):
    # Using one fewer direct truck requires moving at least its last load
    # through a warehouse. Each further direct truck requires another C.
    direct = 0.0
    items = []
    for k, q in demand.items():
        n = trucks(q)
        if n == 0:
            continue
        c, r = prices[k], last(q)
        direct += n * c
        items.append((c / r, r))
        if n > 1:
            items.append((c / C, C * (n - 1)))
    savings = 0.0
    for rate, w in sorted(items, reverse=True):
        dq = min(w, capacity)
        savings += rate * dq
        capacity -= dq
        if capacity <= 0:
            break
    return max(0, direct - savings)


def assign(offices, demand, prices, factor, nchoices, seed):
    rng = random.Random(seed)
    cap = {h: c for h, (_, c) in offices.items()}
    fees = {h: f for h, (f, _) in offices.items()}
    rem = {k: last(q) for k, q in demand.items() if q > TOL}
    ranking = sorted(rem, key=lambda k: (-prices[k] / rem[k], k))
    # Only lower the last trip on these arcs. Other arcs keep their direct
    # shipments; thus LP rounding cannot invalidate the shared leg capacities.
    pool = []
    sum_cap = sum(cap.values())
    requested = 0.0
    for k in ranking:
        pool.append(k)
        requested += rem[k]
        if requested >= factor * sum_cap:
            break
    protected = set(rem).difference(pool)
    spare = {k: C - rem[k] for k in sorted(protected) if C - rem[k] > TOL}
    ei = {e: len(pool) + i for i, e in enumerate(spare)}
    hi = {h: len(pool) + len(spare) + i for i, h in enumerate(cap)}
    ub = [rem[k] for k in pool] + list(spare.values()) + list(cap.values())
    bounds = []
    rhs_indices = []
    objective = []
    cols = []
    for i, k in enumerate(pool):
        s, t = k
        alts = []
        for h in cap:
            if (s, h) not in spare or (h, t) not in spare:
                continue
            limit = min(spare[s, h], spare[h, t], rem[k], cap[h])
            if limit > TOL:
                alts.append((h, limit))
        if nchoices > 0 and len(alts) > nchoices:
            # Keep some large options and a representative sample of the rest
            # to avoid forcing most assignments onto the same few warehouses.
            rng.shuffle(alts)
            alts.sort(key=lambda x: -x[1])
            keep = nchoices // 2
            alts = alts[:keep] + rng.sample(alts[keep:], nchoices - keep)
        for h, limit in alts:
            cols.append((k, h))
            rhs_indices.extend((i, ei[s, h], ei[h, t], hi[h]))
            objective.append(fees[h] - prices[k] / rem[k])
            bounds.append(limit)
    parts = defaultdict(dict)
    stat = dict(pool=len(pool), path_columns=len(cols), partial=0, full_lp=0)
    if cols:
        n, m = len(cols), len(ub)
        A = coo_matrix((np.ones(n * 4), (rhs_indices, np.repeat(np.arange(n), 4))), shape=(m, n)).tocsc()
        model = hs.Highs()
        model.silent()
        for key, value in dict(threads=1, random_seed=seed, solver="simplex", primal_feasibility_tolerance=1e-8, dual_feasibility_tolerance=1e-8).items():
            if model.setOptionValue(key, value) != hs.HighsStatus.kOk:
                raise ValueError(f"Invalid option {key}={value}")
        if model.addRows(m, np.full(m, -np.inf), np.array(ub), 0, [], [], []) != hs.HighsStatus.kOk:
            raise ValueError("Invalid capacities")
        if model.addCols(n, np.array(objective), np.zeros(n), np.array(bounds), A.nnz, A.indptr, A.indices, A.data) != hs.HighsStatus.kOk:
            raise ValueError("Invalid assignment columns")
        model.run()
        if model.getModelStatus() != hs.HighsModelStatus.kOptimal:
            raise RuntimeError(model.modelStatusToString(model.getModelStatus()))
        stat['pivots'] = model.getInfo().simplex_iteration_count
        for (k, h), q in zip(cols, model.getSolution().col_value):
            if q > TOL:
                parts[k][h] = q
    flows = {k: {(k[0], k[1]): q} for k, q in demand.items() if q > TOL}
    for k, via in parts.items():
        filled = sum(via.values())
        if abs(rem[k] - filled) > 1e-7:
            stat['partial'] += 1
            continue
        stat['full_lp'] += 1
        direct = demand[k] - filled
        flows[k] = {k: direct} if direct > TOL else {}
        flows[k].update({(k[0], h, k[1]): q for h, q in via.items()})
    return flows, stat


def pack(offices, prices, flows, sweeps, seed):
    # LP left some direct legs unused and some shipments only fractionally
    # selected. Remove a whole last truck only if a reroute actually pays.
    rng = random.Random(seed)
    load = {e: 0.0 for e in prices}
    cap = {h: w for h, (_, w) in offices.items()}
    def move(p, q):
        for e in zip(p, p[1:]):
            load[e] += q
        for h in p[1:-1]:
            cap[h] -= q
    for part in flows.values():
        for p, q in part.items():
            move(p, q)
    gaps = {e: C * trucks(v) - v for e, v in load.items()}
    saved = 0.0
    moves = []
    for sweep in range(sweeps):
        keys = [k for k in flows if flows[k].get(k, 0) > TOL]
        # When loads change, recheck both the removable volume and the cost.
        keys.sort(key=lambda k: -prices[k] / last(load[k]) * (1 if sweep == 0 else rng.uniform(.9, 1.1)))
        changes = 0
        for k in keys:
            s, t = k
            q = last(load[k])
            if q > flows[k][k] + TOL:
                continue
            free = []
            offers = []
            for h in cap:
                if h == s or h == t or cap[h] <= TOL:
                    continue
                a, b = max(0.0, gaps[s, h]), max(0.0, gaps[h, t]); w = min(q, cap[h]); f = offices[h][0]
                v = min(w, a, b)
                if v > TOL:
                    free.append((f, -v, h))
                if v < w - TOL:
                    c1, c2 = prices[s, h], prices[h, t]
                    if a < b - TOL:
                        offers.append((h, min(w, b), c1))
                    if b < a - TOL:
                        offers.append((h, min(w, a), c2))
                    offers.append((h, w, c1 * (w > a + TOL) + c2 * (w > b + TOL)))
            total_free = sum(-neg for _, neg, _ in free)
            free.sort()
            def allocation(hpaid=None, vpaid=0.0):
                order = free if hpaid is None else sorted([item for item in free if item[2] != hpaid] + [(offices[hpaid][0], -vpaid, hpaid)])
                via = []
                left = q
                fee = 0.0
                for f, neg, h in order:
                    v = min(left, -neg)
                    via.append((h, v)); fee += f * v; left -= v
                    if left < TOL:
                        return fee, via
                return math.inf, None
            best, via = allocation() if total_free >= q - TOL else (math.inf, None)
            # With free space insufficient, allow one hub to buy a short feeder
            # trip (or both legs). Multiple free alternatives may still be used.
            if via is None:
                free_at = {h: -v for _, v, h in free}
                for h, w, cost in offers:
                    if cost >= min(best, prices[k]) or total_free + w - free_at.get(h, 0.0) < q - TOL:
                        continue
                    f, candidate = allocation(h, w)
                    if f + cost < best:
                        best, via = f + cost, candidate
            if best >= prices[k] - 1e-7 or not via:
                continue
            move(k, -q)
            flows[k][k] -= q
            if flows[k][k] <= TOL:
                del flows[k][k]
            gaps[k] = C * trucks(load[k]) - load[k]
            for h, v in via:
                path = (s, h, t)
                move(path, v); flows[k][path] = flows[k].get(path, 0.0) + v
                for e in ((s, h), (h, t)):
                    gaps[e] = C * trucks(load[e]) - load[e]
            saved += prices[k] - best
            changes += 1
        moves.append(changes)
        if changes == 0:
            break
    return moves, saved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--instance', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--pool-factor', type=float, default=1.04)
    parser.add_argument('--hubs', type=int, default=16, help='0 uses every eligible hub')
    parser.add_argument('--sweeps', type=int, default=2)
    parser.add_argument('--seed', type=int, default=42)
    args = parser.parse_args()
    if args.pool_factor <= 0 or args.hubs < 0 or args.sweeps < 0:
        parser.error('Invalid search budgets')
    if args.output.exists():
        parser.error('Output exists; choose a fresh path')
    start = time.monotonic()
    offices, demand, prices = load_instance(args.instance)
    capacity = sum(w for _, w in offices.values())
    flows, stats = assign(offices, demand, prices, args.pool_factor, args.hubs, args.seed)
    stats['lp_stage_seconds'] = round(time.monotonic()-start, 3)
    stats['moves'], stats['repair_gain'] = pack(offices, prices, flows, args.sweeps, args.seed)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    tmp = args.output.with_suffix('.partial.csv')
    with tmp.open('w', newline='') as f:
        w = csv.writer(f); w.writerow(['src','dst','volume','path_nodes'])
        for (s, t), parts in flows.items():
            for path, q in parts.items():
                w.writerow([s, t, f'{q:.10f}', list(path)])
    res = evaluate(offices, demand, prices, load_solution(tmp))
    if not res['feasible'] or not math.isfinite(res['cost']):
        raise ValueError(res['errors'][:3])
    os.replace(tmp, args.output)
    stats.update(capacity_cost_lb=capacity_bound(demand, prices, capacity), cost=res['cost'], elapsed=round(time.monotonic()-start,3))
    print(json.dumps(stats, sort_keys=True))


if __name__ == '__main__':
    main()

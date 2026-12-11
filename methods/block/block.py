#!/usr/bin/env python3
"""Independent restricted truck-count search with one continuous flow per selected origin."""

import argparse
import csv
import hashlib
import json
import math
import os
import random
import shutil
import sys
import tempfile
import time
from collections import Counter, defaultdict, deque
from pathlib import Path

sys.dont_write_bytecode = True
import highspy as hs
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "contest"))
from validator import VEHICLE_CAPACITY as C
from validator import evaluate, load_instance, load_solution

ROUND = 1e-7  # Cargo units, only to ignore floating-point noise, not the validator's tolerance
RADIUS = 2    # Per free edge, relative to the incumbent's count


def arcs(path):
    return zip(path, path[1:])


def trucks(q):
    return max(0, math.ceil((q - ROUND) / C))


def check_status(status):
    if status == hs.HighsStatus.kError:
        raise RuntimeError("HiGHS call failed")


def assess(instance, routes):
    return evaluate(*instance, ((i, p[0], p[-1], q, p) for i, (p, q) in enumerate(routes, 2)))


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def choose_groups(users, load, price, count, rng):
    """Find costly trips that the selected groups alone could remove."""
    groups = sorted({s for owner in users.values() for s in owner})
    count = min(count or len(groups), len(groups))
    priority, last = [], {}
    for e in sorted(users):
        n = trucks(load[e])
        if n == 0:
            continue
        last[e] = load[e] - C * (n - 1)
        owners = sorted(users[e], key=lambda s: (-users[e][s], s))[:count]
        total, need = 0.0, []
        for s in owners:
            need.append(s)
            total += users[e][s]
            if total >= last[e] - ROUND:
                score = price[e] / ((0.2 + last[e] / C) * (1 + 0.15 * (len(need) - 1)))
                priority.append((-score, e, need))
                break
    if not priority:
        # No edge can lose a truck with this few groups. Still allow repacking.
        return sorted(rng.sample(groups, count)), None
    priority.sort()
    _, lead, initial = priority[int(rng.random() ** 2 * min(12, len(priority)))]
    if len(groups) == count:
        return groups, lead
    selected = set(initial)
    while len(selected) < count:
        score = Counter()
        for e, tail in last.items():
            available = sum(q for s, q in users[e].items() if s in selected)
            need = tail - available
            if need <= ROUND:
                continue
            near = available > 0 or e[0] in lead or e[1] in lead
            reward = price[e] * (1.0 if near else 0.12) / (0.2 + tail / C)
            for s, q in users[e].items():
                if s not in selected:
                    score[s] += reward * min(1, q / need)
        # Vary neighboring groups without losing the coverage of the lead edge.
        selected.add(max((g for g in groups if g not in selected),
                         key=lambda g: (score[g] * rng.uniform(0.8, 1.2), -g)))
    return sorted(selected), lead


def bypasses(lead, vertices, price, load, remaining, offices):
    """Shortlist affordable two-leg bypasses for the lead truck, before LP screening."""
    if lead is None:
        return []
    a, b = lead
    q = load[lead] - C * (trucks(load[lead]) - 1)
    options = []
    for h in vertices:
        detour = (a, h), (h, b)
        if h in lead or remaining[h] <= ROUND or any(e not in price for e in detour):
            continue
        extra = tuple(e for e in detour if trucks(load.get(e, 0) + q) > trucks(load.get(e, 0)))
        cost = sum(price[e] for e in extra) + offices[h][0] * q
        cost += price[lead] * max(0, 1 - remaining[h] / q)
        options.append((cost, detour, extra))
    return sorted(options)[:3]


def candidate_edges(vertices, price, load, selected, detours):
    if len(vertices) <= 60:
        return sorted(price)
    # C: screen on the paid network, all departures from the selected origins,
    # and cheap inbound/outbound links. Do not generate full 150 x 150 x |S| flows.
    incoming, outgoing = defaultdict(list), defaultdict(list)
    kept = set(load)
    for e, c in price.items():
        a, b = e
        outgoing[a].append((c, e))
        incoming[b].append((c, e))
        if a in selected:
            kept.add(e)
    for lists in (incoming, outgoing):
        for links in lists.values():
            kept.update(e for c, e in sorted(links)[:6])
    for _, detour, _ in detours:
        kept.update(detour)
    return sorted(kept)


def build_model(vertices, offices, demand, price, users, load, selected, fixed, remaining,
                edges, seed):
    """Flow units here are truckloads. z[e] is a signed change of truck count."""
    groups = sorted(selected)
    balances = [(s, v) for s in groups for v in vertices if v != s]
    balance_id = {k: i for i, k in enumerate(balances)}
    hub_id = {v: len(balances) + i for i, v in enumerate(vertices)}
    arc_id = {e: len(balances) + len(vertices) + i for i, e in enumerate(edges)}
    b = [demand.get(k, 0) / C for k in balances]
    lower_rows = b + [-hs.kHighsInf] * (len(vertices) + len(edges))
    starts, indices, values = [0], [], []
    cost, lower, upper, start = [], [], [], []
    flow_keys = []
    for s in groups:
        for e in edges:
            a, v = e
            if v == s:
                continue  # An acyclic route from s never returns to s.
            q = users.get(e, {}).get(s, 0.0)
            if q <= 0 and ((a != s and remaining[a] <= ROUND) or
                           (remaining[v] <= ROUND and demand.get((s, v), 0.0) <= 0.0)):
                continue
            flow_keys.append((s, e))
            cost.append(0.0 if s == a else C * offices[a][0])
            lower.append(0.0)
            upper.append(hs.kHighsInf)
            start.append(q / C)
            indices.extend((balance_id[s, v], arc_id[e]))
            values.extend((1.0, 1.0))
            if a != s:
                indices.extend((balance_id[s, a], hub_id[a]))
                values.extend((-1.0, 1.0))
            starts.append(len(indices))
    z0 = len(start)
    lower_z = []
    capacity_rhs = []
    for e in edges:
        cur = trucks(load.get(e, 0.0))
        base = fixed.get(e, 0.0)
        lower_z.append(max(-RADIUS, trucks(base) - cur))
        capacity_rhs.append(max(0.0, cur - base / C))
        cost.append(price[e])
        start.append(0.0)
        indices.append(arc_id[e])
        values.append(-1.0)
        starts.append(len(indices))
    lower.extend(lower_z)
    upper.extend([RADIUS] * len(edges))
    upper_rows = b + [remaining[v] / C for v in vertices] + capacity_rhs

    m = hs.Highs()
    for name, value in (("output_flag", False), ("threads", 1), ("parallel", "off"),
                        ("random_seed", seed), ("solver", "simplex"),
                        ("simplex_iteration_limit", 20000)):
        check_status(m.setOptionValue(name, value))
    check_status(m.addRows(len(lower_rows), lower_rows, upper_rows, 0, [], [], []))
    check_status(m.addCols(len(start), cost, lower, upper, len(indices), starts, indices, values))
    return m, flow_keys, start, z0, lower_z


def choose_moves(edges, price, load, lead, detours, lower, relaxed, limit, rng):
    ids = {e: j for j, e in enumerate(edges)}
    drops, additions = [], []
    for j, e in enumerate(edges):
        if lower[j] < 0:
            tail = load[e] / C - (trucks(load[e]) - 1)
            # Integer cuts suggested by the relaxation, plus a bonus for cheap-to-clear tails.
            value = price[e] * (max(0.0, -relaxed[j]) + 0.25 / (0.2 + tail))
            drops.append((value * rng.uniform(0.90, 1.10), j))
        if relaxed[j] > 1e-7:
            additions.append((relaxed[j] * rng.uniform(0.90, 1.10), j))
    drops.sort(reverse=True)
    additions.sort(reverse=True)
    take = set()
    if lead is not None:
        take.add(ids[lead])
    for _, _, extra in detours:
        for e in extra:
            if len(take) < min(limit, 1 + limit // 5):
                take.add(ids[e])
    drop_limit = len(take) + math.ceil((limit - len(take)) * 0.55)
    for _, j in drops:
        if len(take) >= drop_limit:
            break
        take.add(j)
    for ranking in (additions, drops):
        for _, j in ranking:
            if len(take) >= limit:
                break
            take.add(j)
    return sorted(take)


def decompose(demand, groups, flow_keys, x):
    """Peel simple paths to sinks with unsatisfied demand. Any leftover cycles are discarded."""
    by_source = defaultdict(dict)
    for (s, e), v in zip(flow_keys, x):
        if v * C > 1e-9:
            by_source[s][e] = C * v
    routed = []
    for s in groups:
        residual = by_source[s]
        nexts = defaultdict(list)
        for a, b in residual:
            nexts[a].append(b)
        needs = {t: q for (o, t), q in demand.items() if o == s and q > 0}
        while any(q > 1e-9 for q in needs.values()):
            todo, prev, sink = deque([s]), {s: None}, None
            while todo and sink is None:
                a = todo.popleft()
                for b in nexts[a]:
                    if b in prev or residual[a, b] <= 1e-9:
                        continue
                    prev[b] = a
                    if needs.get(b, 0) > 1e-9:
                        sink = b
                        break
                    todo.append(b)
            if sink is None:
                break  # Only floating-point noise should remain. Validator checks every demand.
            path = [sink]
            while path[-1] != s:
                path.append(prev[path[-1]])
            path = tuple(reversed(path))
            q = min(needs[sink], min(residual[e] for e in arcs(path)))
            needs[sink] -= q
            for e in arcs(path):
                residual[e] -= q
            routed.append((path, q))
    return routed


def step(instance, routes, reverse, seed, count, limit, nodes):
    offices, demand, price = instance
    if reverse:
        demand = {(b, a): q for (a, b), q in demand.items()}
        price = {(b, a): p for (a, b), p in price.items()}
        paths = [(p[::-1], q) for p, q in routes]
    else:
        paths = routes
    vertices = sorted(offices)
    rng = random.Random(seed)
    users, load = defaultdict(Counter), Counter()
    for p, q in paths:
        for e in arcs(p):
            users[e][p[0]] += q
            load[e] += q
    groups, lead = choose_groups(users, load, price, count, rng)
    selected = set(groups)
    frozen = [(p, q) for p, q in paths if p[0] not in selected]
    fixed, via = Counter(), Counter()
    for p, q in frozen:
        for e in arcs(p):
            fixed[e] += q
        for v in p[1:-1]:
            via[v] += q
    remaining = {v: max(0.0, cap - via[v]) for v, (_, cap) in offices.items()}
    detours = bypasses(lead, vertices, price, load, remaining, offices)
    edges = candidate_edges(vertices, price, load, selected, detours)
    m, flow_keys, initial, z0, lower_z = build_model(vertices, offices, demand, price,
        users, load, selected, fixed, remaining, edges, seed)
    check_status(m.run())
    info = m.getInfo()
    lp = m.getSolution()
    feasible = int(hs.SolutionStatus.kSolutionStatusFeasible)
    relaxed = (lp.col_value[z0:] if lp.value_valid and info.primal_solution_status == feasible
               else [0.0] * len(edges))
    free = choose_moves(edges, price, load, lead, detours, lower_z, relaxed, limit, rng)
    record = dict(side="destination" if reverse else "source", groups=groups,
                  target=(lead[::-1] if reverse and lead else lead), lp_edges=len(edges),
                  flow_columns=z0, integer_columns=len(free), lp_iterations=info.simplex_iteration_count,
                  lp_status=m.modelStatusToString(m.getModelStatus()))
    # Discard the fractional solution, fix every other truck count, and warm-start at the seed CSV.
    check_status(m.clearSolver())
    lo, hi = np.zeros(len(edges)), np.zeros(len(edges))
    for j in free:
        lo[j], hi[j] = lower_z[j], RADIUS
    check_status(m.changeColsBounds(len(edges), np.arange(z0, z0 + len(edges), dtype=np.int32), lo, hi))
    if free:
        check_status(m.changeColsIntegrality(len(free), z0 + np.asarray(free, dtype=np.int32),
                                            np.ones(len(free), dtype=np.uint8)))
    for name, value in (("solver", "choose"), ("simplex_iteration_limit", 2147483647),
                        ("mip_max_nodes", nodes), ("mip_rel_gap", 1e-6)):
        check_status(m.setOptionValue(name, value))
    check_status(m.setSolution(len(initial), np.arange(len(initial), dtype=np.int32), initial))
    check_status(m.run())
    info, sol = m.getInfo(), m.getSolution()
    record.update(mip_status=m.modelStatusToString(m.getModelStatus()), mip_nodes=info.mip_node_count)
    if not sol.value_valid or info.primal_solution_status != feasible:
        return None, record
    candidate = frozen + decompose(demand, groups, flow_keys, sol.col_value[:z0])
    return ([(p[::-1], q) for p, q in candidate] if reverse else candidate), record


def publish(instance, routes, original, output, best_cost, changed):
    """Check the exact serialized file, then publish without overwriting an existing file."""
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".csv", delete=False) as f:
        temp = Path(f.name)
    try:
        if changed:
            with temp.open("w", newline="") as f:
                w = csv.writer(f, lineterminator="\n")
                w.writerow(("src", "dst", "volume", "path_nodes"))
                w.writerows((p[0], p[-1], q, list(p)) for p, q in routes)
        else:
            shutil.copyfile(original, temp)
        result = evaluate(*instance, load_solution(temp))
        if not result["feasible"] or abs(result["cost"] - best_cost) > 1e-5:
            raise ValueError(f"Serialized solution failed recheck: {result}")
        os.link(temp, output)
        return result["cost"]
    finally:
        temp.unlink()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--instance", type=Path, required=True, help="directory containing offices/reqs/distance_matrix CSVs")
    ap.add_argument("--input", type=Path, required=True, help="feasible CSV generated by the project")
    ap.add_argument("--output", type=Path, required=True, help="new candidate CSV (must not already exist)")
    ap.add_argument("--steps", type=int, default=4, help="LP + restricted MIP pairs (default 4)")
    ap.add_argument("--seed", type=int, default=107)
    ap.add_argument("--groups", type=int, default=4, help="max source/destination groups in a block; 0 = all")
    ap.add_argument("--moves", type=int, default=40, help="max integer truck-count columns per MIP")
    ap.add_argument("--nodes", type=int, default=5, help="branch-and-bound node budget per MIP")
    ap.add_argument("--side", choices=("alternating", "source", "destination"), default="alternating")
    a = ap.parse_args(argv)
    if min(a.moves, a.nodes) < 1 or min(a.steps, a.groups) < 0 or not 0 <= a.seed < 2147483647:
        ap.error("moves/nodes must be positive, steps/groups nonnegative, and seed in [0, 2147483647)")
    if a.output.exists():
        ap.error(f"output already exists: {a.output}")
    begun = time.monotonic()
    instance = load_instance(a.instance)
    rows = load_solution(a.input)
    start_check = evaluate(*instance, rows)
    if not start_check["feasible"] or not math.isfinite(start_check["cost"]):
        raise ValueError(f"Bad seed CSV: {start_check}")
    routes = [(tuple(p), q) for i, s, t, q, p in rows if q > 0]
    start = best = start_check["cost"]
    print(json.dumps(dict(instance=str(a.instance), input=str(a.input), sha256=file_hash(a.input),
                          start_cost=start, seed=a.seed, steps=a.steps, groups=a.groups,
                          moves=a.moves, nodes=a.nodes, side=a.side)), flush=True)
    for i in range(a.steps):
        t = time.monotonic()
        reverse = a.side == "destination" or (a.side == "alternating" and i % 2 == 1)
        seed = (a.seed + 104729 * i) % 2147483647
        trial, rec = step(instance, routes, reverse, seed, a.groups, a.moves, a.nodes)
        rec.update(step=i, seed=seed, accepted=False)
        if trial is not None:
            result = assess(instance, trial)
            if result["feasible"] and math.isfinite(result["cost"]):
                rec["trial_cost"] = result["cost"]
                if result["cost"] < best - 1e-6:
                    routes, best, rec["accepted"] = trial, result["cost"], True
            else:
                rec["validation_errors"] = result["errors"][:3]
        rec.update(best_cost=best, seconds=round(time.monotonic() - t, 4))
        print(json.dumps(rec), flush=True)
    cost = publish(instance, routes, a.input, a.output, best, best < start)
    print(json.dumps(dict(output=str(a.output), sha256=file_hash(a.output), feasible=True,
                          cost=cost, gain=start - cost, seconds=round(time.monotonic() - begun, 4))), flush=True)


if __name__ == "__main__":
    main()

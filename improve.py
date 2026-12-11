"""One joint rerouting step. All other requests keep their full routing."""

import math
import random
from collections import Counter
import highspy as hs
import numpy as np
from scipy.sparse import coo_matrix


def edges(path):
    return zip(path, path[1:])


def choose(routes, prices, step):
    rng = random.Random(4200 + step)
    keys = list(routes)
    rng.shuffle(keys)
    # Rotate through origins and destinations. Include competing users of
    # a shared edge when possible, then fill the block with nearby requests.
    nodes = sorted({s for s, t in keys})
    cycle = random.Random(42 + step // (2 * len(nodes)))
    cycle.shuffle(nodes)
    anchor = nodes[(step // 2) % len(nodes)]
    side = step % 2
    selected = [k for k in keys if k[side] == anchor]
    shared = Counter()
    for k in selected:
        for path, q in routes[k].items():
            for e in edges(path):
                shared[e] += prices[e] * q
    targets = set(e for e, _ in shared.most_common(12))
    related = [
        k
        for k in keys
        if k[side] != anchor and any(e in targets for p in routes[k] for e in edges(p))
    ]
    return list(dict.fromkeys(selected + related + keys))[:140]


def improve(instance, routes, step, *, selected=None, node_limit=1, direct_covers=False):
    offices, demand, prices = instance
    if selected is None:
        selected = choose(routes, prices, step)
    fixed, transit = Counter(), Counter()
    for k, parts in routes.items():
        if k in selected:
            continue
        for path, q in parts.items():
            for e in edges(path):
                fixed[e] += q
            for v in path[1:-1]:
                transit[v] += q
    remaining = {v: max(0, cap - transit[v]) for v, (_, cap) in offices.items()}
    spare = {
        e: max(0, 50 * math.ceil((fixed[e] - 1e-7) / 50) - fixed[e]) for e in prices
    }
    rng = random.Random(713 + step)
    paths = []
    for s, t in selected:
        q = min(50, demand[s, t])

        def weight(a, b):
            return prices[a, b] * (0.12 + max(0, 1 - spare[a, b] / q))

        hubs = [v for v in offices if v not in (s, t) and remaining[v] > 1e-7]
        ranked = sorted(
            hubs, key=lambda h: weight(s, h) + weight(h, t) + q * offices[h][0]
        )
        nearby = sorted(
            hubs, key=lambda h: prices[s, h] + prices[h, t] + q * offices[h][0]
        )
        choices = set(routes[s, t])
        choices.add((s, t))
        for h in ranked[:8] + nearby[:5] + rng.sample(hubs, min(3, len(hubs))):
            choices.add((s, h, t))
        first = sorted(hubs, key=lambda h: weight(s, h))[:7]
        last = sorted(hubs, key=lambda h: weight(h, t))[:7]
        pairs = sorted(
            (
                weight(s, a)
                + weight(a, b)
                + weight(b, t)
                + q * (offices[a][0] + offices[b][0]),
                a,
                b,
            )
            for a in first
            for b in last
            if a != b
        )
        choices.update((s, a, b, t) for _, a, b in pairs[:5])
        paths.extend(sorted(choices))
    arcs = sorted({e for p in paths for e in edges(p)})
    krow = {k: i for i, k in enumerate(selected)}
    hrow = {h: i + len(selected) for i, h in enumerate(offices)}
    offset = len(selected) + len(offices)
    erow = {e: offset + i for i, e in enumerate(arcs)}
    rows, cols, values = [], [], []

    def add(i, j, v):
        rows.append(i)
        cols.append(j)
        values.append(v)

    initial = []
    costs = []
    loads = Counter()
    for j, path in enumerate(paths):
        k = path[0], path[-1]
        q = routes[k].get(path, 0)
        initial.append(q)
        costs.append(sum(offices[h][0] for h in path[1:-1]))
        add(krow[k], j, 1)
        for h in path[1:-1]:
            add(hrow[h], j, 1)
        for e in edges(path):
            add(erow[e], j, 1)
            loads[e] += q
    for j, e in enumerate(arcs, len(paths)):
        add(erow[e], j, -50)
        initial.append(max(0, math.ceil((loads[e] - spare[e] - 1e-7) / 50)))
        costs.append(prices[e])
    rhs = (
        [demand[k] for k in selected]
        + list(remaining.values())
        + [spare[e] for e in arcs]
    )
    if direct_covers:
        # If d exceeds the outside traffic's spare seats, saving the last
        # direct truck requires moving its whole last load. This is a valid
        # lower convex bound on detour volume for integer extra-trip counts.
        edge_col = {e: len(paths) + i for i, e in enumerate(arcs)}
        for j, p in enumerate(paths):
            if len(p) != 2:
                continue
            d = demand[p]
            b = d - spare[p]
            count = math.ceil((b - 1e-8) / 50)
            if count > 0:
                tail = b - 50 * (count - 1)
                add(len(rhs), j, 1)
                add(len(rhs), edge_col[p], -tail)
                rhs.append(d - tail * count)
    lower = rhs[: len(selected)] + [-np.inf] * (len(rhs) - len(selected))
    mat = coo_matrix((values, (rows, cols)), shape=(len(rhs), len(costs))).tocsr()
    model = hs.Highs()

    def check(status):
        if status == hs.HighsStatus.kError:
            raise RuntimeError("HiGHS rejected model or solve")

    for key, value in dict(
        output_flag=False,
        threads=1,
        random_seed=42,
        mip_max_nodes=node_limit,
        mip_rel_gap=0.00001,
    ).items():
        check(model.setOptionValue(key, value))
    n = len(costs)
    check(model.addCols(n, costs, np.zeros(n), np.full(n, np.inf), 0, [], [], []))
    check(
        model.changeColsIntegrality(
            len(arcs), np.arange(len(paths), n), np.ones(len(arcs), dtype=np.uint8)
        )
    )
    check(
        model.addRows(len(rhs), lower, rhs, mat.nnz, mat.indptr, mat.indices, mat.data)
    )
    check(model.setSolution(n, np.arange(n), np.array(initial, dtype=float)))
    check(model.run())
    sol = model.getSolution()
    if not sol.value_valid:
        raise RuntimeError(model.modelStatusToString(model.getModelStatus()))
    candidate = routes.copy()
    for k in selected:
        candidate[k] = {}
    for path, q in zip(paths, sol.col_value):
        if q > 1e-8:
            candidate[path[0], path[-1]][path] = round(q, 10)
    return candidate

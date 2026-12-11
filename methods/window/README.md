# Feeder-centered request windows

This independent project variant uses the cut generation and truck-count screening code in `methods/design/design.py`. Both files are frozen and hashed for a run. It is not upstream GVNS. The code and this description are AI-assisted.

Each step picks an origin or destination. It scores potential shared feeder legs by grouping the last loads of direct requests that could reach that leg's opposite endpoint via one transfer. It charges for an entire newly required common trip and for the other leg of each candidate detour, then selects the most promising warehouses. It frees nearby requests, including cargo that currently occupies those warehouses. The estimate need not be feasible; it only selects a window. The actual MILP allows the incumbent, direct routes, and competing alternatives within the exact remaining capacities. It does not force any proposed change.

Every request outside the window keeps all of its paths. To reuse the ordinary integer truck model, for each candidate arc with fixed load `F` write `F = 50*m + b` with `0 <= b < 50`. The `m` trips are a fixed cost; `b` is carried by a locked direct LP column on the same arc. This represents only pre-existing outside cargo. When that OD is also free, the direct column has a lower bound `b` and its demand equality is increased by `b`; nothing else consumes this locked amount. This correctly prices `m + ceil((b + new_load)/50)` trips. Frozen transit is subtracted at each office. After the solve all locked amounts are removed and the unchanged outside **real** paths are restored. No artificial request is in the output, and only the unmodified official evaluator may accept a cheaper complete candidate.

Example from the root, with the project environment and a **fresh output**:

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 .venv/bin/python -B methods/window/window.py --instance contest/data/Synthetic/100_nodes_1 --input portfolios/hubwide/solutions/100_nodes_1.csv --output experiments/window-example/100_nodes_1.csv --seed 318 --steps 16 --size 180 --hubs 6 --target-hubs 2 --free 96 --nodes 1 --cuts 128
```

Steps, path and integer budgets, frozen parent, compiler/library versions, timings and seeds are recorded in the experiment plan and per-network receipt. `--free` controls LP-guided variables; a few corridor decisions may be included in addition. This is a restricted heuristic, not a proof of optimality. A four-office split-hub mechanics test with fixed outside routes reached the official feasible cost 1267. No contest gain is implied by that test.

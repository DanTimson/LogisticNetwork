# Restricted truck-count search for one network

`block.py` takes a **feasible project-generated solution** and creates a new CSV. It never writes to the input. It uses the official instance loader and validator, NumPy and HiGHS from the project venv. It does not import the baseline search or the authors' solver.

## Run (from the project root on Linux/WSL)

The following is a reproducible **example experiment**, not a measured corpus result. Use a fresh output directory. Save the input CSV, its generation history, the JSON lines, the code and the dependency versions.

```bash
mkdir -p experiments/block-trial
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
/usr/bin/time -v -o experiments/block-trial/time.txt .venv/bin/python methods/block/block.py \
  --instance contest/data/Synthetic/30_nodes_2 \
  --input experiments/round10/stage1/solutions/30_nodes_2.csv \
  --output experiments/block-trial/30_nodes_2.csv \
  --steps 4 --groups 4 --moves 40 --nodes 5 --seed 107 --side alternating \
  > experiments/block-trial/30_nodes_2.jsonl
.venv/bin/python contest/validator.py -i contest/data/Synthetic/30_nodes_2 \
  -s experiments/block-trial/30_nodes_2.csv --json
```

Replace `--input` with the archived incumbent for the stage being improved. `--output` must not exist, to avoid overwriting solutions. Existing log and time files are *not* protected by shell redirection. The output is reloaded and scored before publication. If no strict, validated improvement was found, it is an exact copy of `--input`. This CLI does not merge into other solution directories, resume the baseline, or submit anything.

Budget: `--steps` is the number of LP + restricted MILP pairs. A step has up to `--groups` source or destination groups (0 = all), at most `--moves` integer truck-count variables, and `--nodes` MIP branch-and-bound nodes. Source/destination windows alternate unless `--side source` or `--side destination` is specified. These defaults are 4, 4, 40, 5 and `alternating` respectively. The default seed is 107; step `i` uses `(seed + 104729*i) % 2147483647`, with `i` starting at zero. There is one HiGHS thread, no wall-clock stopping rule, a 20,000-iteration simplex cap for screening, and a MIP relative gap of `1e-6`. An MIP node includes its LP/cuts/heuristics so elapsed times can vary. For a first timing on a big B/C case, try `--steps 1 --groups 2 --moves 24 --nodes 1` before increasing budgets. In particular, do **not** use `--groups 0` by default on large networks. The full window has roughly one continuous flow column per admissible arc *per source*.

Validation and reproducibility: record `requirements.txt` (NumPy 2.3.5, highspy 1.12.0 in the supplied environment), Python/CPU info, `/usr/bin/time -v`, and the CLI above. JSON lines include input/output SHA-256 hashes, seed, side, chosen groups/target truck edge, flow and integer variable counts, solve statuses, accepted costs and elapsed time. Run the same command with the same input but a fresh output path to check the resulting hash. Floating-point/solver changes may affect a tree search. Do not select an unvalidated or unreproducible result.

## Model

1. On each occupied directed arc find the cargo that would have to move to cancel the **last** truck. Prefer expensive trucks with a small last load. Choose a lead arc only when users in `--groups` or fewer distinct origin groups could free that much flow; then pick additional groups covering other cancelable trips. This makes the cargo needed to change a discrete truck count movable, rather than freeing unrelated shipments. On a destination step reverse the arcs, costs, demands and incumbent paths first. This is equivalent because transit costs and capacities depend on the intermediate office, not the direction of travel.
2. Freeze every path outside these groups. Route each selected origin's cargo jointly by a continuous flow on arcs, with balance at every node other than the origin: inflow minus outflow equals the demand *ending* there. Thus outgoing volume at a non-origin node is exactly the group's transit, incurring its handling price and consuming its remaining capacity. This is a splittable-demand model. It permits arbitrary-length paths and exchanges of traffic between destinations of an origin without enumerating paths. In particular, a local change can free capacity for another reroute within the block.
3. With the incumbent capacity `C * T[e]` and a signed change `z[e]`, enforce `fixed[e] + sum(selected flows on e) <= C * (T[e] + z[e])`. Any truck paid by fixed traffic retains all its available space. Positive prices penalize added trips and reward reductions. `T+z` cannot fall below the fixed traffic's required trucks, and `-2 <= z <= 2`. The LP first treats all these changes as continuous. On A/B it considers all actual arcs. Above 60 offices it considers occupied arcs, all departures from active origins, the six cheapest inbound/outbound links per node, and short bypasses of the lead edge. Flows that would require transit at a node with no residual capacity are omitted unless the incumbent itself uses them.
4. Restrict changes to integer counts on at most `--moves` arcs; fix all other truck counts at the incumbent. Keep the lead edge, a few two-leg bypass edges that would need more capacity, LP-suggested additions, and edges promising savings (by LP reduction, trip price and last load). If the LP reaches its iteration cap with no primal feasible solution, selection falls back to the last-load heuristic and bypasses. Solve the resulting restricted integer model starting from the incumbent. Fixed truck capacity is an upper bound on the new load, not a requirement to keep using its trips. The evaluator will credit any such unused trips, even when the restricted objective did not.
5. Decompose each origin flow into simple origin-to-sink paths, removing any unused cycles. Restore the original direction. Keep it only if the official evaluator reports feasibility and the exact cost improves by more than `1e-6`. The optimizer uses the competition's unmodified `C=50` and a `1e-7`-volume rounding allowance to ignore floating-point noise in truck counts; it does not lower demands or intentionally overfill trucks to exploit checker tolerances.

The LP is an edge-design screen, not a bound for unrestricted global design. Fixing groups, truck counts and, on C, many arcs can preclude profitable moves. The method is **not** an optimality certificate.

## Why test on B?

A read-only count on the supplied round-1 snapshots (`experiments/round10/stage1/solutions`) illustrates the contrast. On `50_nodes_2`, 65 of 854 occupied arcs carry less than 12.5 units on the last truck, and 38 of 50 offices have less than one unit of transit capacity left. On `30_nodes_2` this is 3 of 373 arcs and 16 of 30 offices. A simple detour might not fit even when several trucks have spare space. Sharing whole origin/destination groups in the model can make space by redirecting other shipments. On tightly packed A networks (`10_nodes_1`: no such light last truck) the method may have less room. On C the global flow model is much larger and the truncated arc set can miss cheap detours. These are motivations, not claims about measured gains.

## Tiny smoke test

```bash
env PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  .venv/bin/python methods/block/smoke.py
```

The four-node synthetic test has an expensive directed trip and two paid two-leg bypasses. Each bypass hub can transfer only four of the trip's eight units. The expected validated cost is 55 instead of 143: the trip disappears only if the cargo is split. The test checks both orientations with one group free and with all groups free. It also checks that a zero-step run copies the input exactly. Files are created in a temporary directory under `methods/block/` and removed on exit. This is a mechanism test, not a timing or quality benchmark for the corpus.

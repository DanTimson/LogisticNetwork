# Global restricted path design

`design.py` improves a project-generated, feasible CSV for **one** A or B instance. Every OD participates. The restrictions are a finite set of paths, a per-edge truck-count radius and, optionally, a limit on the number of unfixed truck counts. It does not import the baseline search or the authors’ GVNS. It uses the project environment’s NumPy 2.3.5, highspy 1.12.0 and the unmodified course loader and evaluator.

## Run and record

Example small B pilot, from the project root (not a measured result):

```bash
mkdir -p experiments/design-example
export PYTHONDONTWRITEBYTECODE=1 PYTHONHASHSEED=0 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
/usr/bin/time -v -o experiments/design-example/time.txt .venv/bin/python -B methods/design/design.py \
    --instance contest/data/Synthetic/30_nodes_2 --input portfolios/study1/solutions/30_nodes_2.csv \
    --output experiments/design-example/30_nodes_2.csv --seed 142 --steps 1 --nodes 1 \
    --hubs 4 --two 1 --free 80 --radius 2 --cut-rounds 1 --cuts 256 --dive 2 --lp-iterations 12000 \
    > experiments/design-example/30_nodes_2.jsonl
.venv/bin/python -B contest/validator.py -i contest/data/Synthetic/30_nodes_2 -s experiments/design-example/30_nodes_2.csv --json
```

Choose a new directory so shell redirection does not overwrite previous measurements. The candidate CSV itself must not exist. Archive the input CSV and recipe, exact sources, CLI and versions with the output and timing. For e.g. Hungary or `20_nodes_7` one can try all truck counts free (`--free 0`) with `--hubs 5 --two 1 --nodes 3`, leaving every incumbent and direct path in the pool. These are experimental budgets, not expected gains. Restrict integers first for larger instances. Use the same input CSV and compare end-to-end times on the same host when testing alternatives.

Arguments for a study arm: method with input CSV, `--instance DIR --input FILE --output NEW_FILE`, plus any budgets below. The lab wrapper should pass input/output supplied by the runner, not include them in the repeated `args`. The solver prints one JSON line with arguments and initial cost, one per step (seed, candidate path/edge counts, separated row counts, LP status/iterations, cancellation attempts, MIP status/node count/acceptance, costs, seconds), then one with validated final cost, gain and seconds. `--steps 0` is a validation + byte-preserving copy. No export to the shared incumbent or external submission.

## Model

The path amount `x[k,p]` is measured in **truckloads** (`cargo / 50`). A request with cargo demand `D[k]` has normalized demand `d[k]=D[k]/50`. The integral `y[e]` counts trucks on a directed edge. The core constraints are:

* `sum_p x[k,p] = d[k]` for each OD, and `x >= 0` (splits allowed).
* `sum_{k,p using e} x[k,p] <= y[e]`.
* `sum_{k,p transiting h} x[k,p] <= W[h]/50`.

The objective is `sum_e price[e]*y[e] + 50*sum_{k,p,h transited} fee[h]*x[k,p]`. Constraints and objective count intermediate offices only, never endpoints. The final candidate is scored from its CSV paths, not from relaxed truck counts. The direct arc must exist for every positive demand, as it does in the contest corpus.

**Paths.** Start each step with all incumbent paths, plus direct service for every OD. For one-transfer detours combine two rankings: (1) leg prices adjusted for the unused capacity in paid trucks plus this OD’s incumbent share, with a penalty for scarce transit capacity; (2) distance/handling cost per unit. Both are lightly perturbed by the step seed. For two-transfer paths, rank the combinations of five promising first and last hubs, plus three-leg segments occurring in the incumbent. These scores choose columns, not objective coefficients: actual truck and handling costs are used in every solve. A missing column can rule out a real saving.

**Edge flow cuts.** On an edge `e`, choose a subset `S` of ODs, with total normalized demand `Q=sum_{k in S} d[k]`. Let `X` be their flow actually using `e`, summing *all* their path columns containing `e`. The constraints imply `X <= min(Q, y[e])`. If `Q=m+r`, `m=floor(Q)` and `0<r<1`, every integral `y` also satisfies

```
X <= m*(1-r) + r*y[e] .
```

Proof: for integer `y<=m`, the right side is at least `y`; for integer `y>=m+1` it is at least `Q`. For integer `Q` the basic bounds suffice. For `S={(s,t)}` on the direct edge `(s,t)`, only the direct path of that OD can use this edge (all paths are simple). In original cargo units, with `n=ceil(D/50)` and `R=D-50*(n-1)`, this is `D-x_direct >= R*(n-y[e])`. Competing shipments on this edge only tighten its shared capacity and do not invalidate the cut.

Every nontrivial direct singleton cut is installed up front. Later, on a fractional edge with `y=m+lambda`, use the aggregate OD flows `v[k]` on that edge. Besides testing singletons, search for groups with `m < sum d[k] < m+1` and `sum(v[k] - lambda*d[k]) > (1-lambda)*m`. Such a subset violates the inequality. The implementation uses two greedy orders (positive contribution per demand, and absolute contribution) rather than exhaustive knapsack separation. It ranks violated edge cuts by cargo violation in truckloads times trip price. Under the per-round cap it may miss useful cuts.

**Crossing cuts.** A set of offices with `Q_out` normalized demand destined outside that set needs at least `ceil(Q_out)` trucks crossing outward; similarly for incoming demand. Install all positive one-office rows and separate violated two-office sets. Internal OD demand between the two offices is subtracted; internal trucks do not count as crossings. At most `floor(cuts/8)` rows per round are spent on these pairs. These and the edge cuts preserve all integer-feasible designs under the original model (up to floating-point tolerances). The *path, radius and variable-fixing restrictions* change the search space; an LP/MIP result here is not a bound or certificate for the unrestricted problem.

**Primal search.** The LP suggests edges to shrink and edges to expand. Rank expensive edges with LP reductions and small last loads. Track which edges absorb LP flow from the **same OD** when a target edge loses flow. Before the MIP, try fixed integer truck designs: remove one target trip, optionally buy one cheaper replacement trip on a linked edge, and reoptimize *all* path flows via LP. Keep a design only if its decomposed path amounts pass the official evaluator and its actual cost improves by more than `1e-6`. These LPs may be infeasible, which is not an error. For the MIP, keep roughly half the free variables for candidate removals, include linked expansion edges, and fill remaining places with LP-suggested additions/removals. All other truck counts are fixed at the accepted design; unused capacity is still available to other traffic. Seed the MIP with the accepted path amounts and truck counts. The final output is reloaded and rechecked before it is linked under the requested name. If nothing beat the initial CSV, the output copies it exactly.

## Budgets, assumptions and limits

| Argument | Default | Scope |
|---|---:|---|
| `--steps` | 1 | Whole path/cut generation, LP moves and MIP passes. Each pass rebuilds around the best accepted solution. |
| `--seed` | 142 | Step `i` uses `(seed + 7919*i) % 2147483647`, with `i` starting at 0. |
| `--hubs`, `--two` | 6, 2 | Maximum additional one- and two-transfer choices per OD (apart from existing paths). |
| `--free` | 100 | Maximum number of unfixed integer truck counts in the MIP. Zero means all. |
| `--radius` | 2 | Max number of trucks above/below each edge’s incumbent count per step. |
| `--cut-rounds`, `--cuts` | 2, 384 | Separation rounds, and new rows per round. Direct-edge/one-office rows are always installed. |
| `--dive` | 3 | Fixed-design LP attempts, including infeasible ones and swap retries. |
| `--lp-iterations` | 12000 | Simplex iteration cap per screening or fixed-design LP. If no primal-feasible solution is available, retain the previous guide/incumbent; do not treat an interrupted LP as optimal. |
| `--nodes` | 5 | Branch-and-bound node budget per MIP. MIP uses a relative gap of `1e-6`. |

HiGHS uses one thread. These are deterministic **work counts**, not time limits: matrix assembly, root processing, presolve and each LP/MIP node can cost different amounts. For large B, start with one step and a small pool; measure wall time and peak RAM before scaling. By default the global model refuses more than 60 offices. `--allow-large` opts in and is not recommended as a default for C. The model uses `C=50` from the official evaluator. Its truck-roundoff tolerance is `1e-9` truckloads, smaller than the course’s volume slack. It does not relax demand to gain points. Snapshots, floating-point implementation and solver version can still affect witness paths and acceptance. A short work budget need not produce any improvement.

## Optional: cancel an expensive trip and pay for a short feeder

The default search still uses the original path and LP variable selection; **both options are off by default**. The first frozen design experiment reduced cost by 15.44% on `50_nodes_2`, 5.09% on `30_nodes_5`, and 4.11% on `30_nodes_2` from their respective run inputs. In `50_nodes_2` both screening passes hit the simplex iteration cap, yet the four LP truck-removal attempts and both MIP passes accepted improvements. These are historical results of the **original** method, not measurements of either new option. They motivate trying targeted integer moves that do not depend on a solved LP relaxation.

* `--frontier F` (default 0, off): pre-rank occupied edges by trip price divided by a measure of their last load. On the first `4*F`, estimate feasible bypasses `a->h->b` for a trip on `a->b`. Charge a full directed trip on each bypass leg lacking enough spare capacity; account for handling, free hub capacity, and how much user traffic can move without forming cycles. A small seeded ranking perturbation diversifies successive passes. For up to `F` promising target edges, take up to three bypass hubs each. For **every** incumbent shipment using that edge and not already visiting `h`, insert `h` in the path. Thus multiple ODs can switch edges together; this can add a longer route absent from the normal one-/two-transfer pool. The price is only a selection heuristic (other ODs compete for room); the solver still enforces the full shared capacity constraints.
* In restricted MIP mode, reserve up to about half the `--free` slots for these closures and linked replacement trips; use the existing LP guidance for the remainder. `--free 0` still makes every candidate edge with variable bounds integer/free. An LP cancellation attempt first tests the pure drop, then tests the shortlisted cheaper feeder bundles (one **or two** additional trips), using the existing `--dive` attempt budget shared with the original LP suggestions. A filled hub without any alternative can make the trial infeasible, and dropping a target is never forced in the final MIP. Frontier choices can displace useful original columns in the integer selection, so include a control.
* `--trust-radius K` (default 0, off): restrict the final MIP to `sum_e |y[e] - center[e]| <= K`. The center is the **integer truck design accepted by the LP dives**, or the input design if no dive improved it. A drop plus an added feeder consumes two units. No integer signs are needed: use `y-center` or `center-y` directly for one-sided bounds, and a continuous auxiliary bounded below by both expressions otherwise. This is the L1 analog on truck counts of the local branching neighborhood of Fischetti & Lodi, *Local branching*, Math. Programming 98 (2003), 23–47. Paths and handling are not given a move budget. This is a **search restriction, not a valid inequality for the original problem**. The existing per-edge `--radius` still applies independently. `--dive 0` centers the constraint at the input, without prior moves. Set a small positive `K` only to polish a strong incumbent: a large simultaneous redesign can require many more moves. In particular, do not infer that fewer than `K` moves were needed from the CSV alone: the log reports moves in the integer design; the checker may count fewer paid trucks if some capacities go unused.

Example same-start experiment (create a fresh output directory and time both arms; illustrative, no measured benefit from these settings claimed):

```bash
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 PYTHONHASHSEED=0
.venv/bin/python -B methods/design/design.py \
    --instance contest/data/Synthetic/50_nodes_2 --input portfolios/design1/solutions/50_nodes_2.csv \
    --output experiments/frontier-example/50_nodes_2.csv --seed 274 --steps 2 --nodes 3 \
    --hubs 5 --two 2 --free 120 --radius 2 --cut-rounds 1 --cuts 256 --dive 4 \
    --lp-iterations 12000 --frontier 12 --trust-radius 16
```

Control: same CLI, but set `--frontier 0 --trust-radius 0` and a different `--output`. To isolate the feeder columns vs the local branching constraint, run one option at a time with the same input and work budgets. For A with fewer edges consider `--free 0` and a multi-trip local ball (`--trust-radius 10` as a first test). Work budgets are not equal elapsed times. Added step fields when enabled: `frontier_paths` (new columns), `frontier_width`, `frontier_drops`, `trust_radius`, `trust_auxiliaries`, and `trust_move_trips` for a feasible MIP solution. `lp_dive[].add` is null, an edge, or a list of two edges for the new bundle trial.

## Optional: price routes on the paid graph

`--pricing R` runs up to `R` **additional continuous routing LPs per step**, after the normal path pool (and optional frontier columns) is built and before the design MILP. `R=0` is the default: the helper is not imported. For new frozen source trees, keep **`methods/design/pricing.py` beside `methods/design/design.py`** with the course validator and the pinned environment. No extra package: the pricing helper uses highspy plus the Python standard library.

1. Fix every occupied directed edge's capacity to its incumbent number of trucks. All unoccupied edges are forbidden in this pricing LP by default. Share capacities across all ODs and preserve intermediate-warehouse handling limits and demand equalities. Start with existing path columns that lie in the allowed graph.
2. With `--price-drops D` (default 2; 0–4) reduce capacity by exactly one truck on up to `D` costly occupied edges. Their ranking favors expensive small last loads with a seeded perturbation. Give just these rows an elastic shortage variable bounded by one truckload: the initial flows remain feasible for the diagnostic even when an actual cancellation is not. Charge a finite penalty per unit shortage; the log records the edges and penalties. With `D=0` there are no shortage variables. Optionally, `--price-spokes M` (default 0) allows up to `M` unoccupied directed edges to help bypass the targets. Select cheap missing legs of two-leg bypasses, accounting for an actual new trip, available paid capacity, and handling. In the **diagnostic LP only**, each optional leg has capacity one truck and a linear toll equal to its trip price per full truckload. It is not a free paid truck.
3. Solve the LP with the existing `--lp-iterations` simplex cap and one thread. Use duals only after an optimal solve with valid dual values; a truncated solve is not an LP-optimality certificate. The demand equality dual is `pi[k]`; edge and warehouse upper-bound duals are nonpositive. For pricing, directed edge length equals the optional arc toll minus its capacity dual. Charge handling minus the warehouse dual on departure from a node other than the source. Thus a route's reduced cost is the sum of its edge and **intermediate-node** lengths, less `pi[k]`. Lengths are nonnegative (the course has nonnegative handling fees). Only numerical dual sign noise is clipped. One Dijkstra run per origin gives a shortest simple route for every OD with that origin. Add only **new** columns with negative reduced cost beyond a small numerical tolerance. Select at most `--price-limit N` paths per step (default 144), split over the pricing passes and favoring negative cost times potential routed volume. Insert selected columns into the next pricing LP if another pass remains. Stop early if there are no such columns. One shortest route per OD per pass and the cap can miss useful routes; the generated columns need not improve the final integer solution.
4. Return only the new **path definitions** to `design.py`. The elastic variables, diagnostic linear costs, proposed cancellations and fixed capacities are not part of the final MIP. Its original integer truck-count cost, cuts, validation and strict-improvement filter are unchanged. The diagnostic objective and reduced costs are **not a bound** for the design problem. Added fields under `pricing` in step JSON: allowed edges/selected spokes and targets, full penalties, initial path count, total added paths and seconds; per pass: LP status, iterations, solve seconds, and for optimal solves elastic loads, surrogate cost, new column counts and minimum reduced cost.

Example trial on a strong archived incumbent (not benchmarked; choose a fresh `--output`):

```bash
env PYTHONHASHSEED=0 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
    .venv/bin/python -B methods/design/design.py --instance contest/data/Synthetic/30_nodes_2 \
    --input portfolios/design1/solutions/30_nodes_2.csv --output experiments/pricing-example/30_nodes_2.csv \
    --steps 2 --nodes 3 --free 120 --seed 274 --hubs 5 --two 2 --cut-rounds 1 --cuts 256 \
    --dive 2 --lp-iterations 12000 --pricing 2 --price-drops 2 --price-limit 96 --price-spokes 0
```

Control: same input/remaining budgets, fresh output, `--pricing 0`. Count total end-to-end time as well as added paths; pricing can spend all its budget and gain nothing. If even the first pricing LP is consistently nonoptimal, decrease the base pool or adjust the LP iteration budget (which also affects screening/dive LPs) instead of using unverified duals.

## Tiny tests

```bash
env PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
    .venv/bin/python -B methods/design/smoke.py
```

`smoke.py` checks the edge-cut formula against integer truck counts; it exercises separation of a violated two-OD cover with `Q=1.3` and `y=1.3`. A separate four-node fixture requires splitting eight units between two hubs with capacity four each. Both a full integer model and one free integer with LP moves give feasible cost 55 instead of 143. It also checks the unchanged CSV path. The opt-in fixture has two ODs sharing an expensive trip and forbids ordinary extra hub columns. Splicing allows both ODs to move via a new feeder. At a trust radius of one the validated cost stays 115; at a radius of two the swap is feasible and costs 37. A separate small model checks the two-sided absolute-value auxiliary. Finally, the pricing fixture has an expensive last trip and a paid four-leg detour through three hubs (absent from the regular candidate pool). The targeted pricing LP finds a negative reduced-cost column and removes 0.1 truckload of diagnostic shortage on reoptimization. With direct-only base columns the final MIP stays at 132 without pricing, and reaches a validated 47 with pricing. These tests establish mechanics only, not A/B performance. No authors’ solution or source code is used.

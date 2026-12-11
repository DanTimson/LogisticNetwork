# Last-truck rerouting from raw inputs

`reroute.cpp` is an independent, single-threaded C++17 heuristic. It reads only `offices.csv`, `reqs.csv` and `distance_matrix.csv`. It does not import, modify or require the pilot, the joint MILP, any incumbent CSV, a solver library, or the authors' GVNS. The seed and integer round count fully determine a run on the same build. There is no wall-clock cutoff.

## Build and run

From the project root (g++ and the standard C++17 library; Python is only needed for the official checker):

```bash
g++ -std=c++17 -O3 methods/reroute/reroute.cpp -o methods/reroute/reroute
mkdir -p methods/reroute/out
/usr/bin/time -v -o methods/reroute/out/50_nodes_2.time methods/reroute/reroute contest/data/Synthetic/50_nodes_2 methods/reroute/out/50_nodes_2.csv 42 2
.venv/bin/python contest/validator.py -i contest/data/Synthetic/50_nodes_2 -s methods/reroute/out/50_nodes_2.csv --json
/usr/bin/time -v -o methods/reroute/out/russia.time methods/reroute/reroute 'contest/data/Real_Graph/Europe Russia' 'methods/reroute/out/Europe Russia.csv' 42 2
.venv/bin/python contest/validator.py -i 'contest/data/Real_Graph/Europe Russia' -s 'methods/reroute/out/Europe Russia.csv' --json
```

Contract: `reroute INSTANCE_DIR OUT.csv SEED ROUNDS`. Make the output directory first. The solver overwrites `OUT.csv`; use a fresh path for each candidate. Success returns 0 and prints one JSON record with the direct, constructor and final costs. A nonnegative `ROUNDS` is the number of local sweeps **after** one compulsory constructor sweep. `0` runs only the constructor. Costs are not scores: always check the output CSV using the course validator. When comparing to another method, time the whole command, record peak RSS, allow both methods comparable compute, and retain the cheaper **validated** route, not necessarily this one.

## Moves

1. Start with all demands on their direct edge. Aggregate demands at each ordered pair. Use integer hundredths for volumes, and integer thousandths for trip/transfer prices. All 50 supplied inputs fit these precisions and have contiguous office IDs `0..n-1` and positive costs on the complete directed graph without self loops. The true objective is an integer in units of `1/100000`. Use 50 units per truck, not the generator's nominal size. No validator tolerance is used to get a free truck or to exceed hub capacity.
2. Sort used edges by the trip price divided by the volume on the last paid truck (`50` if full). Consider each edge in order. **Take exactly enough flow off its users to retire one truck.** Try users with cheap shortcuts first. Remove all chosen quantities before repacking, pool them by request, and try larger pooled quantities first. No replacement can use the target edge. Accept the whole transaction only if its exact total cost drops; otherwise undo all changes.
3. Repack a removed amount across one or more paths. Test direct and every one-hub path. If these do not give a cheap, full placement, also try each first hub with up to 8 possible final hubs from a dynamic shortlist (residual transit/leg capacity, trip price and scarcity). Split at a truck's free-seat count, hub limit or remaining demand. All paths are simple. A path is charged its exact additional tickets and transfer fees. **For ranking only**, also charge for tying up hub capacity, for long legs, and for using a direct edge whose own last truck would be valuable to retire. Thus zero-ticket paths are not interchangeable. The rank scale `lambda` is an estimate of the marginal savings per unit of transfer budget: sort the direct last trucks and full trucks by savings per unit and fill the *sum* of hub capacities, ignoring location and return legs.
4. Local sweeps perturb edge priorities by a deterministic uniform factor in `[0.84,1.16]` (SplitMix64). If ordinary repacking fails and the edge's perturbed priority is at least `0.5 * lambda`, try again with an option to **make room at a full hub**. An existing path through that hub can bypass it via the edge between its predecessor and successor. Evaluate releasing just the required amount, all the donor's volume, or the volume fitting on the shortcut's spare seats. Redirect the donor before installing the new path. This can temporarily increase cost, but it forms part of the outer all-or-nothing transaction. Estimated eviction costs use 1, 3, 6, 12, 25 and 50 cargo-unit bands refreshed every 256 target edges. Space creation is only used for one-hub replacements; two-hub replacements must already fit both hubs.
5. After each sweep, try shortcutting existing paths independently at exact savings. Multiple users per edge and multiple paths per request are allowed throughout. Candidate splits and hub-space repair are limited to 16 pieces/iterations per call. The heuristic weights, pruning constants and work limits are fixed in the source; they were chosen before B/C experiments, not fit to any known path assignment. There is no global optimality claim. One limitation is that no temporarily expensive group move survives to later sweeps. Cooperating truck openings that only pay off across multiple target edges can be missed.

## Why test different B/C cases?

Measured from this project's **frozen first-round** `experiments/round10/stage1/solutions` (read-only diagnostics, not inputs to the solver). ``Light'' means a last truck carries at most 10 cargo units; if an edge is full, its last truck carries 50. Multiple users means multiple positive path rows on that edge. Transit use is actual summed load divided by summed capacity, not the maximum over hubs.

| Network | Transit use | Truck fill | Light edges | With multiple users | Volume routed through >=2 hubs |
|---|---:|---:|---:|---:|---:|
| 30_nodes_2 | 86.64% | 91.22% | 1 | 1 | 322.75 |
| 50_nodes_2 | 92.68% | 69.13% | 45 | 43 | 97.88 |
| 100_nodes_1 | 99.97% | 54.97% | 385 | 255 | 5.55 |
| 150_nodes_3 | 100.00% (rounded) | 40.04% | 2651 | 1099 | 0 |
| Europe Russia | 69.33% | 91.05% | 42 | 40 | 533.31 |
| Texas_USA | 51.18% | 95.19% | 10 | 8 | 538.22 |

Recompute, for example:

```bash
.venv/bin/python methods/reroute/inspect_routes.py contest/data/Synthetic/50_nodes_2 experiments/round10/stage1/solutions/50_nodes_2.csv
```

**Hypotheses, not improvements claimed:** In synthetic C, moving *more* volume off its direct edge is often impossible; the question is which last trucks to retire per unit of scarce transit. Protect future high-value targets from absorbed traffic and try replacing low-value users of a full hub. In 50_nodes_2 or Europe Russia, a last truck usually has several users, so a change to just one request can give no saving. Joint removals and routes with two transfers can help. At a 95% truck fill, a focus only on very lightly loaded trucks may yield little; deliberate changes of network structure may also be necessary.

## Verification

The two fixtures under `tests/` are new, tiny numeric examples, not contest solutions. Commands from root after the build above:

```bash
methods/reroute/reroute methods/reroute/tests/two-hubs methods/reroute/out/two-hubs.csv 42 0
.venv/bin/python contest/validator.py -i methods/reroute/tests/two-hubs -s methods/reroute/out/two-hubs.csv --json
methods/reroute/reroute methods/reroute/tests/replace-transit methods/reroute/out/replace-transit.csv 42 1
.venv/bin/python contest/validator.py -i methods/reroute/tests/replace-transit -s methods/reroute/out/replace-transit.csv --json
methods/reroute/reroute contest/data/Synthetic/10_nodes_1 methods/reroute/out/10_nodes_1.csv 42 2
.venv/bin/python contest/validator.py -i contest/data/Synthetic/10_nodes_1 -s methods/reroute/out/10_nodes_1.csv --json
```

On g++ 13.3.0, libstdc++ (Ubuntu 24.04), Python 3.12.3, the official validator accepted all three. Two-hubs: split 2 of 52 units through **two** warehouses; 2300 direct -> 1304. Replace-transit: evict a 4-unit path from the only usable hub; 230 direct -> 190.4 after the constructor -> 130.4 after one sweep (1 repaired cut). 10_nodes_1: 334966.609 direct -> 297337.54214 constructor -> 296252.43679 final. Two runs produced the same CSV bytes, SHA-256 `42da0adc7e360a71051de024a95e93ca38a38c347b0e4fddb1cbb2c7d2f26f80`. The supplied first-round 10_nodes_1 cost is better (292188.21111); this is a mechanics test, not a portfolio win.

## Credit

AI assistance: this method, implementation, notes and synthetic checks were developed with OpenAI's API coding assistant. Contest corpus by V. Kovaleva and A. Ponomarenko, [Zenodo 10.5281/zenodo.20372456](https://doi.org/10.5281/zenodo.20372456), CC BY 4.0. Evaluation uses the unmodified course checker from the [course repository](https://github.com/aponom84/Network-Analysis-Course/tree/be9c47c29f69b51539fbfe42598a66ed055cbfb1/2027/optimal-logistic-network-contest). No GVNS implementation or published routes were used.

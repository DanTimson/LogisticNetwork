# Competing transfer hubs

`hubset.py` is a local optimizer for **project-generated** incumbent paths. Each step picks two, three or four hubs. It can split a bypass load across those hubs to save a truck that no single hub could retire. With more hubs the MILP has more choices, but takes more CPU and freezes more paths already passing through multiple selected hubs.

## Run and reproduce

From the project root, after normal setup. Pick a **new output path** for each experiment. Example timing command (not a measured B case):

```bash
mkdir -p experiments/hubset-trial
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
/usr/bin/time -v -o experiments/hubset-trial/50_nodes_2.time .venv/bin/python methods/hubset/hubset.py \
  --instance contest/data/Synthetic/50_nodes_2 --input experiments/round10/stage1/solutions/50_nodes_2.csv \
  --output experiments/hubset-trial/50_nodes_2.csv --seed 142 --steps 4 --edges 80 --nodes 1 --width 2 \
  > experiments/hubset-trial/50_nodes_2.jsonl
.venv/bin/python contest/validator.py -i contest/data/Synthetic/50_nodes_2 -s experiments/hubset-trial/50_nodes_2.csv --json
```

This is an incumbent **polishing** step, not a stand-alone constructor. For full from-raw reproduction, also retain and replay the exact method, seeds, budgets and source that generated `--input`. Record the CLI, code, environment versions, input/output hashes, runtime and peak RSS. The original `methods/star/star.py`, project runner and checkpoints are not changed.

`--width` defaults to 2; 3 and 4 are supported. Each step solves one restricted MILP; the defaults are 8 steps, 120 **additional non-incumbent bypass edges**, 1 search node, and seed 142. `--edges 0` considers every eligible bypass edge and is not recommended as a starting budget on large networks. The edge budget excludes every edge needed by the compressed incumbent. Compare by measured CPU/wall time, not just by step count. The MILP has one HiGHS thread and a relative gap tolerance of `1e-5`. There is no wall-clock cutoff. Step `i` (starting at 0) uses seed `(seed + 7919*i) % 2147483647`. Group selection rotates shuffled anchor hubs, usually adding peers with cheap round trips to the anchor (price multiplier sampled in `[.70,1.30]`). Every fourth step picks shuffled peers instead. A different solver/library/CPU may change ties or the amount of root search.

## Formulation

1. Let `H` be the group. Freeze paths with a target endpoint or with two or more interior target hubs. Count their full edge loads and subtract their transit from the capacity of each target. For every remaining path through exactly one target hub, remove that hub and assign the piece to the resulting shortcut `e=(a,b)`. For a path disjoint from `H`, choose just **one** of its edges by expected savings. This ownership makes it possible to recover simple paths without trying to move the same volume twice. A piece can still be split across multiple alternative paths.
2. Let `F[e]` be all flow on each edge after compression, including fixed paths. Let `A[e]` be just the sum of movable pieces assigned to `e`. The last truck on `e` carries `r = F[e] - 50*(ceil(F[e]/50)-1)`. To cancel `j` trucks, move **exactly** `0` for `j=0`, or `r + 50*(j-1)` otherwise. Moving more would use transit capacity without another truck saving. The permitted count is limited by `A[e]` and the group's remaining capacity. For ranking eligible edges, estimate the first saving after handling costs and the expected share of any new spoke trucks. Apply a seeded multiplier in `[.85,1.15]` to diversify the shortlist.
3. For each chosen edge, a binary variable `b` activates its first drop and an integer `z` selects further drops: `z <= (j_max-1)*b`. Continuous `x[e,h] >= 0` satisfy `sum_h x[e,h] = r*b + 50*z`. Their sum at each hub must fit its remaining transit limit. These variables pay `fee[h]*x[e,h]`; saved bypass trucks earn `price[e]*(b+z)`. Every `x[e,h]` uses an inbound spoke `(a,h)` and an outbound spoke `(h,b)`. All users of each directed spoke share its spare seats (after fixed traffic) and one integer count of added trucks at its actual price. **Spokes and candidate bypass edges cannot overlap:** one endpoint of a spoke is in `H`, whereas both endpoints of `e` are outside. Intermediate loads outside `H` do not change.
4. Construct a feasible MIP start by retaining the number of bypass trucks actually saved in the incumbent (`trucks(F) - trucks(F-old)`). Withdraw only the volume required for that count, allocated proportionally to the former volumes `old[e,h]`. This uses no more transit or spoke load at any target than the original. Include every edge with a positive count even if there are more than `--edges`. The shortlist adds new choices; it never replaces these mandatory ones. A small numerical tolerance (`1e-8`) only suppresses addition noise in volume/truck calculations; it does not lower demand or add warehouse capacity.
5. Reassign each aggregate `x[e,h]` to pieces that own `e`. Their compressed paths contain no target, so inserting any one selected `h` once gives a simple path. Validate the candidate with the unmodified official evaluator. Accept only if feasible and cheaper by more than `1e-6`. If a numerical readback fails, keep the incumbent. If no step improves, output an exact copy of `--input`. In either case re-read and validate the final output before publishing it. JSON lines report hubs, frozen target transit, model sizes, solve status, acceptance and incumbent cost.

This is a restricted neighborhood, not an optimality certificate: it freezes paths touching multiple targets, chooses just one segment per eligible piece, and only considers exactly the volumes that attain whole-truck savings. A more expensive temporary move can be needed to reach some global improvements.

## Tiny verification

```bash
env PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  .venv/bin/python methods/hubset/smoke.py
```

Measured with CPython 3.12.3, highspy 1.12.0, NumPy 2.3.5 and SciPy 1.17.0. All cases passed the official evaluator. These are mechanics tests, **not** corpus quality or timing results.

| Artificial case | Cost before | Cost after | What it checks |
|---|---:|---:|---|
| Two capacity-4 hubs | 143 | 55 | An 8-unit truck disappears only if both hubs take 4 |
| Two bypass edges | 210 | 151 | A single shared 140-cost spoke truck serves both; neither move pays individually |
| Compress two incumbent trucks | 1211 | 1208 | With 6 and 8 units of frozen transit, reduce the old 54-unit diversion to 53 and save both trucks |

The first case also runs the CLI twice and compares the output bytes; a separate zero-step run copies the input exactly. Test inputs are generated under a temporary directory in `methods/hubset/`, removed on exit.

## Attribution

This AI-assisted implementation extends the project's independent single-hub formulation in `methods/star/star.py`; it does not use or modify that file at runtime. The split-capacity smoke case is adapted from the project's `methods/block/smoke.py`. No authors' GVNS code or published solutions were used. Corpus and model by V. Kovaleva and A. Ponomarenko, [Zenodo 10.5281/zenodo.20372456](https://doi.org/10.5281/zenodo.20372456), CC BY 4.0. Validation uses the supplied [course validator](https://github.com/aponom84/Network-Analysis-Course/tree/be9c47c29f69b51539fbfe42598a66ed055cbfb1/2027/optimal-logistic-network-contest).

# Warm-start destroy and grouped-hub repair

This method takes a **validated project-generated incumbent CSV**, not just raw inputs. It does not rebuild a capped-length route encoding as `methods/shake` does. It operates directly on split path volumes and arbitrary-length simple paths (including non-centiunit solver flows). It intentionally changes a few feasible paths at a loss to make room at selected warehouses, then runs the existing joint-hub MILP on different nearby groups. The published output is never a worse working iterate.

## Run and snapshot

From the project root after `setup.sh`. Commands below are proposed trial settings, not measured contest-network results. Supply a fresh output and keep the original generator history.

```bash
mkdir -p experiments/iterhub-trial
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
/usr/bin/time -v -o experiments/iterhub-trial/50_nodes_2.time .venv/bin/python methods/iterhub/iterhub.py \
  --instance contest/data/Synthetic/50_nodes_2 --input experiments/round10/stage1/solutions/50_nodes_2.csv \
  --output experiments/iterhub-trial/50_nodes_2.csv --seed 91 --cycles 4 --steps 2 --edges 80 --nodes 1 \
  > experiments/iterhub-trial/50_nodes_2.jsonl
.venv/bin/python contest/validator.py -i contest/data/Synthetic/50_nodes_2 -s experiments/iterhub-trial/50_nodes_2.csv --json
```

Source dependency chain, retaining relative paths:

- `methods/iterhub/iterhub.py`
- `methods/hubset/hubset.py` (unmodified grouped-hub MILP)
- `contest/validator.py` (official reader and scorer)
- `requirements.txt` / project venv; smoke tested on CPython 3.12.3, highspy 1.12.0, SciPy 1.17.0, NumPy 2.3.5

Record the input hash and how to generate it from raw, the exact source snapshot, venv versions, CPU, CLI, timing and output hash. Although seeds and work limits are fixed, solver and machine differences can affect integer search. No network access or published routes are used.

## Budget

Defaults: `--seed 91 --cycles 4 --steps 2 --edges 80 --nodes 1 --width 0`. One cycle = one destroy plus `--steps` MILPs. `--cycles 0` returns the input unchanged; `--steps 0` evaluates only the destroy operation. Width `0` alternates pairs/triples within a cycle; use `--width 2` or `--width 3` for fixed width. `--edges` counts non-incumbent candidate bypass edges **in addition to** the compressed incumbent support (`0=all`); `--nodes` caps B&B tree nodes per MILP at one thread. Keep adaptive wall time out of the replay. On C try `--cycles 2 --steps 2 --edges 60 --nodes 1` before increasing budgets; even one root solve or a large mandatory support can be expensive. Compare methods by time and official validated cost.

## Move

1. Compute aggregate transit and edge loads on the current solution. Favor saturated hubs not recently targeted, with reproducible jitter. In alternating cycles also select a nearby occupied hub. For each piece crossing a selected hub, try shortcutting just that hub or a contiguous two-hub segment containing it. These replace two or three consecutive legs by the directed edge between the untouched endpoints. Other intermediate hubs, OD demand, and fractions summing to the original volume are preserved. Removing interior vertices cannot introduce a cycle. Consider the free seats on the shortcut as a split breakpoint. Rank by the extra truck/handling bill per unit of transit freed (initial snapshot of the current donor list, not a global cost guarantee).
2. Shortcut 3–8 pieces per selected hub at most across the group, aiming to release 8–22% of each target's transit. No immediate improvement is required. Validate the entire destroy result using the course evaluator before making it the working solution. Record it too if it already improves the independent global best. Validation honours the course checker; the method does not deliberately exceed caps or round demand to hundredths.
3. For each repair pick a 2–3 hub group, rotating the anchors and other hubs just released, neighboring hubs, or a hub from recent cycles. Prefer different groups within a cycle. Run the existing `hubset.hubset` method: compress paths with one interior group member, freeze multi-target / target-endpoint paths, and split eligible bypass loads across available group hubs with exact new truck counts on shared spokes. Keep the feasible repair only if it lowers the *current* bill by more than `1e-6`, but compare **every** valid result (including the destroy) against the best ever seen. Hubset uses the 50-unit truck and `1e-8` volume noise threshold. It does not restrict accepted input path length.
4. Keep a working solution and a separate best. A worse-but-valid working incumbent may survive to the next cycle, but restart at the best every three cycles or if the current cost exceeds the best by 0.5%. Destroy seed in zero-indexed cycle `c`: `seed + 104729*c`; repair seed for step `i`: `(seed+104729*c+7919*i) % 2147483647`. JSON lines record destruction volumes, repair groups, solver status, feasible/accepted flags, current cost and best cost. Re-read and evaluate the final CSV before atomically publishing it. If the run or readback yields no strict validated gain, use a revalidated, byte-for-byte copy of the input. Reject an already existing output path.

Destroying scarce transit can expose reassignment opportunities that one monotone fixed-group MILP cannot accept between successive group selections. The restricted move can also be too weak, or can accidentally reconstruct the original decision; a gain over the best existing portfolio is not guaranteed. Some long multi-target paths are frozen on a given repair step. There is no global optimality claim.

## Tiny mechanics test

```bash
env PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  .venv/bin/python methods/iterhub/smoke.py
```

The fixture is generated in a new temporary directory and removed on exit. On this seven-warehouse input (including 0.005 units on a split path), the supplied cost was 447.005. A non-improving but feasible destroy reached 474.4597399087879. Repairs reached 268.505. The official evaluator accepted all published outputs, and repeat search produced identical CSVs. No-repair and zero-cycle trials both returned the original bytes. An explicit missing-demand candidate was rejected instead of replacing the best. This is a mechanics test only; no corpus timing or quality claims are made here.

## Attribution

This is AI-assisted independent project code. It uses the project's original `methods/hubset/hubset.py` and the official validator. No authors' GVNS sources or results are used. Contest model and corpus: V. Kovaleva and A. Ponomarenko ([Zenodo 10.5281/zenodo.20372456](https://doi.org/10.5281/zenodo.20372456), CC BY 4.0); [course validator and rules](https://github.com/aponom84/Network-Analysis-Course/tree/be9c47c29f69b51539fbfe42598a66ed055cbfb1/2027/optimal-logistic-network-contest).

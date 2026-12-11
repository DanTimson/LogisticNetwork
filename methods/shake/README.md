# Seeded destroy-and-repair search

Independent C++17 variant for computing logistics routes from the three numeric corpus CSVs. The same seed and work budget reproduce a run on the same binary. A single thread runs the search. No existing solution CSV, external solver, published route, or GVNS source is read. No wall-clock stopping rule.

## Build and run

Snapshot **both** `methods/shake/shake.cpp` and `methods/reroute/reroute.cpp`, preserving their relative locations. The former includes the latter after renaming its CLI `main`; no edit to `reroute.cpp` is needed. The standard C++17 library and g++ suffice. For stronger protection from accidental changes, check the exact SHA-256 values for this version:

```
ba980d60fec6bdb1280f355f2f5b92a1e71dd3035c941041ddc1380c69cd5446  methods/shake/shake.cpp
13f870ad7158dfb4aaea112e61b1354c2c01e9f839c992f2cfb50db4f6ef4e85  methods/reroute/reroute.cpp
```

From the project root (example trial, not a measured result):

```bash
g++ -std=c++17 -O3 methods/shake/shake.cpp -o methods/shake/shake
mkdir -p methods/shake/out
/usr/bin/time -v -o methods/shake/out/150_nodes_3.time methods/shake/shake \
    contest/data/Synthetic/150_nodes_3 methods/shake/out/150_nodes_3-s131-b12.csv 131 12 \
    > methods/shake/out/150_nodes_3-s131-b12.jsonl
.venv/bin/python contest/validator.py -i contest/data/Synthetic/150_nodes_3 -s methods/shake/out/150_nodes_3-s131-b12.csv --json
```

`shake INSTANCE_DIR OUT.csv SEED BUDGET`. `BUDGET` counts perturbation/repair cycles. A startup sweep and one ordinary repair sweep run even at budget 0. Budget 12 is a candidate first C trial. Budget 40–80 is a possible follow-up **after** assessing gains per measured second; there are no C measurements for this variant at implementation time. The pre-existing `reroute131`/15-sweep run archived in `experiments/broad1` took 12.33 s elapsed on `150_nodes_3`, not a measurement of `shake`. Use a fresh `OUT.csv` (the executable will overwrite it and needs an existing parent directory). Store the executable or sources, compiler and command with any winning result. Keep the cheaper validated solution when comparing across methods.

## Algorithm and validation

- Start from direct flows. Vary the constructor's order of last-truck retirement by perturbing each price/last-load priority in `[.87,1.13]` and the marginal-transit ranking weight in `[.83,1.17]`. Both are driven by the seed. Then run one ordinary reroute sweep with possible transit replacement. The true prices and capacity limits never vary.
- At even cycle indices select up to `max(1,floor(n/22))` occupied hubs, biasing toward high utilization (squared utilization times a seeded factor). Evict about 23–49% of each selected hub's transit by replacing one hub hop with the path's bypass. Rank expensive evictions later but **do not require an immediate saving**.
- At odd cycle indices target an expensive last truck. Take its origin or destination (alternating) as a shared corridor endpoint; inspect other expensive last trucks there. Look for up to six direct OD tails to move through a common hub. Account for the cost of the new shared directed spoke **once** for their pooled volume, the other occupied or new spokes, handling charges, and the scarcity of hub space. If necessary evict lower-value transit up to an allowance of 42% of the current hub load. Apply the bundle even if it makes the route temporarily worse. Ranking estimates can be inaccurate when evictions change spoke loads, so the exact objective is recomputed after each perturbation.
- Run a genuine full reroute sweep (including trimming) after each perturbation. It independently optimizes last-truck cancellations with split flows and up to two intermediate hubs; see `../reroute/README.md`. It can choose new opportunities exposed by freed hub and spoke capacity. The current population is one feasible incumbent. Keep an entirely separate copy of the cheapest routes and their exact integer cost. Restart from that best every three cycles or if the current solution is more than 0.5% worse. The seed state continues across restarts. At termination restore and validate the best, not the last visited state.
- Validate the path map independently of the incremental change bookkeeping: route form, acyclicity, legal directed legs, exact OD demand, hub caps, direct and edge loads, and total cost. This happens after ruins, before recording a new best and after restoring or finishing. Use integer hundredths for quantities, integer thousandths for prices, and a 50-unit truck; the public corpus fits those values. No checker tolerance is used to lower demands or increase capacity. The final CSV **still needs the official validator**. The solver prints one JSON record with its exact cost, best cycle, number of uphill shakes and other diagnostics.
- Limitations: a fixed shortlist of hubs/OD tails, myopic estimates of the cost of displaced traffic, and a local repair step can all miss profitable changes. This is not a bound or a proof of optimality.

## Tiny mechanics test

`tests/shared-feeder/` is a new artificial five-warehouse network. Two tails from office 0 cost 100 each. Individually they cannot justify a 140-cost truck from 0 to hub 1. Together they fit on a single new truck and can use existing outbound spokes. There is 10 units of capacity at the hub. From the project root, after building and creating `out` as above:

```bash
methods/shake/shake methods/shake/tests/shared-feeder methods/shake/out/start.csv 11 0
methods/shake/shake methods/shake/tests/shared-feeder methods/shake/out/shaken.csv 11 8
.venv/bin/python contest/validator.py -i methods/shake/tests/shared-feeder -s methods/shake/out/shaken.csv --json
methods/shake/shake methods/shake/tests/shared-feeder methods/shake/out/replay.csv 11 8
cmp methods/shake/out/shaken.csv methods/shake/out/replay.csv
```

Measured with Ubuntu g++ 13.3.0 and CPython 3.12.3: startup cost 210; budget 8 cost 151 (150 vehicle + 1 transfer), feasible, first reached at cycle index 5. There were three uphill shakes and two restores; the cheaper route was preserved. Two runs produced byte-identical CSVs, SHA-256 `4d781cd805d2bb9f5bb20ca0287228f6865d9354834c93952651c465f2ad4493`. This is a mechanics test, not a corpus benchmark.

## Attribution

This AI-assisted implementation and fixture use the project's independent C++ reroute code. No authors' GVNS code or published solutions were used. Corpus/model: V. Kovaleva and A. Ponomarenko, [Zenodo 10.5281/zenodo.20372456](https://doi.org/10.5281/zenodo.20372456), CC BY 4.0. Validation uses the supplied [course validator](https://github.com/aponom84/Network-Analysis-Course/tree/be9c47c29f69b51539fbfe42598a66ed055cbfb1/2027/optimal-logistic-network-contest).

# Logistics network contest · first computational experiment

The archive contains an independent solver, 50 validated routes, a packed Python submission, the official per-instance scores, and intermediate scores. The measured total is 89.171/100. The strict qualification threshold is greater than 100.

## Reproduce from the input corpus

On Ubuntu/WSL with Git, curl, unzip, g++, Python and venv installed, unpack the archive and run from its directory:

```bash
git clone --filter=blob:none --sparse https://github.com/aponom84/Network-Analysis-Course course
git -C course sparse-checkout set 2027/optimal-logistic-network-contest
git -C course checkout be9c47c29f69b51539fbfe42598a66ed055cbfb1
contest=course/2027/optimal-logistic-network-contest
bash "$contest/fetch_data.sh"
python3 -m venv .venv
source .venv/bin/activate
python -m pip install numpy==2.3.5 scipy==1.17.0
bash reproduce.sh "$contest"
```

Measured with CPython 3.12.16, g++ 14.2.0, libstdc++ on x86-64 Linux, on a host reporting AMD EPYC 9V74. The C++ stage uses seed 42, at most 30 passes per neighborhood and an early stop when a pass makes no improvement. The MILP stage uses the SciPy/HiGHS defaults and a limit of 16 branch-and-bound nodes per selected instance. The environment and compiler affect reproduction, especially random shuffling and MILP tie breaking. Running the script regenerates the outputs in the archive directory.

## Algorithm

Start with direct transport. Split each request into its full truckloads and the remaining fraction. Visit pieces in descending order of direct trip price divided by piece volume. Move a piece onto its cheapest feasible direct or one-transfer path using the exact change in paid vehicles and reload cost. Revisit pieces in seeded shuffled order. The first ablation uses only this neighborhood.

Then remove all pieces of a request and construct a replacement. For each possible hub consider the maximum feasible quantity, the spare capacity of either leg, and the last truck boundary below the maximum. Repeatedly choose the lowest marginal cost per unit, updating residual truck and warehouse capacities. Keep only complete strict improvements. Quantities in this stage are integer hundredths, matching the public inputs.

For the ten synthetic 10-warehouse networks and Denmark, solve a restricted path MILP with integer vehicle counts and continuous shipments over all direct and one-transfer routes. The model enforces demand conservation and both edge and warehouse capacities. Validate each candidate with the official code and keep the cheaper feasible solution. Multi-transfer paths are outside this model, and no global optimality claim follows from solving it.

## Measurements

| Stage | Group A | Group B | Group C | Contest points |
|---|---:|---:|---:|---:|
| Fixed pieces | 0.89688 | 0.82054 | 0.89345 | 87.029 |
| Flexible splitting | 0.91998 | 0.84170 | 0.89723 | 88.630 |
| Small-network MILP | 0.93621 | 0.84170 | 0.89723 | 89.171 |

`scores.csv` contains official final scores and costs. `runs.csv` records heuristic costs, gaps relative to published lower bounds, and elapsed time including input and validation. `polish.log` records the additional solver calls and their elapsed times. The course scorer rounds each network ratio to five decimals before averaging. A node-limited HiGHS status in the log means the solve stopped with a budget; the program independently checks feasibility.

Group B has the largest measured deficit. A next experiment is to freeze routes outside a small neighborhood and jointly reoptimize shipments that use the same expensive edges, including alternatives with two transfers. This tests whether the improvement needs coordinated moves that are individually unprofitable. On group C each gain of 0.01 in a single network ratio is worth 0.04762 contest points, versus 0.01667 on B and 0.01449 on A. Score gains per compute-hour should guide larger runs.

## Sources

Course rules, scorer and official costs: https://github.com/aponom84/Network-Analysis-Course/tree/be9c47c29f69b51539fbfe42598a66ed055cbfb1/2027/optimal-logistic-network-contest

Corpus: https://doi.org/10.5281/zenodo.20372456

GVNS experiments (reference comparisons only): https://github.com/aponom84/Optimal-Logistic-Net/tree/c8c78eb6941378a1aabf27b5b0539581262eaa37/Results

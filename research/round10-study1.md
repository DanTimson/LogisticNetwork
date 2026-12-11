# Ten-round baseline and first method comparison

**Scope: two frozen results, not a live leaderboard.** The [ten-round archive](../experiments/round10/final/report.json) scored **93.91873**; the [study1 portfolio](../portfolios/study1/summary.json) scored **94.48563**, **5.51437 points short of 100**. The official local scorer accepted all 50 networks in each (`official.csv` in each directory). The qualification threshold is **strictly greater** than 100. No external submission or full from-raw portfolio replay is claimed here.

## Where the score changed

The score is `100 × mean(A mean, B mean, C mean)` using each network ratio rounded to five decimals. Costs below are in contest cost units. Cost sums show scale, **not** the objective used to rank entries. The last column is the unweighted mean of `100 × (cost / lower_bound − 1)` across the tier, not a proven gap to the optimum.

| Tier | Networks | Round 1 mean | Round 10 mean | Study1 mean | Sum of study1 winning costs | Study1 mean gap to LB |
|---|---:|---:|---:|---:|---:|---:|
| A | 23 | 0.95651 | 0.98233 | 0.98233 | 11,086,614 | 2.53% (range 0.55–4.69%) |
| B | 20 | 0.85868 | 0.91720 | 0.91720 | 69,959,529 | 14.95% (5.63–47.48%) |
| C | 7 | 0.89973 | 0.91803 | 0.93504 | 638,512,519 | No strong B&B bound listed |

**Round 1 → 10.** From 90.49756 points, 882 additional completed steps gained **3.42117**. Costs fell on 22/23 A, 20/20 B and 7/7 C (`10_nodes_4` tied). A gained 0.86052 points in 1,199.063 additional recorded worker-seconds (0.000718 points/s); B gained 1.95060 in 4,326.960 (0.000451 points/s); C gained 0.61005 in 1,742.481 (0.000350 points/s). Effect per second is retrospective, not a projection. See [tier summary](../experiments/round10/final/by_tier.csv) and [all 50 cost, score and time comparisons](../experiments/round10/final/by_network.csv).

**Round 10 → study1 portfolio.** Four arms ran 18 trials across six distinct networks. Taking the cheapest validated cost per network added **0.56690** points, **all on C**. The other 47 winners remained from round 10. The new winners below started from raw inputs, not from round-10 routes. Their listed times thus are **not** time spent improving the round-10 route. See [all winning costs, comparisons to GVNS, lower bounds and route hashes](../portfolios/study1/winners.csv).

| C network | Round 10 cost | Study1 winning cost | Method | Trial seconds | Added portfolio points |
|---|---:|---:|---|---:|---:|
| Europe Russia | 21,260,546.93 | 19,742,685.39 | reroute | 12.7765 | 0.36010 |
| 150_nodes_3 | 156,293,308.33 | 151,174,447.01 | reroute | 4.9128 | 0.14705 |
| 100_nodes_1 | 54,235,810.80 | 53,473,163.14 | residual | 23.8745 | 0.05976 |

## What the method comparison does and does not show

[`comparison.csv`](../experiments/study1/comparison.csv) and [its arm aggregates](../experiments/study1/comparison.json) use **unrounded** weighted point contributions. The 5 `star` (one hub at a time) and 4 `block` (restricted truck-count moves) trials start at the identical hashed **round-1**, not round-10, incumbent. For each trial, compare its cost to the historical last **completed** legacy step within that trial's time. No partial step is interpolated.

| Paired arm | Cases won/tied/lost vs historical prefix | Total trial s | Legacy completed s in those budgets | Unrounded point gains: trial / legacy |
|---|---|---:|---:|---:|
| star | 5 / 0 / 0 | 42.2254 | 27.803 | 0.20371 / 0.01680 |
| block | 2 / 0 / 2 | 121.2296 | 110.663 | 0.11922 / 0.17140 |

Star shows a short-budget advantage in this subset, but the legacy solver completed **zero** new steps in two of those five small budgets. Neither arm displaced a round-10 winner. The 5 raw `reroute` and 4 raw `residual` trials are **unpaired** with the round-1 starts; gains over all-direct transport cannot be credited as gains over legacy. All 18 trials together took 246.6883 summed per-job seconds, including losers. The `[study1 gain over round 10] / [sum of these trial seconds]` was 0.00230 points/s; a descriptive return on this selected batch, not a controlled speedup, and not a rate to extrapolate over all 50. One seed per arm, overlapping cases and selecting the best create selection effects.

**Timing scopes.** The supplied round 1's 402.681 step-seconds and earlier pilot are separate. Before WSL interruption 225 more steps survived (1,513.753 worker-s); dividing by two gives **~757 s of ideal elapsed search for saved work**, not measured wall time. Failed/unsaved work, idle time and peak RAM for that session are unknown. The final session (323→980 steps) recorded 5,754.751 worker-s. Its GNU time measured **31,766 s wall**, 5,742.82 user + 93.90 system CPU-s, and 171,832 KiB max RSS. Do not equate this unusually long wall interval to active solve time, infer the cause, or add it to the earlier estimate and call it a measured whole-run total. Study1’s `time.txt` records **214.47 s wall** for the two-worker trial driver and 209,480 KiB max RSS, excluding later portfolio building. GNU time max RSS is not a simultaneous sum of worker memory. Trial receipts time the method subprocess including startup and solution I/O but not the driver's post-return validation. Legacy step times omit outer startup, checkpoint and export. These are historical comparisons, not fresh equal-wall or peak-memory comparisons between algorithms.

## Remaining bottlenecks

1. **B is the largest aggregate deficit:** 2.76008 missing points relative to tier mean 1, versus 2.16529 on C and 0.58900 on A. `50_nodes_2` is the worst B: ratio **0.76933** (0.38445 missing points), cost 3,690,553.03 versus baseline 2,839,239.09; gap to the bound 47.48%. Study1 raw construction alone did not beat the legacy costs on its two tested B networks. Test joint rerouting of requests sharing expensive trucks on B, with one timing contract and common starts.
2. **C improvement is necessary and some networks have more leverage than any single B.** Largest deficits to ratio 1: `100_nodes_1` **0.51348 points**, `150_nodes_2` **0.49729**, `150_nodes_1` **0.43043**. The latter two had **no** study1 trial. `Europe Russia` already exceeds 1 (1.05910); this is not evidence that all C networks respond similarly. Across the 50 official references, even achieving **all** A and B lower bounds would put the total at only about **99.76357** with study1 C fixed. Conversely, holding current A/B fixed would require C > 1.10047. Test broad C coverage and complementary B improvements rather than extrapolating one standout result.
3. **A has less headroom.** A rates were good under the legacy search, but its mean is already 0.98233; its theoretical ceiling from `baseline / lower_bound` is about 1.00699. Select individual A gaps if cheap rather than treating absolute cargo-cost savings as contest points.

**Reproduction and authorship.** Hardware, pinned config, seeds, compiler and source hashes for study1 are in [config.json](../experiments/study1/config.json); use the [per-network recipes](../portfolios/study1/recipes.json) and corresponding run receipts, not an informal reconstruction. Recorded environment: i5-7300HQ under WSL2, two workers, single-thread BLAS settings, Python 3.12.3, HiGHS 1.12.0, g++ 13.3.0. Round 10 preserves `initial-tree.tar.gz` and full histories. These artifacts support replay; validation alone does not demonstrate the 0.5% reproduction criterion. Baseline provenance assumes the supplied pilot and first-round routes were produced by the project as documented. Study1 used project routes or raw course inputs, not published GVNS solutions. Credit the [GVNS and benchmark authors and official tools](gvns.md); report actual AI assistance and do not claim unaided authorship. Eligibility under individual-work rules is for the organizer to determine. This study does not report an equal-time run of upstream GVNS.

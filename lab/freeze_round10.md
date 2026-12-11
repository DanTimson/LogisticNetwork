# Freeze the ten-round baseline

After `run.sh` **and its `/usr/bin/time -v` wrapper** exit successfully, run from the project root on Ubuntu/WSL with Python 3.11+:

```bash
python3 lab/freeze_round10.py
```

This is a local export, **not** a solver run or a submission. It reads `work/` under the same exclusive, nonblocking flock as the runner. A leftover lock **file** is normal; a held lock stops the export. It does not repair or regenerate `work/`. It checks the source archive, official inputs and scorer, the saved first-round export, final history prefixes, step counts (A/B/C = 10/20/50; 980 total), finite monotone costs, step times, checkpoint rows and exported CSVs. It runs `python3 contest/score.py -s work/solutions --csv …` and checks 50 feasible statuses and the scorer's displayed cost and ratio against each full-precision export. Repacking the 50 CSVs must yield the existing `work/submission.py` byte-for-byte.

## Output

An archive is built in a temporary directory on the same filesystem and published as `experiments/round10/final/` with Linux `renameat2(RENAME_NOREPLACE)`. Existing output is never replaced. Re-running verifies the manifest and that today's `work/` is byte-identical; if either check fails, the tool exits without updating anything. The source `experiments/round10/initial-tree.tar.gz` and `stage1/` remain in place. `--root PATH` selects another copy of this project layout.

| Inside `final/` | What it records |
|---|---|
| `work/` | Complete final output: checkpoints, CSVs, packed program, original summary and lock file. |
| `initial-tree.tar.gz`, `first_round.csv` | Launch-time source, inputs, first-round states and starting comparison. `report.json` identifies the recorded initial commit and archive SHA-256. |
| `official.csv`, `score.txt` | Original per-network statuses, cent-rounded cost, 5-decimal score and official scorer output. |
| `by_network.csv`, `by_tier.csv` | First/final costs and scores or their tier aggregates, weighted point gain, additional search seconds, cost and point gain per additional search second. Network scores are rounded to five decimals **before** the tier means, as in the scorer. For one network, `point_gain = 100 × (final_score − first_score)/(3 × tier_size)`. |
| `report.json` | Official aggregate score `S`, points `100*S`, gain, tier means, counts, timing and replay status. Scoring a saved CSV is **not** regenerating it from source; `replay.sh` is a separate test. |
| `sessions/`, `machine.txt`, `setup.log` | Launch, run log, raw GNU time record and available prefix counts, plus the recorded WSL environment. |
| `sha256.json` | SHA-256 by relative path, excluding the manifest itself. Checks accidental changes; not an authenticated signature. |

## Timing and interruptions

The supplied first round's 98 steps are separate from the 882 additional steps. Per-network `additional_search_seconds` sums the new **completed** step durations from the checkpoint (0.001 s resolution) rather than subtracting two rounded summary totals. Across instances this is summed **worker time**, not wall time. Pilot generation, bookkeeping/export, and any interrupted unsaved work are not included.

A continuation `resumeN/` must contain `launch.json` with `initial_steps` and `prefix_steps.json` mapping all 50 names to their saved step counts at that restart. The tool attributes **saved** steps to the matching sessions from these counts. For an interrupted two-worker session, `recorded_step_worker_seconds / 2` estimates only the ideal elapsed search time for its saved work. Actual wall time and peak RSS during the crash are unknown. Only the **final uninterrupted WSL session** gets elapsed wall time and max RSS from a successful `time.txt`. GNU time's max RSS is not a measurement of the simultaneous aggregate memory of both workers. The old pilot and first-round timings belong to their original host, not this WSL command. Never sum these estimates with measured wall time and call the result a measured full-run elapsed time.

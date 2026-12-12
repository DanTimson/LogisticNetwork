# Fresh and resumed raw-data replay

From the same project root and its project Python (choose a new path for the first command):

```bash
.venv/bin/python -B lab/replay.py portfolios/NAME replays/NAME --workers 2
# Only after interruption, with the very same portfolio, selection and environment:
.venv/bin/python -B lab/replay.py portfolios/NAME replays/NAME --workers 2 --resume
```

The default still refuses an existing output, including an empty one. `--names 'Europe Russia' 100_nodes_1` makes a sample, not a full official replay; repeat the same ordered names on resume. The worker cap is two (`--workers 1` is available). Use `flock`-supporting local Linux/WSL storage. A run-wide writer lock is inherited by external solver commands to protect against starting a second controller while a prior child is alive. Foreground Ctrl-C stops active case subprocesses; do not delete the lock to resolve contention. A pilot/legacy run can also be interrupted externally. If a STOP file is present, inspect the cause first; remove `OUT/STOP` and/or `OUT/legacy/STOP` **only when ready to resume**. The baseline driver uses the latter marker to stop at checkpoints. The outer marker stops case advancement at stage boundaries; it is not a request to cancel a currently executing MILP.

## What the manifest binds

`manifest.json` binds the portfolio recipes, winners' cost table and expected point total by content hash, plus case names and order, worker count, all used numeric raw CSVs (all 50 if the pilot is needed), the legacy source archive, course checker/scorer, live replay/dispatcher, frozen source files and configs, and the controlled environment, interpreter, package/compiler versions and CPU model. Every completion marker contains its payload digest, the manifest digest, stage identity and output hashes. These are checks against accidental corruption and wrong inputs, not cryptographic signatures against a writer who can replace all files. Deliberate code/data/environment changes require a **fresh output directory**. In particular, changing `lab/run.py` during a live replay will fail the final integrity check: run a longstanding replay from a frozen tree/bundle rather than a live development checkout. Do not copy previous winner CSVs into the replay; they are neither needed nor read as seeds.

- Pilot: extract only seven declared code files from the original archive, never the seed routes stored in the archive. Run the normal pilot reproduction script, officially validate all 50 results and publish `pilot.done.json` with source and CSV hashes. If the pilot was interrupted before publication, regenerate it from raw (no partial pilot result is consumed). A matching completed pilot is reused.
- Legacy: resume the **regenerated** pilot's own per-network atomic `legacy/state/*.json` checkpoints at the unchanged targets. Check partial history/row feasibility, exact final target for every network (including zero-step rows), final state/cost consistency, STOP status and CSV feasibility. A mere zero process exit or partial summary is not success. Completed network receipts bind pilot input hash, target, final state and output. A failed/incomplete legacy run does not publish an overall replay score.
- Case stages: validate and hash every regenerated CSV before atomically publishing a receipt. Each stage binds the hash of its actual regenerated predecessor (or the raw-input hash), not the historic winning CSV hash. Skip sealed stages only after checking hashes. A stage without a receipt is unpublished and is regenerated, including an interrupted stage that already renamed its output CSV. No unrelated completed CSV is overwritten. Changed or corrupted sealed artifacts cause an error rather than silent recomputation. Output completion is two operations (atomic result rename, atomic receipt); recovery handles termination between them.
- Two independent case workers print a short completed-case count at most every 30 minutes while active; the pilot/legacy phases also report at that interval. Diagnostic stdout/stderr for individual commands stays in the corresponding `.log`. On validation/process failure fix the cause before trying `--resume`. Never alter a manifest/receipt to force a pass.

## Output

`results.json` lists actual costs, expected costs, per-case score and CSV hash/byte-match flag. `summary.json` reports `full`, `networks`, `byte_identical`, `points`/`expected_points` (100 × S), tier means, `relative_difference`, `within_tolerance`, `tolerance=0.005` and `manifest_sha256`. For samples, score, tier, discrepancy and tolerance verdict are null. A full replay calls the official `contest/score.py` and checks every status, blends the official rounded case scores equally by tier, and returns a nonzero exit if the full point total differs by more than **0.5% relative** from the submitted portfolio. It still records that failing score. A sealed `complete.json` binds the reports; resuming a complete run verifies them and preserves the same pass/fail return. A matching sample, a completed legacy solve, and a checked solution archive are **not** evidence that the full raw-data replay passed.

The focused test uses an isolated, generated three-network corpus, two-stage toy generation, and a simulated interruptible legacy driver; it never runs the real optimization workloads:

```bash
.venv/bin/python -B lab/test_replay.py
```

It checks fresh-directory protection and locking; interruption between output rename and stage receipt; exact resume scope; changed manifest/raw input/frozen copy/stage output/receipt rejection; full-vs-sample score reporting and 0.5% failure; and legacy STOP, partial history, continued solve and single pilot generation. The toy scores are test values, not competition results.

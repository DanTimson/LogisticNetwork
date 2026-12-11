"""Compare completed trial receipts to the archived baseline's completed steps.

Each <study>/<arm>/runs/<name>.json has name, method, seconds, cost and initial.
initial is a project-root-relative solution directory or null (all-direct start for
study1 raw-data methods). lab/run.py also records initial_sha256 and feasible.
Archive roots have state/<name>.json with cumulative [incumbent_cost, step_seconds]
histories; stage1/solutions identifies the common starting CSV by SHA-256.

CSV output: trial_* gains are relative to that trial's own initial solution. The
old_*_at_budget fields are populated ONLY for a common start within coverage;
old_*_at_budget means after the last COMPLETED old step, never an interpolation.
final_* always describes the full archived search AFTER stage1. Costs are cargo
cost units, positive gains save cost, points are unrounded contributions to
100*S (using full-population tier weights). Seconds are per-instance durations.
See the per-arm JSON summary for counts and gain rates on the paired subset.

These are historical, descriptive comparisons, not a timed head-to-head replay:
old step seconds (rounded to milliseconds) exclude outer setup/checkpoint/export;
new seconds include process startup, solution I/O and any in-solver validation but not
lab/run.py's post-return validation. A recorded incumbent is not available before
its step ends. Speed/rank claims need fresh runs under one timing contract.
"""

import argparse
import bisect
import csv
import hashlib
import json
import math
import sys
from collections import Counter
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "contest"))
from validator import evaluate, load_instance, load_solution


def load(path):
    with path.open(encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=None)
def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def positive(x, what):
    x = float(x)
    if not math.isfinite(x) or x <= 0:
        raise ValueError(f"Expected finite positive {what}: {x}")
    return x


def duration(x):
    x = float(x)
    if not math.isfinite(x) or x < 0:
        raise ValueError(f"Invalid seconds: {x}")
    return x


def state_file(archive, name):
    state = load(archive / "state" / (name + ".json"))
    cost = positive(state["cost"], "state cost")
    history = [(positive(c, "historical cost"), duration(t)) for c, t in state["history"]]
    if history and history[-1][0] != cost:
        raise ValueError(f"{archive}/{name}: last incumbent does not match checkpoint cost")
    if any(b[0] > a[0] for a, b in zip(history, history[1:])):
        raise ValueError(f"{archive}/{name}: incumbent cost increased")
    return cost, history


@lru_cache(maxsize=None)
def trajectory(stage1, final, name):
    first_cost, first = state_file(stage1, name)
    _, final_hist = state_file(final, name)
    if final_hist[:len(first)] != first:
        raise ValueError(f"{name}: final history is not a continuation of this first round")
    elapsed, costs = [0.0], [first_cost]
    for cost, sec in final_hist[len(first):]:
        if cost > costs[-1]:
            raise ValueError(f"{name}: non-monotone continuation")
        elapsed.append(elapsed[-1] + sec)
        costs.append(cost)
    return len(first), sum(t for _, t in first), elapsed, costs


@lru_cache(maxsize=None)
def initial_csv_cost(folder, csv_file):
    """Use the official evaluation when there is no linked validated input receipt."""
    offices, demand, prices = load_instance(folder)
    rows = (load_solution(csv_file) if csv_file is not None else
            ((0, s, t, q, (s, t)) for (s, t), q in demand.items()))
    res = evaluate(offices, demand, prices, rows)
    if not res["feasible"]:
        raise ValueError(f"Bad start for {folder.name}: {res['errors'][:3]}")
    return positive(res["cost"], "initial cost")


def identify_start(rec, stage1, first_cost, folder):
    name, directory = rec["name"], rec["initial"]
    signature = rec.get("initial_sha256")
    if directory is None:
        if signature is not None:
            raise ValueError(f"{name}: null initial directory but non-null initial_sha256")
        return "direct", "all_direct_cost", initial_csv_cost(folder, None), None
    if not isinstance(directory, str) or not directory:
        raise ValueError(f"{name}: expected initial solution directory or null")
    original = (ROOT / directory / (name + ".csv")).resolve()
    known = stage1 / "solutions" / (name + ".csv")
    if original.is_file():
        actual = sha(original)
        if signature is not None and actual != signature:
            raise ValueError(f"{original}: initial file no longer matches receipt SHA-256")
        signature = actual
    if known.is_file() and signature == sha(known):
        return "stage1", "stage1_sha256", first_cost, signature
    # Do not infer stage1 equivalence from price or basename. Other arms can supply
    # validated input costs, but we count only THIS invocation's runtime and gain.
    prior = original.parent.parent / "runs" / (name + ".json")
    if signature and prior.is_file():
        p = load(prior)
        if p.get("name") == name and p.get("sha256") == signature and p.get("feasible", True):
            return "other", "prior_receipt_sha256", positive(p["cost"], "initial cost"), signature
    if original.is_file():
        return "other", "initial_csv_evaluated", initial_csv_cost(folder, original), signature
    return "unknown", "initial_csv_unavailable", None, signature


def rate(value, seconds):
    return value / seconds if value is not None and seconds > 0 else None


def at_budget(kind, elapsed, seconds):
    if kind != "stage1":
        return "unmatched_" + kind, None
    if seconds > elapsed[-1] + 1e-9:
        return "censored_after_final", None
    # Tiny epsilon compensates summation of stored decimal milliseconds, not partial steps.
    return "paired", bisect.bisect_right(elapsed, seconds + 1e-9) - 1


def row(arm, rec, ref, tier_size, stage1, final, data):
    name = rec["name"]
    if rec.get("feasible", True) is not True:
        raise ValueError(f"{arm}/{name}: receipt is not a feasible run")
    c, t = positive(rec["cost"], "trial cost"), duration(rec["seconds"])
    nfirst, first_sec, elapsed, costs = trajectory(stage1, final, name)
    first, end, coverage = costs[0], costs[-1], elapsed[-1]
    kind, evidence, start, sig = identify_start(rec, stage1, first, data / ref["group"] / name)
    status, idx = at_budget(kind, elapsed, t)
    factor = positive(ref["baseline"], "reference baseline") * 100 / (3 * tier_size)
    trial_gain = None if start is None else start - c
    trial_points_gain = None if start is None else factor / c - factor / start
    old = None if idx is None else costs[idx]
    old_gain = None if old is None else first - old
    old_pgain = None if old is None else factor / old - factor / first
    return dict(arm=arm, method=rec["method"], name=name, tier=ref["tier"], status=status,
                within_recorded_coverage=t <= coverage + 1e-9, initial=rec["initial"], initial_kind=kind, initial_evidence=evidence,
                initial_sha256=sig, initial_cost=start, trial_cost=c, trial_seconds=t,
                trial_sha256=rec.get("sha256"), trial_gain=trial_gain, trial_gain_per_s=rate(trial_gain, t),
                trial_points=factor / c, trial_points_gain=trial_points_gain,
                trial_points_gain_per_s=rate(trial_points_gain, t),
                stage1_steps=nfirst, stage1_recorded_seconds=first_sec, stage1_cost=first,
                final_extra_steps=len(elapsed)-1, final_extra_seconds=coverage, final_cost=end,
                final_gain=first-end, final_gain_per_s=rate(first-end, coverage),
                final_points_gain=factor / end - factor / first,
                final_points_gain_per_s=rate(factor / end - factor / first, coverage),
                old_extra_steps_at_budget=idx,
                old_completed_s_at_budget=None if idx is None else elapsed[idx],
                old_cost_at_budget=old, old_gain_at_budget=old_gain,
                old_gain_per_completed_s=None if idx is None else rate(old_gain, elapsed[idx]),
                old_gain_per_budget_s=rate(old_gain, t), old_points_gain_at_budget=old_pgain,
                cost_saved_vs_old_at_budget=None if old is None else old-c,
                points_above_old_at_budget=None if old is None else factor / c - factor / old)


def summary(rows):
    out = {}
    for label in sorted({r["arm"] for r in rows}):
        all_rows = [r for r in rows if r["arm"] == label]
        paired = [r for r in all_rows if r["status"] == "paired"]
        known = [r for r in all_rows if r["initial_cost"] is not None]
        sec = sum(r["trial_seconds"] for r in paired)
        gain = sum(r["trial_points_gain"] for r in paired)
        old_gain = sum(r["old_points_gain_at_budget"] for r in paired)
        known_seconds = sum(r["trial_seconds"] for r in known)
        known_points = sum(r["trial_points_gain"] for r in known) if known else None
        done_seconds = sum(r["old_completed_s_at_budget"] for r in paired)
        out[label] = dict(rows=len(all_rows), status_counts=dict(Counter(r["status"] for r in all_rows)),
            known_start_rows=len(known), known_start_trial_seconds=known_seconds,
            trial_points_gain_from_own_starts=known_points, trial_points_gain_per_s=rate(known_points, known_seconds),
            paired_rows=len(paired), paired_trial_budget_seconds=sec, paired_old_completed_seconds=done_seconds,
            paired_trial_points_gain=gain if paired else None, paired_old_points_gain=old_gain if paired else None,
            paired_points_above_old=gain-old_gain if paired else None, paired_trial_points_gain_per_s=rate(gain, sec),
            paired_old_points_gain_per_budget_s=rate(old_gain, sec),
            paired_networks_won=sum(r["cost_saved_vs_old_at_budget"] > 1e-6 for r in paired),
            paired_networks_lost=sum(r["cost_saved_vs_old_at_budget"] < -1e-6 for r in paired))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--study", required=True, type=Path, help="directory containing <arm>/runs")
    ap.add_argument("--arm", action="append", help="repeat to restrict arms; default all with receipts")
    ap.add_argument("--stage1", type=Path, default=ROOT / "experiments/round10/stage1")
    ap.add_argument("--final", type=Path, default=ROOT / "experiments/round10/final")
    ap.add_argument("--reference", type=Path, default=ROOT / "contest/reference_values.csv", help="full reference table (not study subset)")
    ap.add_argument("--data", type=Path, default=ROOT / "contest/data")
    ap.add_argument("--output", type=Path, help="new per-network CSV, else stdout")
    ap.add_argument("--summary", type=Path, help="new per-arm JSON summary, else stderr")
    a = ap.parse_args()
    st, final = [(p.parent if p.name == "state" else p).resolve() for p in (a.stage1, a.final)]
    with a.reference.open(encoding="utf-8") as f:
        refs = {r["name"]: r for r in csv.DictReader(f)}
    sizes = Counter(r["tier"] for r in refs.values())
    labels = a.arm or sorted(p.name for p in a.study.iterdir() if (p / "runs").is_dir())
    if len(set(labels)) != len(labels):
        ap.error("duplicate --arm")
    rows = []
    for label in labels:
        paths = sorted((a.study / label / "runs").glob("*.json"))
        if a.arm and not paths:
            ap.error(f"arm has no receipts: {label}")
        for path in paths:
            rec = load(path)
            if rec["name"] != path.stem or rec["name"] not in refs:
                raise ValueError(f"{path}: missing/mismatched network name")
            ref = refs[rec["name"]]
            rows.append(row(label, rec, ref, sizes[ref["tier"]], st, final, a.data))
    if not rows:
        ap.error("no completed trial receipts")
    desc = {"comparison": "Historical completed steps only; timing scopes differ. Not a fresh equal-time replay.",
            "points": "Unrounded contributions to 100*S. Partial sums by arm, not a merged portfolio score.",
            "stage1": str(st), "final": str(final), "study": str(a.study.resolve()), "arms": summary(rows)}
    for file in (a.output, a.summary):
        if file and file.exists():
            ap.error(f"refusing to overwrite {file}")
    if a.output and a.summary and a.output.resolve() == a.summary.resolve():
        ap.error("CSV and JSON destinations must differ")
    f = a.output.open("x", newline="", encoding="utf-8") if a.output else sys.stdout
    try:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    finally:
        if a.output:
            f.close()
    text = json.dumps(desc, indent=2, allow_nan=False) + "\n"
    if a.summary:
        with a.summary.open("x", encoding="utf-8") as report:
            report.write(text)
    else:
        sys.stderr.write(text)


if __name__ == "__main__":
    main()

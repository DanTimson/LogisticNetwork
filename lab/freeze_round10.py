#!/usr/bin/env python3
"""Validate and atomically freeze the completed ten-round baseline on Ubuntu/WSL."""
import argparse
import csv
import ctypes
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile


PER_ROUND = {"A": 1, "B": 2, "C": 5}
SIZES = {"A": 23, "B": 20, "C": 7}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load_json(path):
    return json.loads(path.read_bytes())


def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def indexed(path):
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    by_name = {r["name"]: r for r in rows}
    require(len(rows) == len(by_name), f"duplicate name in {path}")
    return by_name


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def tree_hashes(path, exclude=None):
    return {f.relative_to(path).as_posix(): sha(f) for f in sorted(path.rglob("*"))
            if f.is_file() and f != exclude}


def check_source(root, exp, refs):
    # Match the saved first round and the inputs to the official rescore against
    # the original git archive without extracting it or following tar paths.
    paths = {k: root / k for k in ("first_round.csv", "contest/score.py", "contest/validator.py",
                                     "contest/pack_submission.py", "contest/reference_values.csv")}
    for r in refs.values():
        for source in ("distance_matrix.csv", "offices.csv", "reqs.csv"):
            path = Path("contest/data") / r["group"] / r["name"] / source
            paths[path.as_posix()] = root / path
    stage = exp / "stage1"
    for f in stage.rglob("*"):
        if f.is_file():
            paths["work/" + f.relative_to(stage).as_posix()] = f
    with tarfile.open(exp / "initial-tree.tar.gz", "r|gz") as archive:
        for member in archive:
            if member.name in paths:
                require(member.isfile(), f"non-file in initial archive: {member.name}")
                file = paths.pop(member.name)
                require(archive.extractfile(member).read() == file.read_bytes(), f"differs from initial archive: {file}")
    require(not paths, f"initial archive missing: {sorted(paths)}")
    require((stage / "summary.csv").read_bytes() == (root / "first_round.csv").read_bytes(),
            "stage1/summary.csv differs from first_round.csv")


def check_snapshot(folder, refs, rounds):
    summary = indexed(folder / "summary.csv")
    require(summary.keys() == refs.keys(), f"wrong network names: {folder}/summary.csv")
    for dirname, ext in (("state", ".json"), ("solutions", ".csv")):
        require({f.name for f in (folder / dirname).glob("*" + ext)} == {n + ext for n in refs},
                f"wrong {dirname} files: {folder}")
    histories = {}
    for name, ref in refs.items():
        label = f"{folder.name}/{name}"
        row = summary[name]
        state = load_json(folder / "state" / (name + ".json"))
        history = state["history"]
        tier = ref["tier"]
        require(row["tier"] == tier and len(history) == int(row["steps"]) == rounds * PER_ROUND[tier],
                f"wrong tier or step count: {label}")
        previous = math.inf
        for cost, seconds in history:
            require(0 < cost <= previous and math.isfinite(cost) and math.isfinite(seconds) and seconds >= 0,
                    f"invalid or increasing history: {label}")
            previous = cost
        value = float(row["cost"])
        require(previous == state["cost"] and abs(value - previous) <= 1e-6,
                f"checkpoint/history/export cost mismatch: {label}")
        require(abs(sum(s for _, s in history) - float(row["search_seconds"])) <= 0.005001,
                f"history/export duration mismatch: {label}")
        require(math.isclose(float(row["ratio"]), float(ref["baseline"]) / value, rel_tol=1e-12),
                f"reference/summary ratio mismatch: {label}")
        with (folder / "solutions" / (name + ".csv")).open(newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            require(next(reader) == ["src", "dst", "volume", "path_nodes"], f"wrong CSV header: {label}")
            for _, src, dst, volume, nodes in state["rows"]:
                require(next(reader, None) == [str(src), str(dst), str(volume), str(nodes)],
                        f"checkpoint rows differ from exported routes: {label}")
            require(next(reader, None) is None, f"unexpected extra routes: {label}")
        histories[name] = history
    return summary, histories


def compare(refs, first, final, official, histories):
    require(official.keys() == refs.keys(), "official scorer did not cover all 50 networks")
    networks = []
    for name, ref in refs.items():
        row, start, end = official[name], first[name], final[name]
        c0, c1 = float(start["cost"]), float(end["cost"])
        tier = ref["tier"]
        require(row["status"] == "допустимо" and row["tier"] == tier and row["cost"] == f"{c1:.2f}"
                and row["score"] == f"{float(end['ratio']):.5f}", f"official feasibility/cost/score mismatch: {name}")
        s0, s1 = float(f"{float(start['ratio']):.5f}"), float(row["score"])
        n0 = PER_ROUND[tier]
        seconds = round(sum(s for _, s in histories[name][n0:]), 3)
        points = 100 * (s1 - s0) / (3 * SIZES[tier])
        networks.append(dict(name=name, tier=tier, steps_first=n0, steps_final=len(histories[name]),
                             first_cost=c0, final_cost=c1, cost_reduction=c0-c1,
                             first_score=s0, final_score=s1, score_gain=s1-s0, point_gain=points,
                             additional_search_seconds=seconds,
                             points_per_additional_search_second=points/seconds if seconds else None,
                             cost_reduction_per_additional_search_second=(c0-c1)/seconds if seconds else None,
                             gap_to_lb_pct=end["gap_lb_pct"]))
    tiers = []
    for tier, size in SIZES.items():
        subset = [r for r in networks if r["tier"] == tier]
        s0, s1 = (sum(r[key] for r in subset) / size for key in ("first_score", "final_score"))
        points = 100 * (s1-s0) / 3
        seconds = round(sum(r["additional_search_seconds"] for r in subset), 3)
        reduction = sum(r["cost_reduction"] for r in subset)
        tiers.append(dict(tier=tier, networks=size, improved_costs=sum(r["cost_reduction"] > 1e-6 for r in subset),
                          first_mean_score=s0, final_mean_score=s1, mean_score_gain=s1-s0, point_gain=points,
                          summed_cost_reduction=reduction, additional_search_seconds=seconds,
                          points_per_additional_search_second=points/seconds if seconds else None,
                          cost_reduction_per_additional_search_second=reduction/seconds if seconds else None))
    return networks, tiers


def time_measurement(path):
    fields = dict(line.strip().rsplit(": ", 1) for line in path.read_text().splitlines() if ": " in line)
    require(fields.get("Exit status") == "0", f"no successful final /usr/bin/time record: {path}")
    wall = fields["Elapsed (wall clock) time (h:mm:ss or m:ss)"]
    seconds = 0
    for part in wall.split(":"):
        seconds = 60 * seconds + float(part)
    return dict(elapsed_wall_seconds=seconds, max_rss_kib=int(fields["Maximum resident set size (kbytes)"]))


def timing(exp, out, histories, first_h):
    resumes = sorted((p for p in exp.glob("resume*") if re.fullmatch(r"resume[0-9]+", p.name)),
                     key=lambda p: int(p.name[6:]))
    sessions = [exp, *resumes]
    counts = [{n: len(h) for n, h in first_h.items()}] + [load_json(p / "prefix_steps.json") for p in resumes]
    counts.append({n: len(h) for n, h in histories.items()})
    result = []
    for i, folder in enumerate(sessions):
        key = "initial" if i == 0 else folder.name
        dest = out / "sessions" / key
        dest.mkdir(parents=True)
        for name in ("launch.json", "time.txt", "run.log", "prefix_steps.json"):
            if (folder / name).is_file():
                shutil.copy2(folder / name, dest / name)
        launch = load_json(dest / "launch.json")
        start, end = counts[i:i+2]
        require(start.keys() == end.keys() == histories.keys() and
                all(type(start[n]) is int and 0 <= start[n] <= end[n] <= len(histories[n]) for n in histories),
                f"wrong checkpoint prefix: {key}")
        require((not i or sum(start.values()) == launch["initial_steps"]) and "--workers 2 " in launch["command"],
                f"unexpected worker count or starting steps: {key}")
        sec = round(sum(sum(s for _, s in h[start[n]:end[n]]) for n, h in histories.items()), 3)
        last = i == len(sessions)-1
        result.append(dict(session=key, start_step_count=sum(start.values()), end_step_count=sum(end.values()),
                           recorded_step_worker_seconds=sec,
                           two_worker_elapsed_estimate_seconds=round(sec/2, 3) if not last else None,
                           measured_gnu_time=time_measurement(dest / "time.txt") if last else None))
    return result


def build(root, exp, work, out):
    refs = indexed(root / "contest/reference_values.csv")
    require(all(sum(r["tier"] == t for r in refs.values()) == n for t, n in SIZES.items()) and len(refs) == 50,
            "unexpected reference tiers or number of networks")
    check_source(root, exp, refs)
    first, first_h = check_snapshot(exp / "stage1", refs, 1)
    final, histories = check_snapshot(work, refs, 10)
    require(all(first_h[n] == h[:len(first_h[n])] for n, h in histories.items()),
            "work history is not a continuation of the archived first round")

    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    command = ["python3", "contest/score.py", "-s", "work/solutions", "--csv", str(out / "official.csv")]
    with (out / "score.txt").open("wb") as f:
        subprocess.run(command, cwd=root, env=env, stdout=f, check=True)
    networks, tiers = compare(refs, first, final, indexed(out / "official.csv"), histories)
    tmp_packed = out / "regenerated.py"
    subprocess.run(["python3", "contest/pack_submission.py", "-s", "work/solutions", "-o", str(tmp_packed)],
                   cwd=root, env=env, stdout=subprocess.DEVNULL, check=True)
    require(sha(tmp_packed) == sha(work / "submission.py"), "work/submission.py is not the pack of these 50 CSVs")
    tmp_packed.unlink()
    shutil.copytree(work, out / "work")
    for name in ("initial-tree.tar.gz", "machine.txt", "setup.log"):
        shutil.copy2(exp / name, out / name)
    shutil.copy2(root / "first_round.csv", out / "first_round.csv")
    write_csv(out / "by_network.csv", networks)
    write_csv(out / "by_tier.csv", tiers)
    score = sum(t["final_mean_score"] for t in tiers) / 3
    first_score = sum(t["first_mean_score"] for t in tiers) / 3
    report = dict(schema_version=1, frozen_utc=datetime.now(timezone.utc).isoformat(),
                  initial_commit=load_json(exp / "launch.json")["initial_commit"],
                  initial_tree_sha256=sha(out / "initial-tree.tar.gz"), validated_networks=len(networks),
                  completed_steps=sum(len(h) for h in histories.values()),
                  first_round_points=100*first_score, official_score_S=score, official_points=100*score,
                  point_gain=100*(score-first_score), tier_means={r["tier"]: r["final_mean_score"] for r in tiers},
                  first_round_worker_seconds=round(sum(sum(s for _,s in h) for h in first_h.values()),3),
                  additional_worker_seconds=round(sum(r["additional_search_seconds"] for r in networks),3),
                  sessions=timing(exp, out, histories, first_h),
                  timing_note="History sums cover saved steps only. Earlier interrupted session elapsed estimates divide by two workers and exclude lost steps, idle time, startup and exports. GNU time wall and max RSS refer only to the last WSL session, not aggregate peak/wall for all sessions. The supplied pilot and first round are not part of this measurement.",
                  replay_status="Validated frozen exports; this operation does not replay the solver.")
    save_json(out / "report.json", report)
    save_json(out / "sha256.json", tree_hashes(out))
    return report


def freeze(root):
    exp, work = root / "experiments/round10", root / "work"
    final = exp / "final"
    with (work / "lock").open("rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("work/lock is held: wait for the solver to finish") from None
        if os.path.lexists(final):
            manifest = final / "sha256.json"
            require(final.is_dir() and not final.is_symlink() and manifest.is_file(), f"refusing existing {final}")
            require(tree_hashes(final, exclude=manifest) == load_json(manifest), "existing final archive failed hash check")
            require(tree_hashes(final / "work") == tree_hashes(work), "work differs; existing archive left untouched")
            return load_json(final / "report.json")
        with tempfile.TemporaryDirectory(prefix=".freeze-", dir=exp) as tmp:
            out = Path(tmp) / "final"
            out.mkdir()
            report = build(root, exp, work, out)
            # Linux renameat2 with RENAME_NOREPLACE: never replace even an empty directory.
            libc = ctypes.CDLL(None, use_errno=True)
            if libc.renameat2(-100, os.fsencode(out), -100, os.fsencode(final), 1) != 0:
                errno = ctypes.get_errno()
                raise OSError(errno, os.strerror(errno), str(final))
        return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1], help="baseline project root")
    args = ap.parse_args()
    try:
        report = freeze(args.root.resolve())
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"freeze failed: {exc}") from exc
    print(f"experiments/round10/final: {report['validated_networks']} feasible, {report['completed_steps']} steps, "
          f"{report['official_points']:.5f} points (gain {report['point_gain']:+.5f})")


if __name__ == "__main__":
    main()

import argparse
import csv
import fcntl
import json
import os
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor, wait, FIRST_COMPLETED
from pathlib import Path

os.chdir(Path(__file__).resolve().parent)
sys.path.insert(0, str(Path("contest").resolve()))
from validator import evaluate, load_solution, load_instance
from pack_submission import build
from improve import improve

refs = list(csv.DictReader(open("contest/reference_values.csv")))


def atomic(path, text):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def checkpoint(root, name):
    return root / "state" / (name + ".json")


def data(r):
    return load_instance(Path("contest/data") / r["group"] / r["name"])


def checked(instance, rows):
    result = evaluate(*instance, rows)
    if not result["feasible"]:
        raise ValueError(result["errors"][:3])
    return result["cost"]


def advance(root, r, target):
    name = r["name"]
    path = checkpoint(root, name)
    state = json.loads(path.read_text())
    instance = data(r)
    while len(state["history"]) < target and not (root / "STOP").exists():
        start = time.monotonic()
        routes = {k: {} for k in instance[1]}
        for _, s, t, q, p in state["rows"]:
            parts = routes[s, t]
            parts[tuple(p)] = parts.get(tuple(p), 0) + q
        candidate = improve(instance, routes, len(state["history"]))
        rows = [
            (0, s, t, q, p)
            for (s, t), parts in candidate.items()
            for p, q in parts.items()
        ]
        cost = checked(instance, rows)
        if cost < state["cost"] - 1e-6:
            state.update(cost=cost, rows=rows)
        state["history"].append([state["cost"], round(time.monotonic() - start, 3)])
        atomic(path, json.dumps(state))
        if (root / "STOP").exists():
            break


def export(root):
    results = []
    for r in refs:
        name = r["name"]
        state = json.loads(checkpoint(root, name).read_text())
        out = root / "solutions" / (name + ".csv")
        tmp = out.with_suffix(".tmp")
        with tmp.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["src", "dst", "volume", "path_nodes"])
            for _, s, t, q, p in state["rows"]:
                w.writerow([s, t, q, p])
        cost = checked(data(r), load_solution(tmp))
        tmp.replace(out)
        lb = r["lower_bound"]
        results.append(
            dict(
                name=name,
                tier=r["tier"],
                cost=cost,
                ratio=float(r["baseline"]) / cost,
                gap_lb_pct=100 * (cost / float(lb) - 1) if lb else "",
                steps=len(state["history"]),
                search_seconds=round(sum(x[1] for x in state["history"]), 2),
            )
        )
    with (root / "summary.tmp").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=results[0])
        w.writeheader()
        w.writerows(results)
    (root / "summary.tmp").replace(root / "summary.csv")
    code, names = build(str(root / "solutions"))
    if set(names) != {r["name"] for r in refs}:
        raise ValueError("Unexpected solution files")
    atomic(root / "submission.py", code)
    means = [
        statistics.mean(float(f"{r['ratio']:.5f}") for r in results if r["tier"] == t)
        for t in "ABC"
    ]
    print(
        time.strftime("%F %T"),
        "steps",
        sum(r["steps"] for r in results),
        "A/B/C",
        *(round(x, 5) for x in means),
        "points",
        round(100 * statistics.mean(means), 5),
        flush=True,
    )


def quiet_worker():
    # HiGHS 1.12 can print native diagnostics even with output_flag disabled.
    # Only worker stdout is redirected. Exceptions propagate to the driver.
    with open(os.devnull, "w") as sink:
        os.dup2(sink.fileno(), sys.stdout.fileno())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--rounds",
        type=int,
        default=10,
        help="absolute target, A/B/C receive 1/2/5 steps per round",
    )
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--minutes", type=float, default=30)
    parser.add_argument("--out", type=Path, default=Path("work"))
    parser.add_argument("--export", action="store_true")
    parser.add_argument("--initial", type=Path, default=Path("pilot/solutions"))
    parser.add_argument(
        "--targets", type=Path, help="Replay the exact step counts from a saved summary"
    )
    args = parser.parse_args()
    targets = None
    if args.targets:
        with args.targets.open() as f:
            targets = {r["name"]: int(r["steps"]) for r in csv.DictReader(f)}
        if set(targets) != {r["name"] for r in refs} or min(targets.values()) < 0:
            parser.error("Incomplete or invalid replay manifest")
    if args.rounds < 0 or args.workers < 1 or args.minutes <= 0:
        parser.error("Invalid budget")
    root = args.out
    for folder in ["state", "solutions"]:
        (root / folder).mkdir(parents=True, exist_ok=True)
    lock = (root / "lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    for r in refs:
        name = r["name"]
        path = checkpoint(root, name)
        if not path.exists():
            rows = load_solution(args.initial / (name + ".csv"))
            atomic(
                path,
                json.dumps(dict(rows=rows, cost=checked(data(r), rows), history=[])),
            )
    export(root)
    if args.export:
        return
    deadline = time.monotonic() + 60 * args.minutes
    with ProcessPoolExecutor(args.workers, initializer=quiet_worker) as pool:
        for i in range(1, (1 if targets else args.rounds) + 1):
            pending = set()
            for r in reversed(refs):
                target = (
                    targets[r["name"]]
                    if targets
                    else i * dict(A=1, B=2, C=5)[r["tier"]]
                )
                completed = len(
                    json.loads(checkpoint(root, r["name"]).read_text())["history"]
                )
                if targets and completed > target:
                    raise ValueError("Replay needs a fresh output directory")
                if completed < target:
                    pending.add(pool.submit(advance, root, r, target))
            while pending:
                done, pending = wait(
                    pending,
                    timeout=max(0, deadline - time.monotonic()),
                    return_when=FIRST_COMPLETED,
                )
                for future in done:
                    try:
                        future.result()
                    except Exception:
                        (root / "STOP").touch()
                        for task in pending:
                            task.cancel()
                        raise
                if time.monotonic() >= deadline:
                    export(root)
                    deadline = time.monotonic() + 60 * args.minutes
            if (root / "STOP").exists():
                break
    export(root)


if __name__ == "__main__":
    main()

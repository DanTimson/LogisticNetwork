"""Generate contest solutions using the official reader, then validate each CSV."""
import argparse
import csv
import subprocess
import sys
import time
from pathlib import Path

here = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument("contest", type=Path)
parser.add_argument("--out", type=Path, default=here / "solutions")
parser.add_argument("--seed", type=int, default=42)
parser.add_argument("--passes", type=int, default=30)
args = parser.parse_args()
sys.path.insert(0, str(args.contest.resolve()))
from validator import evaluate, load_instance, load_solution

def scaled(x):
    value = round(100*x)
    if abs(value-100*x) > 1e-6:
        raise ValueError(f"Unexpected precision: {x}")
    return value

def save_instance(folder, output):
    offices, demand, prices = load_instance(folder)
    n = len(offices)
    if sorted(offices) != list(range(n)):
        raise ValueError("Expected corpus office IDs 0..n-1")
    lines = [f"{n} {len(demand)}"]
    lines.extend(f"{offices[v][0]} {scaled(offices[v][1])}" for v in range(n))
    lines.extend(" ".join(str(prices[s,t]) if s!=t else "0" for t in range(n)) for s in range(n))
    lines.extend(f"{s} {t} {scaled(q)}" for (s,t),q in demand.items())
    with output.open("w") as f:
        subprocess.run([here/"search", str(args.seed), str(args.passes)], input="\n".join(lines),
                       text=True, stdout=f, check=True)
    result = evaluate(offices, demand, prices, load_solution(output))
    if not result["feasible"]:
        raise ValueError(result["errors"][:3])
    return result["cost"]

args.out.mkdir(parents=True, exist_ok=True)
subprocess.run(["g++", "-std=c++17", "-O3", here/"search.cpp", "-o", here/"search"], check=True)
with (args.contest/"reference_values.csv").open() as refs, (args.out.parent/"runs.csv").open("w") as log:
    writer = csv.writer(log)
    writer.writerow(["name","tier","cost","gap_to_LB_pct","seconds_including_io"])
    for row in csv.DictReader(refs):
        start = time.perf_counter()
        name = row["name"]
        cost = save_instance(args.contest/"data"/row["group"]/name, args.out/(name+".csv"))
        lb = row["lower_bound"]
        writer.writerow([name,row["tier"],cost,100*(cost/float(lb)-1) if lb else "",round(time.perf_counter()-start,3)])

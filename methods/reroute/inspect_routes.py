"""Read-only bottleneck statistics. Use official demand aggregation and feasibility checks."""
import argparse
import json
from collections import Counter
from math import ceil
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "contest"))
from validator import EPS, VEHICLE_CAPACITY as C, load_instance, load_solution, evaluate


def inspect(folder, solution):
    offices, demand, price = load_instance(folder)
    rows = load_solution(solution)
    result = evaluate(offices, demand, price, rows)
    if not result['feasible']:
        raise ValueError(result['errors'][:3])
    loads, transit, users = Counter(), Counter(), Counter()
    multi = 0
    for _, _, _, q, p in rows:
        if q <= 0:
            continue
        for e in zip(p,p[1:]):
            loads[e] += q
            users[e] += 1
        for h in p[1:-1]:
            transit[h] += q
        if len(p) > 3:
            multi += q
    tails = {e:q - (ceil((q-EPS)/C)-1)*C for e, q in loads.items() if q > EPS}
    light = [e for e, r in tails.items() if r <= 10+EPS]
    return dict(name=Path(folder).name, cost=result['cost'], truck_fill=result['fill_rate'],
                transit_cap_used=sum(transit.values())/sum(w for _, w in offices.values()),
                used_edges=result['used_edges'], edges_last_truck_le_10=len(light),
                multi_user_light_edges=sum(users[e] > 1 for e in light),
                cost_of_last_trucks_on_light_edges=sum(price[e] for e in light),
                volume_with_multiple_hubs=multi)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('instance_dir', type=Path)
    parser.add_argument('solution_csv', type=Path)
    args = parser.parse_args()
    print(json.dumps(inspect(args.instance_dir, args.solution_csv), indent=2))

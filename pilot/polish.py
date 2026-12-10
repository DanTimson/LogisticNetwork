"""Reoptimize a small network over all direct and one-transfer paths."""
import argparse
import csv
import os
import sys
import tempfile
from pathlib import Path
import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

p = argparse.ArgumentParser()
p.add_argument("contest", type=Path)
p.add_argument("instance", type=Path)
p.add_argument("solution", type=Path)
p.add_argument("--nodes", type=int, default=128)
args = p.parse_args()
sys.path.insert(0,str(args.contest.resolve()))
from validator import evaluate, load_solution, load_instance

offices, demand, prices = load_instance(args.instance)
edges = list(prices)
orders = list(demand)
arcs = {e:i for i,e in enumerate(edges)}
vehicles = len(edges)
paths = [(s,t,()) for s,t in orders]
paths.extend((s,t,(h,)) for s,t in orders for h in offices if h not in (s,t))
row, col, value = [], [], []
def entry(r,c,v):
    row.append(r)
    col.append(c)
    value.append(v)

arc_offset = len(orders)
hub_offset = arc_offset + len(edges)
hubs = {h:i for i,h in enumerate(offices)}
order_id = {k:i for i,k in enumerate(orders)}
cost = [prices[e] for e in edges]
for i in range(vehicles):
    entry(arc_offset+i,i,-50)
for j,(s,t,via) in enumerate(paths,vehicles):
    nodes = (s,*via,t)
    entry(order_id[s,t],j,1)
    for e in zip(nodes,nodes[1:]):
        entry(arc_offset+arcs[e],j,1)
    for h in via:
        entry(hub_offset+hubs[h],j,1)
    cost.append(sum(offices[h][0] for h in via))
matrix = coo_matrix((value,(row,col)),shape=(hub_offset+len(hubs),len(cost))).tocsc()
lower = [*demand.values()]+[-np.inf]*(vehicles+len(hubs))
upper = [*demand.values()]+[0]*vehicles+[offices[h][1] for h in offices]
res = milp(cost,integrality=[1]*vehicles+[0]*len(paths),bounds=Bounds(0,np.inf),
           constraints=LinearConstraint(matrix,lower,upper),options={"node_limit":args.nodes})
old = evaluate(offices,demand,prices,load_solution(args.solution))
if not old["feasible"]:
    raise ValueError(old["errors"])
if res.x is not None:
    with tempfile.NamedTemporaryFile(mode="w",dir=args.solution.parent,delete=False,newline="") as tmp:
        w=csv.writer(tmp)
        w.writerow(["src","dst","volume","path_nodes"])
        for (s,t,via),q in zip(paths,res.x[vehicles:]):
            if q>1e-8:
                w.writerow([s,t,format(q,".10f"),[s,*via,t]])
    candidate=Path(tmp.name)
    new=evaluate(offices,demand,prices,load_solution(candidate))
    if new["feasible"] and new["cost"]<old["cost"]:
        os.replace(candidate,args.solution)
    candidate.unlink(missing_ok=True)
final=evaluate(offices,demand,prices,load_solution(args.solution))
print(args.instance.name,old["cost"],final["cost"],res.message,flush=True)

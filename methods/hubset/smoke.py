"""Tiny artificial checks; does not read or optimize any contest network."""
import csv
import itertools
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
import hubset as solver
from validator import evaluate, load_instance, load_solution


def make(folder, fees, capacities, incumbent, special):
    n = len(fees); demands = Counter()
    for p,q in incumbent.items(): demands[p[0],p[-1]] += q
    def write(name, header, rows):
        with (folder/name).open('w',newline='') as f:
            w=csv.writer(f); w.writerow(header); w.writerows(rows)
    write('offices.csv',['office_id','transfer_price','transfer_max'],[(i,fees[i],capacities[i]) for i in range(n)])
    write('reqs.csv',['src','dst','volume'],[(s,t,q) for (s,t),q in demands.items()])
    write('distance_matrix.csv',['src','dst','price'],[(s,t,special.get((s,t),500)) for s,t in itertools.permutations(range(n),2)])
    write('input.csv',['src','dst','volume','path_nodes'],[(p[0],p[-1],q,list(p)) for p,q in incumbent.items()])
    instance = load_instance(folder); start = evaluate(*instance,load_solution(folder/'input.csv'))
    assert start['feasible'], start['errors']
    return instance, start


def check(instance,routes,hubs,edges,cost):
    candidate,info = solver.hubset(instance,Counter(routes),hubs,edges,1,71)
    res = evaluate(*instance,solver.flat(candidate))
    assert res['feasible'] and abs(cost-res['cost'])<1e-8, (res,info)
    return candidate, info


def main():
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
        f=Path(tmp)
        # No one-hub star can retire the trip. It takes two capacity-4 hubs.
        routes={(0,3):8, (0,1):15, (1,3):15, (0,2):12, (2,3):13}
        instance,before=make(f,[5,1,2,4],[5,4,4,5],routes,
                             {(0,3):100,(0,1):10,(1,3):12,(0,2):10,(2,3):11,(1,2):1,(2,1):1})
        assert before['cost']==143
        out,i=check(instance,routes,[2,1],1,55)
        assert out[0,1,3]==4 and out[0,2,3]==4
        # Check the scheduled group and CSV round trip, including deterministic replay.
        for name in ('improved.csv','repeat.csv'):
            solver.main(['--instance',str(f),'--input',str(f/'input.csv'),'--output',str(f/name),
                         '--steps','1','--seed','0','--width','2','--edges','1','--nodes','1'])
            verify=evaluate(*instance,load_solution(f/name)); assert verify['feasible'] and verify['cost']==55
        assert (f/'improved.csv').read_bytes()==(f/'repeat.csv').read_bytes()
        # No strict improvement must keep the original file byte for byte.
        solver.main(['--instance',str(f),'--input',str(f/'input.csv'),'--output',str(f/'keep.csv'),'--steps','0'])
        assert (f/'input.csv').read_bytes()==(f/'keep.csv').read_bytes()

        # Joint spoke opening: no single bypass pays for the 0->1 truck alone.
        routes={(0,3):5, (0,4):5, (1,3):12, (1,4):12}
        instance,before=make(f,[1,.1,3,1,1],[5,10,5,5,5],routes,
                             {(0,3):100,(0,4):100,(0,1):140,(1,3):5,(1,4):5})
        assert before['cost']==210
        out,i=check(instance,routes,[1,2],2,151)
        assert out[0,1,3]==5 and out[0,1,4]==5

        # Two different reasons to freeze: both targets are crossed, or a
        # target is an endpoint. Only transit at interior targets consumes cap.
        # Retiring two trucks on 0->3 needs 53 units across two hubs. Old
        # detours carry 54: compress one unit to the bypass before optimizing.
        routes={(0,3):49, (0,1,3):31, (0,2,3):23,
                (4,1,2,5):6, (5,2,1):2, (0,1):6, (1,3):5, (0,2):6, (2,3):5}
        # Available caps are 31 + 23 after freezing 6 units at h1 and 8 at h2.
        prices={(0,3):1000,(0,1):10,(1,3):11,(0,2):12,(2,3):13,
                (4,1):7,(1,2):8,(2,5):9,(5,2):6,(2,1):5}
        instance,before=make(f,[1,1,3,1,1,1],[1,37,31,1,1,1],routes,prices)
        # Fixed truck bill is 1 direct + all nine spokes/links == 1081;
        # 31*1 + 22*3 movable fees, plus 6*(1+3)+2*3 frozen fees.
        out,i=check(instance,routes,[1,2],1,1208)
        assert out[(4,1,2,5)]==6 and out[(5,2,1)]==2
        assert i['frozen_transit']==[6,8] and i['mandatory']==1
        assert out[0,3]==50 and out[0,1,3]==31 and out[0,2,3]==22
    print('Hubset smoke checks passed.')


if __name__=='__main__': main()

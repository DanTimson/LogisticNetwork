"""Tiny artificial tests for design.py; no corpus inputs or writes outside this directory."""

import csv
import itertools
import math
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode=True
import design as d


def write(path, fields, contents):
    with path.open("w",newline="") as f:
        w=csv.writer(f); w.writerow(fields); w.writerows(contents)


def cover_test():
    for q in [.3,.64,1.3,1.87,2.1,10.63]:
        r,b = d.chord(q)
        for y in range(13):
            assert min(q,y) <= b + r*y + 1e-10
    # The edge 0->1 carries both commodities: q=.7 and .6. At fractional y=1.3
    # neither singleton violates its cover, but their aggregate 1.3 exceeds 1.09.
    offices={i:(1.,100.) for i in range(3)}; demand={(0,1):35.,(0,2):30.}
    prices={e:10. for e in itertools.permutations(range(3),2)}
    start={(0,1):35.,(0,1,2):30.}; paths=[(0,1),(0,1,2),(0,2)]
    m=d.Master((offices,demand,prices), paths, start, 2, 1, 200)
    e=m.eid[0,1]; y=m.t0.copy(); y[e]=1.3
    edge_cuts,_ = m.cut_round(m.x0,y,16)
    assert edge_cuts>0 and (e,((0,1),(0,2))) in m.covers
    # Resolve with both the aggregate cover and the other original valid inequalities.
    assert m.solve() is not None


def mini():
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
        folder=Path(tmp)
        price={(0,3):100,(0,1):10,(1,3):12,(0,2):10,(2,3):11}
        requests=[(0,3,8),(0,1,15),(1,3,15),(0,2,12),(2,3,13)]
        write(folder/"offices.csv",["office_id","transfer_price","transfer_max"],
              [(0,5,5),(1,1,4),(2,2,4),(3,4,5)])
        write(folder/"reqs.csv",["src","dst","volume"],requests)
        write(folder/"distance_matrix.csv",["src","dst","price"],
              [(a,b,price.get((a,b),500)) for a,b in itertools.permutations(range(4),2)])
        seed=folder/"seed.csv"
        write(seed,["src","dst","volume","path_nodes"],[(a,b,q,[a,b]) for a,b,q in requests])
        for label,free,dive in (("full",0,0),("local",1,2)):
            out=folder/f"{label}.csv"
            d.main(["--instance",str(folder),"--input",str(seed),"--output",str(out),
                    "--steps","1","--seed","1","--nodes","1","--free",str(free),"--dive",str(dive)])
            check=d.evaluate(*d.load_instance(folder),d.load_solution(out))
            assert check["feasible"] and math.isclose(check["cost"],55.),check
        out=folder/"nochange.csv"
        d.main(["--instance",str(folder),"--input",str(seed),"--output",str(out),"--steps","0"])
        assert seed.read_bytes()==out.read_bytes()


def feeder_test():
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
        folder=Path(tmp); requests=[(0,3,7),(0,2,12),(1,3,15)]
        special={(0,3):100,(0,2):5,(2,1):10,(1,3):11}
        write(folder/"offices.csv",["office_id","transfer_price","transfer_max"],
              [(i,1,100) for i in range(4)])
        write(folder/"reqs.csv",["src","dst","volume"],requests)
        write(folder/"distance_matrix.csv",["src","dst","price"],
              [(a,b,special.get((a,b),500)) for a,b in itertools.permutations(range(4),2)])
        # A dormant 2->1 feeder can replace 0->3 using two paid trunks.
        start={(0,3):7.,(0,2):12.,(1,3):15.}; paths=[*start,(0,2,1,3)]
        # Allow another 60-unit OD to use the 0->2 leg, so that this occupied
        # leg's natural truck-count bounds straddle its incumbent count.
        write(folder/"reqs.csv",["src","dst","volume"],requests+[(0,1,60)])
        start[0,1]=60.; paths.extend([(0,1),(0,2,1)])
        ins=d.load_instance(folder); m=d.Master(ins,paths,start,2,1,500)
        # Exercise the one-sided ABS coefficient for dropping a truck (ub == center),
        # and a two-sided edge in the same model. Radius one cannot fund this swap.
        t=m.t0; lo=m.low.copy(); hi=m.high.copy(); sold=m.eid[0,3]; hi[sold]=t[sold]
        d.ok(m.m.changeColsBounds(len(t),m.yids,lo,hi))
        free=list(range(len(t))); d.ok(m.m.changeColsIntegrality(len(free),m.yids,d.np.ones(len(free),dtype=d.np.uint8)))
        assert d.trust_region(m,t,lo,hi,free,1)>=1
        d.ok(m.m.setOptionValue("solver","choose")); sol=m.solve()
        assert sol and sol[1][sold]>0.99

        # A second instance: two ODs share 1->3. With no ordinary alternatives,
        # splicing 1->2->3 into the longer incumbent path creates 0->1->2->3.
        prices={(0,1):5,(1,3):100,(1,2):5,(2,3):10}
        req=[(0,3,5),(1,3,7),(1,2,12)]
        write(folder/"reqs.csv",["src","dst","volume"],req)
        write(folder/"distance_matrix.csv",["src","dst","price"],
              [(a,b,prices.get((a,b),500)) for a,b in itertools.permutations(range(4),2)])
        seed=folder/"seed.csv"
        write(seed,["src","dst","volume","path_nodes"],[(0,3,5,[0,1,3]),(1,3,7,[1,3]),(1,2,12,[1,2])])
        for rad,expected in ((1,115.),(2,37.)):
            out=folder/f"trust{rad}.csv"
            d.main(["--instance",str(folder),"--input",str(seed),"--output",str(out),
                    "--steps","1","--seed","1","--nodes","10","--free","8","--dive","0",
                    "--hubs","0","--two","0","--frontier","1","--trust-radius",str(rad)])
            check=d.evaluate(*d.load_instance(folder),d.load_solution(out))
            assert check["feasible"] and math.isclose(check["cost"],expected),check


def pricing_test():
    from pricing import add_priced_paths
    # 0->4 can avoid its 100-cost trip on four already-paid legs. A path through
    # THREE hubs is outside route_pool's normal one-/two-transfer alternatives.
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
        folder=Path(tmp); chain=[(0,1),(1,2),(2,3),(3,4)]
        special={e:8. for e in chain}; special[0,4]=100.
        requests=[(a,b,12.) for a,b in chain]+[(0,4,5.)]
        write(folder/"offices.csv",["office_id","transfer_price","transfer_max"],[(i,1,50) for i in range(5)])
        write(folder/"reqs.csv",["src","dst","volume"],requests)
        write(folder/"distance_matrix.csv",["src","dst","price"],
              [(a,b,special.get((a,b),500.)) for a,b in itertools.permutations(range(5),2)])
        start={(a,b):q for a,b,q in requests}; ins=d.load_instance(folder)
        base=d.route_pool(ins,start,3,2,d.random.Random(1)); target=(0,1,2,3,4)
        assert target not in base
        priced,log=add_priced_paths(ins,start,base,d.C,rounds=2,limit=20,drops=1,
                                    spoke_limit=0,lp_iterations=200,seed=1)
        assert target in priced and log["passes"][0]["min_new_rc"] < -1.
        assert log["added"]>0 and log["passes"][-1]["shortage_truckloads"][0] < 1e-8
        seed=folder/"seed.csv"; write(seed,["src","dst","volume","path_nodes"],
                                     [(a,b,q,[a,b]) for a,b,q in requests])
        for passes,expected in ((0,132.),(2,47.)):
            out=folder/f"priced{passes}.csv"
            d.main(["--instance",str(folder),"--input",str(seed),"--output",str(out),
                    "--steps","1","--seed","1","--nodes","1","--free","0","--dive","0",
                    "--hubs","0","--two","0","--pricing",str(passes),"--price-limit","20",
                    "--price-drops","1"])
            result=d.evaluate(*ins,d.load_solution(out)); assert result["feasible"] and abs(result["cost"]-expected)<1e-6


if __name__=="__main__":
    cover_test(); mini(); feeder_test(); pricing_test(); print("Integer envelopes, aggregate cut, full/restricted split, fallback, feeder splice, trust radius and dual-priced multi-hub path: OK.")

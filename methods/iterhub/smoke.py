"""One small generated network; no corpus calculations."""
import contextlib
import csv
import io
import itertools
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode=True
import iterhub
from validator import evaluate, load_instance, load_solution


def main():
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
        f=Path(tmp); n=7
        # A fractional split request uses an arbitrarily long simple path in
        # the incumbent. Its donor is a full capacity-4 target, 1. Its nearby
        # replacement, 2, also has cap 4. A dear direct trip has a 7.5 tail.
        routes={(0,3):7.5,(0,1):20,(1,3):20,(0,2):20,(2,3):20,
                (4,1,5,6):4.,(4,6):50.0,(4,2,6):.005}
        p={(0,3):200,(0,1):15,(1,3):17,(0,2):16,(2,3):17,
           (4,1):5,(1,5):5,(5,6):4,(4,5):28,(4,6):150,(4,2):7,(2,6):7,
           (1,2):1,(2,1):1}
        d=Counter()
        for path,q in routes.items():d[path[0],path[-1]]+=q
        def write(name,header,rows):
            with (f/name).open('w',newline='') as fp:
                w=csv.writer(fp); w.writerow(header); w.writerows(rows)
        write('offices.csv',['office_id','transfer_price','transfer_max'],[(i,1. if i in (1,2) else 0.,4. if i in (1,2) else (200. if i==5 else 1.)) for i in range(n)])
        write('distance_matrix.csv',['src','dst','price'],[(i,j,p.get((i,j),500.)) for i,j in itertools.permutations(range(n),2)])
        write('reqs.csv',['src','dst','volume'],[(s,t,q) for (s,t),q in d.items()]); seed=f/'input.csv'
        write('input.csv',['src','dst','volume','path_nodes'],[(path[0],path[-1],q,list(path)) for path,q in routes.items()])
        ins=load_instance(f); start=evaluate(*ins,load_solution(seed)); assert start['feasible']
        def call(out,cycles,steps):
            text=io.StringIO()
            with contextlib.redirect_stdout(text):
                iterhub.main(['--instance',str(f),'--input',str(seed),'--output',str(f/out),'--seed','91','--cycles',str(cycles),
                              '--steps',str(steps),'--nodes','1','--edges','50','--width','2'])
            logs=[json.loads(line) for line in text.getvalue().splitlines()]
            checked=evaluate(*ins,load_solution(f/out)); assert checked['feasible'] and checked['cost']==logs[-1]['cost']
            return logs,checked
        keep,_=call('none.csv',0,2); assert (f/'none.csv').read_bytes()==seed.read_bytes()
        no_repair,_=call('no-repair.csv',1,0)
        assert no_repair[0]['moves']>0 and no_repair[0]['cost']>start['cost'] and no_repair[0]['best']==start['cost'], (start['cost'],no_repair)
        assert not no_repair[-1]['improved'] and (f/'no-repair.csv').read_bytes()==seed.read_bytes()
        logs,checked=call('win.csv',1,2); assert logs[-1]['improved'] and logs[-1]['uphill_destroys']==1
        repeat,_=call('repeat.csv',1,2); assert (f/'repeat.csv').read_bytes()==(f/'win.csv').read_bytes()
        # Reject a corrupt candidate even when its missing volume appears cheap.
        s=iterhub.Search(ins,Counter(routes),start['cost']); missing=Counter(routes); del missing[0,3]
        bad=s.offer(missing,allow_worse=True); assert not bad['feasible'] and s.best==routes and s.current==routes
        print(json.dumps(dict(input_cost=start['cost'],destroy_cost=no_repair[0]['cost'],best=checked['cost'],
                              groups=[l['hubs'] for l in logs if l.get('stage')=='repair'])))


if __name__=='__main__':main()

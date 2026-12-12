"""Run fixed experiments, replay the first qualifying portfolio, then keep optimizing."""
import argparse
import csv
import fcntl
import json
import statistics
import sys
from pathlib import Path
from campaign import run, stage
from run import ROOT, digest, now, short, write_json


def verify(previous, workers, record_dir):
    done=record_dir/'verified.json'
    if done.exists(): return
    summary=json.loads((previous/'summary.json').read_text());points=summary['points']
    if points<=100: return
    # Lock the identity of this replay even across WSL shutdown/recovery.
    todo=record_dir/'in-progress.json'
    if todo.exists():
        saved=json.loads(todo.read_text());chosen=ROOT/saved['portfolio']
        if digest(chosen/'recipes.json')!=saved['recipes_sha256']:raise ValueError('Replay source changed')
    else:
        chosen=previous
        write_json(todo,dict(portfolio=short(chosen),recipes_sha256=digest(chosen/'recipes.json'),started=now()))
    expected=json.loads((chosen/'summary.json').read_text())['points']
    log=record_dir/'run.log'; archive=record_dir/f'{chosen.name}.tar.gz'; replay=ROOT/'replays'/f'{chosen.name}-qualification'
    if not archive.exists():run([sys.executable,'-B',ROOT/'lab/bundle.py',chosen,archive],log)
    print(now(),'Raw-data replay:',short(chosen),f'{expected:.5f} points;',short(replay),flush=True)
    cmd=[sys.executable,'-B',ROOT/'lab/replay.py',chosen,replay,'--workers',str(workers)]
    if replay.exists():cmd.append('--resume')
    run(['/usr/bin/time','-v','-a','-o',record_dir/'time.txt',*cmd],log)
    scored=list(csv.DictReader(open(replay/'official.csv')));results=json.loads((replay/'results.json').read_text())
    if len(scored)!=50 or any(r['status']!='допустимо' for r in scored):raise ValueError('Full replay failed validation')
    actual=100*statistics.mean(statistics.mean(float(r['score']) for r in scored if r['tier']==t) for t in 'ABC')
    rec=dict(portfolio=short(chosen),expected=expected,regenerated=actual,relative_difference=abs(actual/expected-1),
             byte_identical=sum(r['identical'] for r in results),recipes_sha256=digest(chosen/'recipes.json'),
             archive_sha256=digest(archive),replay=short(replay),finished=now())
    if rec['relative_difference']>.005:raise ValueError(f'Outside competition tolerance: {rec}')
    write_json(record_dir/f'{chosen.name}-result.json',rec);todo.unlink()
    if actual>100:write_json(done,rec)
    print(json.dumps(rec),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('initial',type=Path);p.add_argument('plans',nargs='+',type=Path);p.add_argument('--workers',type=int,default=2);a=p.parse_args()
    lock=(ROOT/'experiments/campaign.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX)
    record=ROOT/'experiments/qualification';record.mkdir(exist_ok=True,parents=True)
    previous=a.initial.resolve();verify(previous,a.workers,record)
    for plan in a.plans:
        previous=stage(plan.resolve(),previous,a.workers);verify(previous,a.workers,record)
if __name__=='__main__':main()

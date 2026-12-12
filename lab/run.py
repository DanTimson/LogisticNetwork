"""Run independent one-instance trials with frozen solver sources and atomic receipts."""
import argparse
import concurrent.futures as cf
import csv
import fcntl
import hashlib
import json
import math
import os
import platform
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTEST = ROOT / 'contest'
sys.path.insert(0, str(CONTEST))
from validator import evaluate, load_solution, load_instance

ENV = dict(OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', MKL_NUM_THREADS='1', PYTHONHASHSEED='0', PYTHONDONTWRITEBYTECODE='1', LC_ALL='C')
SRC = {'block':'methods/block/block.py', 'star':'methods/star/star.py', 'hubset':'methods/hubset/hubset.py', 'design':'methods/design/design.py', 'lns':'methods/lns/lns.py', 'trucklp':'methods/trucklp/cancel.py', 'residual':'methods/residual/plan.py', 'feeder':'methods/feeder/feeder.py', 'reroute':'methods/reroute/reroute.cpp', 'shake':'methods/shake/shake.cpp', 'window':'methods/window/window.py', 'iterhub':'methods/iterhub/iterhub.py'}
REFS = {r['name']: r for r in csv.DictReader(open(CONTEST / 'reference_values.csv'))}


def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, obj):
    tmp = path.with_suffix('.partial')
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + '\n')
    tmp.replace(path)


def short(path):
    return os.path.relpath(path, ROOT)


def verified(name, csv_file):
    instance = load_instance(CONTEST / 'data' / REFS[name]['group'] / name)
    sol = load_solution(csv_file)
    if not all(math.isfinite(q) for _,_,_,q,_ in sol):
        raise ValueError(f'{csv_file}: non-finite volume')
    result = evaluate(*instance, sol)
    if not result['feasible'] or not math.isfinite(result['cost']):
        raise ValueError(f"{csv_file}: {result['errors'][:3]}")
    return result


def source_files(methods):
    srcs = [SRC[k] for k in sorted(methods)]
    if 'window' in methods and SRC['design'] not in srcs:
        srcs.append(SRC['design'])
    if SRC['design'] in srcs:
        srcs.extend(['methods/design/pricing.py','methods/design/dual_bounds.py'])
    if 'iterhub' in methods and SRC['hubset'] not in srcs:
        srcs.append(SRC['hubset'])
    if 'shake' in methods and SRC['reroute'] not in srcs:
        srcs.append(SRC['reroute'])
    return srcs + (['improve.py'] if 'lns' in methods else []) + ['contest/validator.py','contest/score.py','lab/run.py','requirements.txt']


def snapshot(out, spec, plan_path):
    methods = {arm['method'] for arm in spec}
    files = source_files(methods)
    snap = out / 'src'
    manifest_path = out / 'config.json'
    if manifest_path.exists():
        config = json.loads(manifest_path.read_text())
        if config['plan'] != spec or any(digest(snap / f) != h for f, h in config['sources'].items()):
            raise ValueError('Run directory/config mismatch; choose a fresh directory')
    else:
        for f in files:
            (snap/f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT/f, snap/f)
        builds = [['g++', '-std=c++17', '-O3', str(snap/SRC[m]), '-o', str(snap/m)] for m in sorted(methods & {'reroute', 'shake'})]
        for command in builds:
            subprocess.run(command, check=True)
        config = dict(plan=spec, path=short(plan_path), sources={f:digest(snap/f) for f in files},
                      created_at=now(), env=ENV, python=sys.version, platform=platform.platform(),
                      pip=subprocess.check_output([sys.executable,'-m','pip','freeze'], text=True).splitlines(),
                      compiler=subprocess.check_output(['g++','--version'],text=True).splitlines()[0],
                      build=builds,
                      cpu=next((x.split(':')[-1].strip() for x in Path('/proc/cpuinfo').read_text().splitlines() if x.startswith('model name')), None))
        write_json(manifest_path, config)
    return snap


def method_cmd(snap, method, name, args, candidate, initial_file):
    folder = str(CONTEST / 'data' / REFS[name]['group'] / name)
    if method in ('reroute', 'shake'):
        if initial_file is not None:
            raise ValueError(f'{method} starts from raw data')
        return [str(snap/method), folder, str(candidate), *args]
    cmd = [sys.executable, str(snap/SRC[method]), '--instance', folder, '--output', str(candidate)]
    if method in ('block','star','hubset','design','lns','trucklp','window','iterhub'):
        if initial_file is None:
            raise ValueError(f'{method} requires --input')
        cmd += ['--input', str(initial_file)]
    elif initial_file is not None:
        raise ValueError(f'{method} starts from raw data')
    return cmd + list(args)


def run_one(out, snap, arm, name):
    base = out / arm['label']
    output, receipt = base/'solutions'/f'{name}.csv', base/'runs'/f'{name}.json'
    initial = arm.get('initial')
    initial_file = ROOT/initial/f'{name}.csv' if initial else None
    if receipt.exists():
        rec = json.loads(receipt.read_text())
        if rec['sha256'] != digest(output) or (initial_file and rec['initial_sha256'] != digest(initial_file)):
            raise ValueError(f'{receipt}: recorded input or output changed')
        return
    for p in [output.parent,receipt.parent, base/'logs']:
        p.mkdir(exist_ok=True, parents=True)
    scratch = base/'logs'/f'{name}.pending.csv'
    # Only remove uncommitted outputs from an interrupted attempt, never an incumbent.
    if scratch.exists():
        scratch.rename(scratch.with_name(f'{name}.interrupted-{time.time_ns()}.csv'))
    metrics, log = base/'logs'/f'{name}.time', base/'logs'/f'{name}.log'
    insig = digest(initial_file) if initial_file else None
    args, method = arm['args'], arm['method']
    cmd = method_cmd(snap, method, name, args, scratch, initial_file)
    start = time.monotonic()
    started = now()
    with log.open('wb') as stdout:
        result = subprocess.run(['/usr/bin/time','-o',str(metrics),'-f','%e %M %U %S',*cmd], stdout=stdout, stderr=stdout, env={**os.environ,**ENV}, cwd=ROOT)
    seconds = time.monotonic() - start
    if result.returncode:
        raise RuntimeError(f'{method}/{name} exit {result.returncode}: {short(log)}')
    if initial_file and digest(initial_file) != insig:
        raise ValueError('Source CSV changed during search')
    res = verified(name, scratch)
    _, kib, user, system = metrics.read_text().split()
    rec = dict(name=name, method=method, args=args, initial=initial, initial_sha256=insig,
               started=started, ended=now(), seconds=round(seconds,4), max_rss_kib=int(kib),
               cpu_seconds=float(user)+float(system), cost=res['cost'], vehicles=res['vehicles'],
               reload_cost=res['reload_cost'], vehicle_cost=res['vehicle_cost'],
               feasible=True, sha256=digest(scratch), config=short(out/'config.json'),
               sources=short(snap), command=shlex.join(cmd))
    scratch.replace(output)
    write_json(receipt, rec)


def expand(spec):
    if len({a['label'] for a in spec}) != len(spec):
        raise ValueError('Arm labels must be unique')
    items = []
    for arm in spec:
        if arm['method'] not in SRC or Path(arm['label']).name != arm['label']:
            raise ValueError(arm)
        names = arm['names'] if 'names' in arm else [n for n, r in REFS.items() if r['tier'] in arm['tiers']]
        if len(set(names)) != len(names) or not set(names) <= set(REFS):
            raise ValueError(f"Unknown/duplicate case in {arm['label']}")
        items.extend((arm,n) for n in names)
    return items


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('plan', type=Path); ap.add_argument('out', type=Path)
    ap.add_argument('--workers', type=int, default=2)
    a = ap.parse_args()
    if a.workers < 1:
        ap.error('Need at least one worker')
    plan, out = a.plan.resolve(), a.out.resolve(); out.mkdir(parents=True, exist_ok=True)
    spec = json.loads(plan.read_text()); items = expand(spec)
    lock = (out/'lock').open('a'); fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    snap = snapshot(out, spec, plan); start = time.monotonic(); deadline = start + 1800
    queue = iter(items); done = 0
    def enqueue():
        job = next(queue, None)
        if job:
            active.add(pool.submit(run_one, out, snap, *job))
    print(now(), len(items), 'network trials;', a.workers, 'workers;', short(out), flush=True)
    with cf.ThreadPoolExecutor(a.workers) as pool:
        active = set()
        for _ in range(a.workers):
            enqueue()
        while active:
            finished, active = cf.wait(active, timeout=max(0, deadline-time.monotonic()), return_when=cf.FIRST_COMPLETED)
            for f in finished:
                f.result(); done += 1
            for _ in finished:
                enqueue()
            if time.monotonic() >= deadline:
                print(now(), 'finished', done, '/', len(items), flush=True); deadline = time.monotonic()+1800
    print(now(), 'complete;', done, 'trials;', round(time.monotonic()-start,1), 'seconds', flush=True)


if __name__ == '__main__':
    main()

"""Regenerate a portfolio from raw data. --resume requires the same manifest and verified receipts."""
import argparse
import concurrent.futures as cf
import csv
import fcntl
import hashlib
import importlib.metadata
import io
import json
import math
import os
import platform
import shutil
import signal
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

from run import ROOT, CONTEST, ENV, REFS, SRC, digest, method_cmd, verified
from validator import evaluate, load_instance

PERIOD = 1800
LEGACY = 'experiments/round10/initial-tree.tar.gz'
RELS = ['pilot/run.py','pilot/polish.py','pilot/reproduce.sh','pilot/search.cpp','run.sh','solve.py','improve.py']


def encoded(data):
    return (json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',',':'))+'\n').encode()


def signature(data):
    return hashlib.sha256(encoded(data)).hexdigest()


def atomic(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.tmp'); tmp.write_bytes(data); tmp.replace(path)


def document(path, data):
    # The digest also covers metadata (cost, input hash, target, etc.), not only CSV bytes.
    atomic(path,encoded(dict(data=data,sha256=signature(data))))


def read_document(path):
    obj=json.loads(path.read_bytes()); data=obj['data']
    if obj['sha256']!=signature(data): raise ValueError(f'Corrupt receipt or manifest: {path}')
    return data


def filehash(path, expected=None):
    if not path.is_file() or path.is_symlink(): raise ValueError(f'Missing or non-regular file: {path}')
    actual=digest(path)
    if expected is not None and actual!=expected: raise ValueError(f'File changed: {path}')
    return actual


def manifest(portfolio,names,workers):
    metadata={f:(portfolio/f).read_bytes() for f in ('recipes.json','winners.csv','summary.json')}
    recipes=json.loads(metadata['recipes.json']); refcost={}
    for r in csv.DictReader(metadata['winners.csv'].decode().splitlines()):
        n=r['name']
        if n in refcost: raise ValueError('Duplicate winner')
        refcost[n]=float(r['cost'])
    points=float(json.loads(metadata['summary.json'])['points'])
    targets={}; folders={}; configs={}
    for name in names:
        stages=recipes[name]['stages']
        if not stages or not math.isfinite(refcost[name]) or refcost[name]<=0: raise ValueError(f'Bad recipe for {name}')
        for i,st in enumerate(stages):
            method=st['method']
            if method=='legacy':
                if i or st['sources']!=LEGACY or type(st['steps']) is not int or st['steps']<0: raise ValueError(st)
                targets[name]=st['steps']; continue
            folder,config=st['sources'],st['config']
            if config not in configs:
                cfg_bytes=(ROOT/config).read_bytes(); configs[config]=dict(sha256=hashlib.sha256(cfg_bytes).hexdigest(),sources=json.loads(cfg_bytes)['sources'])
            files=configs[config]['sources']
            if folder in folders and folders[folder]!=files: raise ValueError(f'Inconsistent source maps for {folder}')
            folders[folder]=files
            if SRC[method] not in files: raise ValueError(f'Missing source for {method}')
            # Reserve all I/O selectors, including argparse's abbreviated spellings.
            if any(any(s.startswith(t.split('=')[0]) for s in ('--input','--output','--instance')) for t in st['args'] if t.startswith('--')):
                raise ValueError('Recipe may not override replay input, output or instance')
    if not math.isfinite(points) or points<=0: raise ValueError('Invalid portfolio score')
    for folder,files in folders.items():
        for f,sha in files.items():
            if Path(f).is_absolute() or '..' in Path(f).parts: raise ValueError(f)
            filehash(ROOT/folder/f,sha)
    # The legacy pilot processes ALL 50 raw cases, even for a sample replay.
    raw={}
    for n in (REFS if targets else names):
        d=CONTEST/'data'/REFS[n]['group']/n
        raw[n]={f:filehash(d/f) for f in ('reqs.csv','distance_matrix.csv','offices.csv')}
    cpu=next((x.split(':',1)[1].strip() for x in Path('/proc/cpuinfo').read_text().splitlines() if x.startswith('model name')),None)
    sigs={str(p.relative_to(ROOT)):filehash(p) for p in (CONTEST/'reference_values.csv',CONTEST/'validator.py',CONTEST/'score.py',CONTEST/'pack_submission.py',ROOT/'lab/run.py',ROOT/'lab/replay.py',ROOT/'requirements.txt')}
    if targets: sigs[LEGACY]=filehash(ROOT/LEGACY)
    return dict(version=1,names=names,workers=workers,portfolio={f:hashlib.sha256(b).hexdigest() for f,b in metadata.items()},
                expected_points=points,expected_cost={n:refcost[n] for n in names},recipes={n:recipes[n] for n in names},targets=targets,
                sources=folders,configs=configs,raw=raw,files=sigs,env=ENV,python=sys.version,interpreter=str(Path(sys.executable).absolute()),
                packages={p:importlib.metadata.version(p) for p in ('numpy','scipy','highspy')},cpu=cpu,machine=platform.machine(),libc=list(platform.libc_ver()),
                compiler=subprocess.check_output(['g++','--version'],text=True,env={**os.environ,**ENV}).splitlines()[0])


class Replay:
    def __init__(self,out,lock,plan):
        self.out=out; self.lock=lock; self.plan=plan; self.sig=signature(plan); self.folders={}
        self.env={**os.environ,**ENV,'PATH':str(Path(sys.executable).parent)+os.pathsep+os.environ['PATH']}
        self.cancel=threading.Event()

    def run(self,cmd,log,cwd=None,progress=None):
        # Children retain the replay lock if the controller is killed. Never
        # start a second writer while an orphan solver still owns this lock.
        with log.open('wb') as f, subprocess.Popen([str(x) for x in cmd],cwd=cwd or ROOT,env=self.env,stdout=f,stderr=subprocess.STDOUT,
                                                    pass_fds=(self.lock.fileno(),),start_new_session=True) as proc:
            deadline=time.monotonic()+PERIOD
            try:
                while True:
                    if self.cancel.is_set(): raise RuntimeError('Replay interrupted')
                    try: rc=proc.wait(timeout=2);break
                    except subprocess.TimeoutExpired: pass
                    if progress and time.monotonic()>=deadline:
                        print(f'{progress} still running; log: {log}',flush=True);deadline=time.monotonic()+PERIOD
            except BaseException:
                if proc.poll() is None:
                    os.killpg(proc.pid,signal.SIGTERM)
                    try: proc.wait(timeout=5)
                    except subprocess.TimeoutExpired: os.killpg(proc.pid,signal.SIGKILL);proc.wait()
                raise
            if rc: raise RuntimeError(f'{cmd[0]} exited {rc}; see {log}')

    def receipt(self,marker,identity,files):
        obj=read_document(marker)
        if obj['manifest']!=self.sig or obj['identity']!=identity or set(obj['files'])!=set(files): raise ValueError(f'Receipt mismatch: {marker}')
        for key,p in files.items(): filehash(p,obj['files'][key])
        return obj

    def seal(self,marker,identity,files,**extra):
        document(marker,dict(manifest=self.sig,identity=identity,files={k:filehash(v) for k,v in files.items()},**extra))

    def sources(self):
        for i,(folder,files) in enumerate(sorted(self.plan['sources'].items())):
            root=self.out/f'src-{i}'; marker=self.out/f'src-{i}.done.json'; self.folders[folder]=root
            builds=[m for m in ('reroute','shake') if SRC[m] in files]; paths={p:root/p for p in [*files,*builds]}
            if marker.exists(): self.receipt(marker,folder,paths);continue
            # No completed published source stage: discard only this preparation.
            if root.exists(): shutil.rmtree(root)
            for f,sha in files.items():
                dest=root/f; dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/folder/f,dest); filehash(dest,sha)
            for m in builds: self.run(['g++','-std=c++17','-O3',root/SRC[m],'-o',root/m],root/f'build-{m}.log')
            self.seal(marker,folder,paths)

    def legacy(self):
        out=self.out; base=out/'legacy-src'; d=out/'legacy'; targets=self.plan['targets']
        if not targets: return
        counts={n:targets.get(n,0) for n in REFS}
        pilot={n:base/'pilot/solutions'/f'{n}.csv' for n in REFS}; code={f'source:{f}':base/f for f in RELS}; pmark=out/'pilot.done.json'
        pilot_id={'stage':'pilot','archive':self.plan['files'][LEGACY]}
        if (d/'STOP').exists() or (out/'STOP').exists(): raise ValueError('STOP exists; inspect failure/stop reason before explicit resume')
        if pmark.exists(): self.receipt(pmark,pilot_id,{**code,**pilot})
        else:
            if d.exists(): raise ValueError('Legacy state without completed pilot')
            if base.exists(): shutil.rmtree(base)
            base.mkdir()
            self.run(['tar','-xzf',ROOT/LEGACY,'-C',base,*RELS],out/'extract.log')
            (base/'contest').symlink_to(CONTEST,target_is_directory=True);(base/'.venv').symlink_to(Path(sys.executable).parent.parent,target_is_directory=True)
            self.run(['bash','pilot/reproduce.sh',str(CONTEST)],out/'pilot.log',base,'Legacy pilot')
            for n,p in pilot.items(): verified(n,p)
            self.seal(pmark,pilot_id,{**code,**pilot})
        if (base/'contest').resolve()!=CONTEST.resolve() or (base/'.venv').resolve()!=Path(sys.executable).parent.parent.resolve(): raise ValueError('Legacy source links changed')
        if (d/'STOP').exists() or (out/'STOP').exists(): raise ValueError('STOP exists after pilot; not advancing legacy')
        buf=io.StringIO(newline='');w=csv.writer(buf);w.writerow(['name','steps']);w.writerows(counts.items())
        tgt=out/'targets.csv'; data=buf.getvalue().encode()
        if tgt.exists() and tgt.read_bytes()!=data: raise ValueError('Legacy targets changed')
        if not tgt.exists(): atomic(tgt,data)
        def paths(n): return {'state':d/'state'/f'{n}.json','output':d/'solutions'/f'{n}.csv'}
        def identity(n): return dict(name=n,method='legacy',target=counts[n],input=filehash(pilot[n]))
        def check_state(n,state):
            st=json.loads(state.read_bytes()); hist=st['history']; k=len(hist)
            if any(not math.isfinite(q) for _,_,_,q,_ in st['rows']): raise ValueError(f'Non-finite legacy volume: {n}')
            if k>counts[n] or any(not math.isfinite(c) or not math.isfinite(t) or t<0 for c,t in hist): raise ValueError(f'Invalid legacy history: {n}')
            ins=load_instance(CONTEST/'data'/REFS[n]['group']/n); res=evaluate(*ins,st['rows']); cost=res['cost']
            if not res['feasible'] or not math.isfinite(cost) or not math.isfinite(st['cost']) or abs(cost-st['cost'])>1e-5 or (k and abs(hist[-1][0]-cost)>1e-5): raise ValueError(f'Invalid legacy state: {n}')
            return k
        marks=d/'receipts'; marks.mkdir(parents=True,exist_ok=True)
        finished=set()
        for n in REFS:
            file=marks/f'{n}.json'; p=paths(n)
            if file.exists(): self.receipt(file,identity(n),p); finished.add(n)
            elif p['state'].exists(): check_state(n,p['state']) # only solver-created partial progress, exact same immutable target
        if len(finished)<len(REFS):
            self.run(['bash','run.sh','--out',d,'--initial',base/'pilot/solutions','--targets',tgt,'--workers',self.plan['workers']],out/'legacy.log',base,'Legacy target run')
            if (d/'STOP').exists() or (out/'STOP').exists(): raise ValueError('Legacy run returned with STOP; not complete')
            for n in REFS:
                p=paths(n); k=check_state(n,p['state']); result=verified(n,p['output'])
                if k!=counts[n] or abs(result['cost']-json.loads(p['state'].read_bytes())['cost'])>1e-5: raise ValueError(f'Legacy target incomplete: {n} ({k}/{counts[n]})')
                file=marks/f'{n}.json'
                if n in finished: self.receipt(file,identity(n),p)
                else: self.seal(file,identity(n),p,cost=result['cost'])

    def stage(self,folder,tag,required,generate):
        target=folder/f'{tag}.csv';tmp=folder/f'{tag}.pending.csv'
        mark=(self.out/'receipts'/f'{tag}.done.json') if folder==self.out/'solutions' else folder/f'{tag}.done.json'
        if mark.exists():
            self.receipt(mark,required,{'csv':target});return target
        # Without a receipt the CSV is unpublished, even if a process died
        # after rename. Only this stage is regenerated; never seed from it.
        tmp.unlink(missing_ok=True);generate(tmp); result=verified(required['name'],tmp); tmp.replace(target)
        self.seal(mark,required,{'csv':target},cost=result['cost']); return target

    def one(self,name):
        out=self.out; folder=out/'cases'/name;folder.mkdir(parents=True,exist_ok=True);curr=None
        for i,st in enumerate(self.plan['recipes'][name]['stages']):
            if (out/'STOP').exists() or self.cancel.is_set(): raise RuntimeError('Replay stopped before case stage')
            if st['method']=='legacy': curr=out/'legacy/solutions'/f'{name}.csv';continue
            insig=filehash(curr) if curr is not None else signature(self.plan['raw'][name])
            identity=dict(name=name,index=i,method=st['method'],recipe=signature(st),input=insig)
            def solve(tmp):
                cmd=method_cmd(self.folders[st['sources']],st['method'],name,st['args'],tmp,curr)
                self.run(cmd,folder/f'{i}.log')
                if curr is not None: filehash(curr,insig)
                if (out/'STOP').exists() or self.cancel.is_set(): raise RuntimeError('Replay stopped during case stage')
            curr=self.stage(folder,i,identity,solve)
        if (out/'STOP').exists() or self.cancel.is_set(): raise RuntimeError('Replay stopped before final copy')
        dst=self.stage(out/'solutions',name,dict(name=name,stage='final',input=filehash(curr)),lambda tmp:shutil.copyfile(curr,tmp))
        r=verified(name,dst); cost=r['cost'];expected=self.plan['expected_cost'][name]; sha=filehash(dst)
        return dict(name=name,cost=cost,expected_cost=expected,cost_difference_pct=100*(cost/expected-1),tier=REFS[name]['tier'],score=round(float(REFS[name]['baseline'])/cost,5),
                    identical=sha==self.plan['recipes'][name]['sha256'],sha256=sha)

    def cases(self):
        names=self.plan['names']; results={}; (self.out/'solutions').mkdir(exist_ok=True)
        with cf.ThreadPoolExecutor(self.plan['workers']) as pool:
            pending={pool.submit(self.one,n):n for n in names}; deadline=time.monotonic()+PERIOD
            try:
                while pending:
                    done,_=cf.wait(pending,timeout=max(0,deadline-time.monotonic()),return_when=cf.FIRST_COMPLETED)
                    for f in done: results[pending.pop(f)]=f.result()
                    if time.monotonic()>=deadline:
                        print(f'Replay: {len(results)}/{len(names)} cases complete',flush=True);deadline=time.monotonic()+PERIOD
            except BaseException:
                self.cancel.set()
                for f in pending:f.cancel()
                raise
        return [results[n] for n in names]

    def report(self,rows):
        out=self.out; names=self.plan['names']; full=set(names)==set(REFS); expected=self.plan['expected_points']
        complete=out/'complete.json'; artifacts={f:out/f for f in (['results.json','summary.json','official.csv','score.txt'] if full else ['results.json','summary.json'])}
        if (out/'STOP').exists() or (out/'legacy/STOP').exists(): raise ValueError('STOP exists; replay not complete')
        if complete.exists():
            self.receipt(complete,'full' if full else 'sample',artifacts)
            if json.loads((out/'results.json').read_bytes())!=rows: raise ValueError('Completed report differs from stage outputs')
            summary=json.loads((out/'summary.json').read_bytes());print(json.dumps(summary,ensure_ascii=False),flush=True)
            if summary['within_tolerance'] is False: raise SystemExit('Outside 0.5% competition replay tolerance')
            return
        score=tier=diff=passed=None
        if full:
            self.run(['python3',CONTEST/'score.py','-s',out/'solutions','--csv',out/'official.csv.tmp'],out/'score.txt')
            scored=list(csv.DictReader((out/'official.csv.tmp').read_text().splitlines()))
            if len(scored)!=len(REFS) or {r['name'] for r in scored}!=set(REFS) or any(r['status']!='допустимо' for r in scored): raise ValueError('Invalid full replay')
            tier={t:statistics.mean(float(r['score']) for r in scored if r['tier']==t) for t in 'ABC'};score=100*statistics.mean(tier.values());diff=abs(score/expected-1);passed=diff<=.005
            (out/'official.csv.tmp').replace(out/'official.csv')
        summary=dict(manifest_sha256=self.sig,full=full,networks=len(rows),byte_identical=sum(r['identical'] for r in rows),expected_points=expected,points=score,
                     tier=tier,relative_difference=diff,within_tolerance=passed,tolerance=.005)
        atomic(out/'results.json',encoded(rows));atomic(out/'summary.json',encoded(summary))
        self.seal(complete,'full' if full else 'sample',artifacts)
        print(len(rows),'revalidated;',summary['byte_identical'],'byte identical',flush=True)
        if not full:
            for r in rows: print(f"{r['name']}: {r['expected_cost']:.5f} -> {r['cost']:.5f}; cost difference {r['cost_difference_pct']:+.5f}%")
        else:
            print(f'{expected:.5f} -> {score:.5f} points, difference {diff:.4%}',flush=True)
            if not passed: raise SystemExit('Outside 0.5% competition replay tolerance')


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('portfolio',type=Path);ap.add_argument('out',type=Path)
    ap.add_argument('--names',nargs='+',help='sample replay, not an official full score');ap.add_argument('--workers',type=int,default=2)
    ap.add_argument('--resume',action='store_true',help='resume only a matching, hash-verified replay directory')
    a=ap.parse_args(argv); names=a.names or list(REFS);out=a.out.resolve()
    if not set(names)<=set(REFS) or len(set(names))!=len(names) or not 1<=a.workers<=2: ap.error('Invalid names or worker limit (1-2)')
    if not a.resume and out.exists(): ap.error('Use a new empty run directory (or --resume for a matching replay)')
    if a.resume and not (out/'manifest.json').is_file(): ap.error('No resumable manifest; do not adopt unverified outputs')
    # Nothing is written before manifest inputs/environment are successfully read.
    plan=manifest(a.portfolio.resolve(),names,a.workers)
    if not a.resume: out.mkdir(parents=True)
    with (out/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB); path=out/'manifest.json'
        if a.resume:
            if read_document(path)!=plan: raise ValueError('Replay manifest mismatch; use original inputs, code, options and environment')
        else: document(path,plan)
        if (out/'STOP').exists(): raise ValueError('STOP exists; inspect before resume')
        job=Replay(out,lock,plan); print(f'Replay: {len(names)} cases, {a.workers} workers, {out}',flush=True)
        job.legacy();job.sources();rows=job.cases()
        # Bind the finished run to the same raw corpus, tools and configurations
        # used at launch (also detects changes during a long uninterrupted run).
        if manifest(a.portfolio.resolve(),names,a.workers)!=plan: raise ValueError('Inputs changed during replay')
        job.report(rows)

if __name__=='__main__':main()

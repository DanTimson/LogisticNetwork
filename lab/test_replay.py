"""Tiny replay reliability tests. Creates an isolated synthetic corpus and no real solver jobs."""
import contextlib
import csv
import fcntl
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import replay
import run


class ResumeTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup); self.p=Path(tmp.name)
        self.ct=self.p/'contest'; self.port=self.p/'portfolio'; self.out=self.p/'raw';self.port.mkdir()
        for f in ('contest/score.py','contest/validator.py','contest/pack_submission.py','lab/run.py','lab/replay.py','requirements.txt'):
            (self.p/f).parent.mkdir(exist_ok=True,parents=True);shutil.copyfile(run.ROOT/f,self.p/f)
        self.refs={name:dict(name=name,group='Toy',tier=t,baseline='10') for name,t in zip(('one','two','three'),'ABC')}
        with (self.ct/'reference_values.csv').open('w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=['name','group','tier','baseline']);w.writeheader();w.writerows(self.refs.values())
        for n in self.refs:
            d=self.ct/'data/Toy'/n;d.mkdir(parents=True)
            (d/'offices.csv').write_text('office_id,transfer_price,transfer_max\n0,1,1\n1,1,1\n')
            (d/'distance_matrix.csv').write_text('src,dst,price\n0,1,10\n1,0,9\n')
            (d/'reqs.csv').write_text('src,dst,volume\n0,1,2.25\n')
        # Two actual, very small subprocesses per case: raw generator then a
        # copying polisher. No winner CSV is present or read, by construction.
        paths={'toyraw':'toy/raw.py','toypol':'toy/pol.py'}; src=self.p/'frozen/toy';src.mkdir(parents=True)
        csvtext='src,dst,volume,path_nodes\n0,1,2.25,"[0, 1]"\n';self.csv=csvtext
        (src/'raw.py').write_text(f'import pathlib,sys; pathlib.Path(sys.argv[1]).write_text({csvtext!r})')
        (src/'pol.py').write_text('import sys,shutil;shutil.copyfile(sys.argv[2],sys.argv[1])')
        files={f:run.digest(self.p/'frozen'/f) for f in paths.values()};(self.p/'config.json').write_text(json.dumps({'sources':files}))
        self.rec={n:dict(sha256='intentionally-not-the-winner-hash',stages=[dict(method=m,args=[],sources='frozen',config='config.json') for m in paths]) for n in self.refs}
        self.winners='name,cost\none,10\ntwo,10\nthree,10\n'
        self.reset_port(); self.calls=[]
        self.patch(replay,'ROOT',self.p);self.patch(replay,'CONTEST',self.ct);self.patch(replay,'REFS',self.refs)
        self.patch(replay,'SRC',{**run.SRC,**paths});self.patch(run,'CONTEST',self.ct);self.patch(run,'REFS',self.refs)
        def cmd(snap,m,name,args,target,initial):
            self.calls.append((name,m));self.assertEqual(m=='toyraw',initial is None)
            if initial is not None:self.assertTrue(initial.is_relative_to(self.out))
            return [sys.executable,snap/paths[m],target,*([initial] if initial else [])]
        self.patch(replay,'method_cmd',cmd)

    def reset_port(self):
        (self.port/'recipes.json').write_text(json.dumps(self.rec));(self.port/'summary.json').write_text('{"points":100}')
        (self.port/'winners.csv').write_text(self.winners)

    def patch(self,obj,name,val):
        p=patch.object(obj,name,val);p.start();self.addCleanup(p.stop)

    def go(self,*args):
        with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
            return replay.main([str(self.port),str(self.out),'--workers','2',*args])

    def test_stage_interrupt_and_corruption(self):
        orig=replay.Replay.seal
        def fail(job,mark,identity,files,**extra):
            if mark.name=='1.done.json':raise InterruptedError('after CSV rename, before receipt')
            return orig(job,mark,identity,files,**extra)
        with patch.object(replay.Replay,'seal',fail),self.assertRaises(InterruptedError):self.go('--names','one')
        self.assertTrue((self.out/'cases/one/1.csv').exists());self.assertEqual(len(self.calls),2)
        with self.assertRaises(SystemExit):self.go('--names','one') # fresh-target protection
        with self.assertRaises(ValueError):self.go('--resume','--names','two') # manifest binds selection
        with (self.out/'lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):self.go('--resume','--names','one')
        self.go('--resume','--names','one'); self.assertEqual(self.calls,[('one','toyraw'),('one','toypol'),('one','toypol')])
        m=json.loads((self.out/'summary.json').read_bytes());self.assertIsNone(m['points']);self.assertFalse(m['full']);self.assertEqual(m['byte_identical'],0)
        self.go('--resume','--names','one');self.assertEqual(len(self.calls),3)
        raw=self.ct/'data/Toy/one/reqs.csv'; rawdata=raw.read_bytes(); raw.write_bytes(rawdata.replace(b'2.25',b'2.50'))
        with self.assertRaisesRegex(ValueError,'manifest mismatch'):self.go('--resume','--names','one')
        raw.write_bytes(rawdata)
        snap=self.out/'src-0/toy/raw.py'; original=snap.read_bytes(); snap.write_bytes(original+b'\n')
        with self.assertRaisesRegex(ValueError,'File changed'):self.go('--resume','--names','one')
        snap.write_bytes(original)
        p=self.out/'cases/one/0.csv';prev=p.read_bytes();p.write_bytes(prev+b' ')
        with self.assertRaisesRegex(ValueError,'File changed'):self.go('--resume','--names','one')
        p.write_bytes(prev);mark=self.out/'cases/one/0.done.json';doc=json.loads(mark.read_bytes());doc['data']['cost']+=1;mark.write_text(json.dumps(doc))
        with self.assertRaisesRegex(ValueError,'Corrupt receipt'):self.go('--resume','--names','one')

    def test_full_and_tolerance(self):
        self.go(); s=json.loads((self.out/'summary.json').read_bytes());self.assertTrue(s['full']);self.assertEqual(s['points'],100);self.assertTrue(s['within_tolerance'])
        self.assertEqual(len(self.calls),6);self.go('--resume');self.assertEqual(len(self.calls),6)
        (self.port/'summary.json').write_text('{"points":102}')
        with self.assertRaisesRegex(ValueError,'manifest mismatch'):self.go('--resume')
        self.out=self.p/'too-far'
        with self.assertRaisesRegex(SystemExit,'Outside'):self.go()
        self.assertFalse(json.loads((self.out/'summary.json').read_bytes())['within_tolerance'])
        with self.assertRaisesRegex(SystemExit,'Outside'):self.go('--resume')

    def test_legacy_partial_stop(self):
        self.refs={'one':self.refs['one']};self.patch(replay,'REFS',self.refs);self.patch(run,'REFS',self.refs)
        self.rec['one']['stages']=[dict(method='legacy',steps=2,sources=replay.LEGACY)];self.reset_port()
        arc=self.p/replay.LEGACY;arc.parent.mkdir(parents=True);arc.write_bytes(b'fake: no solutions')
        made=[]; hist=[[10,1.]]; stop=[]
        def fake(job,cmd,log,cwd=None,progress=None):
            spec=str(cmd[0:2]);made.append(spec)
            if cmd[0]=='tar':
                b=self.out/'legacy-src'
                for f in replay.RELS:(b/f).parent.mkdir(exist_ok=True,parents=True);(b/f).write_text('# synthetic code')
            elif 'pilot/reproduce.sh' in cmd:
                p=cwd/'pilot/solutions';p.mkdir();(p/'one.csv').write_text(self.csv)
            elif 'run.sh' in cmd:
                root=self.out/'legacy';(root/'state').mkdir(exist_ok=True);(root/'solutions').mkdir(exist_ok=True)
                state=root/'state/one.json'
                if state.exists(): self.assertEqual(json.loads(state.read_bytes())['history'],[[10,1.]])
                state.write_text(json.dumps(dict(rows=[[0,0,1,2.25,[0,1]]],cost=10.,history=hist)))
                (root/'solutions/one.csv').write_text(self.csv)
                if stop: (root/'STOP').touch()
            else:raise AssertionError(cmd)
        with patch.object(replay.Replay,'run',fake):
            stop.append(True)
            with self.assertRaisesRegex(ValueError,'STOP'):self.go('--names','one')
            with self.assertRaisesRegex(ValueError,'STOP'):self.go('--resume','--names','one')
            stop.clear();(self.out/'legacy/STOP').unlink()
            with self.assertRaisesRegex(ValueError,'target incomplete'):self.go('--resume','--names','one')
            # Keep a sample (no real score.py needed for fake single tier)
            self.patch(replay.Replay,'report',lambda job,rows: self.assertEqual(rows[0]['cost'],10))
            hist.append([10,1.]);self.go('--resume','--names','one');self.go('--resume','--names','one')
            self.assertEqual(sum('pilot/reproduce.sh' in c for c in made),1)
            self.assertEqual(sum('run.sh' in c for c in made),3)


if __name__=='__main__':unittest.main()

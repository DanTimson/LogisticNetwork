"""Wait for a frozen experiment and check that all planned receipts have been published."""
import argparse
import fcntl
import json
from pathlib import Path
from run import expand, digest


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('run',type=Path);a=p.parse_args()
    with (a.run/'lock').open('rb') as f:
        fcntl.flock(f,fcntl.LOCK_SH)
        plan=json.loads((a.run/'config.json').read_text())['plan']
        for arm,name in expand(plan):
            base=a.run/arm['label']; rec=json.loads((base/'runs'/f'{name}.json').read_text())
            if not rec['feasible'] or rec['sha256']!=digest(base/'solutions'/f'{name}.csv'):
                raise ValueError(f'Unvalidated or changed output: {name}')
if __name__=='__main__':main()

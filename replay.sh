#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$PWD/.venv/bin:$PATH"
test -f "${1:-work/summary.csv}"
if [[ -e replay ]]; then
    echo 'Move the previous replay directory before starting a fresh reproduction.' >&2
    exit 1
fi
mkdir -p replay/pilot
cp pilot/{run.py,search.cpp,polish.py,reproduce.sh} replay/pilot/
bash replay/pilot/reproduce.sh "$PWD/contest" > replay/pilot.log
bash run.sh --out replay --initial replay/pilot/solutions --targets "${1:-work/summary.csv}" --workers 2
python3 contest/score.py -s replay/solutions > replay/score.txt
tail -4 replay/score.txt
python3 - "${1:-work/summary.csv}" <<'PY'
import csv
import statistics
import sys

def score(path):
    with open(path) as f:
        rows = list(csv.DictReader(f))
    return 100 * statistics.mean(
        statistics.mean(float(row["ratio"]) for row in rows if row["tier"] == tier)
        for tier in "ABC"
    )

expected = score(sys.argv[1])
actual = score("replay/summary.csv")
difference = abs(actual / expected - 1)
print(f"Recorded {expected:.6f}, replay {actual:.6f}, relative difference {difference:.5%}")
if difference > 0.005:
    raise SystemExit("Outside the course reproduction tolerance")
PY

#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
contest=$(realpath "${1:?pass the official contest directory containing data/}")
cd "$(dirname "$0")"
python3 run.py "$contest"
python3 "$contest/score.py" -d "$contest/data" -s solutions --csv split_scores.csv > /dev/null
: > polish.log
for instance in "$contest"/data/Synthetic/10_nodes_* "$contest/data/Real_Graph/Denmark"; do
    start=$SECONDS
    python3 polish.py "$contest" "$instance" "solutions/${instance##*/}.csv" --nodes 16 >> polish.log
    echo "elapsed_seconds $((SECONDS-start))" >> polish.log
done
python3 "$contest/score.py" -d "$contest/data" -s solutions --csv scores.csv
python3 "$contest/pack_submission.py" -s solutions -o submission.py

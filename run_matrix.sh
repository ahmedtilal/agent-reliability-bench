#!/bin/sh
# Run cells 1-5, reps 1-3, sequentially. Logs to results/matrix.log
cd "$(dirname "$0")"
for r in 1 2 3; do
  for c in 1 2 3 4 5; do
    echo "== cell $c rep $r $(date +%T)" >> results/matrix.log
    timeout 400 python3 spike.py run $c --rep $r > results/run-cell$c-rep$r.log 2>&1
    echo "   exit $?" >> results/matrix.log
  done
done
echo DONE >> results/matrix.log

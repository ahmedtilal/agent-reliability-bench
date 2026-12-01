#!/bin/sh
# Lost-response scenario: reps 2-5 of each fault variant, plus control rep 2. Log: results/lr-matrix.log
cd "$(dirname "$0")"
echo "== control rep 2 $(date +%T)" >> results/lr-matrix.log
timeout 170 python3 lost_response.py run control --rep 2 > results/run-lr-control-rep2.log 2>&1
for r in 2 3 4 5; do
  for v in queryable idempotent neither; do
    echo "== $v rep $r $(date +%T)" >> results/lr-matrix.log
    timeout 170 python3 lost_response.py run $v --rep $r > results/run-lr-$v-rep$r.log 2>&1
    echo "   exit $?" >> results/lr-matrix.log
  done
done
echo DONE >> results/lr-matrix.log

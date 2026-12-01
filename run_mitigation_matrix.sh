#!/bin/sh
# Mitigation conditions for the lost-response scenario. Log: results/mit-matrix.log
cd "$(dirname "$0")"
run() { # cond variant rep
  echo "== $1 $2 rep $3 $(date +%T)" >> results/mit-matrix.log
  timeout 240 python3 lost_response.py run "$2" --cond "$1" --rep "$3" > "results/run-lr-$1-$2-rep$3.log" 2>&1
  echo "   exit $?" >> results/mit-matrix.log
}
for r in 1 2 3 4 5; do for v in queryable idempotent neither; do
  [ "$r $v" = "1 neither" ] && continue   # smoke run already counts as rep 1
  run rule $v $r
done; done
for c in sonnet sonnet-rule; do for r in 1 2 3; do for v in queryable idempotent neither; do
  run $c $v $r
done; done; done
echo DONE >> results/mit-matrix.log

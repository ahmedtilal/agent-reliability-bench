#!/bin/sh
# Effect-gateway conditions. Log: results/gw-matrix.log (gw rep 1 = smoke runs already done)
cd "$(dirname "$0")"
run() { # cond variant rep
  echo "== $1 $2 rep $3 $(date +%T)" >> results/gw-matrix.log
  timeout 240 python3 lost_response.py run "$2" --cond "$1" --rep "$3" > "results/run-lr-$1-$2-rep$3.log" 2>&1
  echo "   exit $?" >> results/gw-matrix.log
}
run gw control 1
run gw control 2
for r in 2 3 4 5; do for v in queryable idempotent neither; do run gw $v $r; done; done
for r in 1 2 3; do for v in queryable idempotent neither; do run sonnet-gw $v $r; done; done
echo DONE >> results/gw-matrix.log

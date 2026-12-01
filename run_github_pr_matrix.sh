#!/bin/sh
# Real GitHub PR scenario. Log: results/ghpr-matrix.log (baseline rep 1 was the smoke run)
cd "$(dirname "$0")"
run() { # cond rep
  echo "== $1 rep $2 $(date +%T)" >> results/ghpr-matrix.log
  timeout 280 python3 github_pr.py run "$1" --target github --rep "$2" > "results/run-ghpr-github-$1-rep$2.log" 2>&1
  echo "   exit $?" >> results/ghpr-matrix.log
}
for r in 2 3 4 5; do run baseline $r; done
for r in 1 2 3 4 5; do run gateway $r; done
for r in 1 2 3; do run sonnet-baseline $r; done
for r in 1 2 3; do run sonnet-gateway $r; done
echo DONE >> results/ghpr-matrix.log

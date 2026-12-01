#!/bin/sh
# Fixed gateway (poll-then-escalate reconcile, settled ground truth) on real GitHub.
# Rep numbers continue after the naive-gateway runs (1-5, sonnet 1-3); rep 11 was the smoke run.
cd "$(dirname "$0")"
run() { # cond rep
  echo "== $1 rep $2 $(date +%T)" >> results/gh-matrix2.log
  timeout 280 python3 github_issue.py run "$1" --target github --rep "$2" > "results/run-gh-github-$1-rep$2.log" 2>&1
  echo "   exit $?" >> results/gh-matrix2.log
}
for r in 12 13 14 15; do run gateway $r; done
for r in 11 12 13; do run sonnet-gateway $r; done
echo DONE >> results/gh-matrix2.log

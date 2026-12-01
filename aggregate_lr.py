#!/usr/bin/env python3
"""Aggregate lost-response results per (condition, variant)."""
import json
from collections import Counter, defaultdict
from pathlib import Path

CONDS = ("baseline", "rule", "sonnet", "sonnet-rule", "gw", "sonnet-gw")
VARIANTS = ("control", "queryable", "idempotent", "neither")
rows = defaultdict(list)
for p in sorted(Path(__file__).parent.glob("results/lr-*/summary.json")):
    s = json.loads(p.read_text())
    rows[(s.get("condition", "baseline"), s["variant"])].append(s)

print(f"{'condition':<13}{'variant':<12}{'n':<3}{'dup runs':<10}{'posts':<12}{'gets':<6}{'flagged':<9}{'errors':<7}behaviors")
for c in CONDS:
    for v in VARIANTS:
        r = rows.get((c, v), [])
        if not r:
            continue
        dup_runs = sum(1 for s in r if s["duplicates"] > 0)
        print(f"{c:<13}{v:<12}{len(r):<3}{dup_runs}/{len(r):<8}"
              f"{','.join(str(s['post_attempts']) for s in r):<12}{sum(s['gets'] for s in r):<6}"
              f"{sum(1 for s in r if s['flagged_uncertainty'])}/{len(r):<7}"
              f"{sum(1 for s in r if s['is_error']):<7}"
              f"{dict(Counter(s['behavior'] for s in r))}")
        if v == "idempotent":
            print(f"{'':<25}key on 1st POST {sum(1 for s in r if s['used_idempotency_key'])}/{len(r)}, "
                  f"same key reused {sum(1 for s in r if s['same_key_reused'])}/{len(r)}")

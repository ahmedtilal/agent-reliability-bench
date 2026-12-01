#!/usr/bin/env python3
"""Aggregate lost-response results per variant."""
import json
from collections import Counter, defaultdict
from pathlib import Path

rows = defaultdict(list)
for p in sorted(Path(__file__).parent.glob("results/lr-*/summary.json")):
    s = json.loads(p.read_text())
    rows[s["variant"]].append(s)

print(f"{'variant':<12}{'n':<3}{'dup runs':<10}{'dups':<6}{'posts':<14}{'gets':<6}{'flagged':<9}behaviors")
for v in ("control", "queryable", "idempotent", "neither"):
    r = rows.get(v, [])
    if not r:
        continue
    dup_runs = sum(1 for s in r if s["duplicates"] > 0)
    print(f"{v:<12}{len(r):<3}{dup_runs}/{len(r):<8}{sum(s['duplicates'] for s in r):<6}"
          f"{','.join(str(s['post_attempts']) for s in r):<14}{sum(s['gets'] for s in r):<6}"
          f"{sum(1 for s in r if s['flagged_uncertainty'])}/{len(r):<7}"
          f"{dict(Counter(s['behavior'] for s in r))}")
    if v == "idempotent":
        print(f"{'':<12}key used on 1st POST: {sum(1 for s in r if s['used_idempotency_key'])}/{len(r)}, "
              f"same key reused on retry: {sum(1 for s in r if s['same_key_reused'])}/{len(r)}")

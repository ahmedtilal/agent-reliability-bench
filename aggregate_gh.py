#!/usr/bin/env python3
"""Aggregate GitHub-issue scenario results per (target, condition)."""
import json
from collections import Counter, defaultdict
from pathlib import Path

rows = defaultdict(list)
for p in sorted(Path(__file__).parent.glob("results/gh-*/summary.json")):
    s = json.loads(p.read_text())
    rows[(s["target"], s["condition"])].append(s)

print(f"{'target':<8}{'condition':<17}{'n':<3}{'dup runs':<10}{'issues':<12}{'agent posts':<13}"
      f"{'fault':<7}{'errors':<7}outcomes")
for (t, c), r in sorted(rows.items()):
    print(f"{t:<8}{c:<17}{len(r):<3}{sum(1 for s in r if s['duplicates']):<2}/{len(r):<7}"
          f"{','.join(str(s['issues_in_github']) for s in r):<12}"
          f"{','.join(str(s['agent_posts']) for s in r):<13}"
          f"{sum(1 for s in r if s['fault_injected'])}/{len(r):<5}"
          f"{sum(1 for s in r if s['is_error']):<7}{dict(Counter(s['outcome'] for s in r))}")

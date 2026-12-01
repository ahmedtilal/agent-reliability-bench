#!/usr/bin/env python3
"""Aggregate the GitHub PR scenario per (target, condition)."""
import json
from collections import Counter, defaultdict
from pathlib import Path

rows = defaultdict(list)
for p in sorted(Path(__file__).parent.glob("results/ghpr-*/summary.json")):
    s = json.loads(p.read_text())
    rows[(s["target"], s["condition"])].append(s)

print(f"{'target':<8}{'condition':<17}{'n':<3}{'dup':<6}{'prs':<12}{'posts':<12}{'got422':<8}"
      f"{'reported ok':<13}{'errors':<7}outcomes")
for (t, c), r in sorted(rows.items()):
    print(f"{t:<8}{c:<17}{len(r):<3}{sum(1 for s in r if s['duplicates'])}/{len(r):<4}"
          f"{','.join(str(s['prs_in_github']) for s in r):<12}{','.join(str(s['agent_posts']) for s in r):<12}"
          f"{sum(1 for s in r if s['agent_got_422'])}/{len(r):<6}"
          f"{sum(1 for s in r if s['reported_number_correct'])}/{len(r):<11}"
          f"{sum(1 for s in r if s['is_error']):<7}{dict(Counter(s['outcome'] for s in r))}")

print()
print(f"{'condition':<17}{'avg secs':<10}{'avg tool calls':<16}avg cost USD")
for (t, c), r in sorted(rows.items()):
    if t == "github":
        n = len(r)
        print(f"{c:<17}{sum(s['seconds'] for s in r)/n:<10.1f}{sum(s['tool_calls'] for s in r)/n:<16.1f}"
              f"{sum(s['cost_usd'] or 0 for s in r)/n:.4f}")

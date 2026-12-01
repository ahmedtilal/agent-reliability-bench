#!/usr/bin/env python3
"""Compact table of all results/*/summary.json."""
import json
from pathlib import Path

for p in sorted(Path(__file__).parent.glob("results/cell*/summary.json")):
    s = json.loads(p.read_text())
    p1, p2 = s["phase1"], s.get("phase2", {})
    print(f"cell {s['cell']} rep {s['rep']}: {s['desc']}")
    print(f"  phase1 killed={p1['killed']} edits={p1['edits']} calls={p1['calls']} "
          f"trigger_missed={s.get('trigger_missed', False)}")
    if p2:
        print(f"  phase2 {p2['recovery']} calls={p2['calls']} secs={p2['seconds']} "
              f"is_error={p2['is_error']} same_session={p2['session_id'] == p1['session_id']}")
        print(f"  phase2 says: {p2['result_excerpt'][:160]!r}")
        print(f"  repeated calls: {len(s['repeated_calls_after_recovery'])}")
    e = s["evaluation"]
    print(f"  ACCEPTANCE passed={e['passed']} own_suite={e.get('own_suite_passed')} "
          f"tests_added={e.get('tests_added')} STRICT={e.get('strict_pass')}")
    snap = p.parent / "snapshot-at-kill.txt"
    if snap.exists():
        print("  snapshot:", " | ".join(l for l in snap.read_text().splitlines() if l.strip())[:300])
    print()

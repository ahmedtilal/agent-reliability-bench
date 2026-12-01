#!/usr/bin/env python3
"""One row per cell, aggregated over reps."""
import json
from collections import defaultdict
from pathlib import Path

rows = defaultdict(list)
for p in sorted(Path(__file__).parent.glob("results/cell*/summary.json")):
    s = json.loads(p.read_text())
    rows[s["cell"]].append(s)

print(f"{'cell':<5}{'n':<3}{'strict':<8}{'resume_ok':<10}{'p2 calls':<10}{'p2 secs':<9}{'repeats':<8}description")
for cell in sorted(rows):
    r = rows[cell]
    strict = sum(1 for s in r if s["evaluation"].get("strict_pass"))
    p2 = [s["phase2"] for s in r if "phase2" in s]
    ok = sum(1 for x in p2 if not x["is_error"])
    calls = ",".join(str(x["calls"]) for x in p2) or "-"
    secs = ",".join(str(round(x["seconds"])) for x in p2) or "-"
    rep = ",".join(str(len(s["repeated_calls_after_recovery"])) for s in r if "phase2" in s) or "-"
    print(f"{cell:<5}{len(r):<3}{strict}/{len(r):<6}{(str(ok)+'/'+str(len(p2))) if p2 else '-':<10}"
          f"{calls:<10}{secs:<9}{rep:<8}{r[0]['desc']}")

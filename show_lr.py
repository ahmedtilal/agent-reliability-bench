#!/usr/bin/env python3
"""Show request log + final text for one run: python3 show_lr.py lr-idempotent-rep1"""
import json
import sys
from pathlib import Path

s = json.loads((Path(__file__).parent / "results" / sys.argv[1] / "summary.json").read_text())
for r in s["requests"]:
    print(r)
print(s["final_text"][:600])

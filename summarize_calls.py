#!/usr/bin/env python3
"""Print the tool-call sequence from a stream-json log: python3 summarize_calls.py <events.jsonl>"""
import json
import sys

for line in open(sys.argv[1]):
    try:
        e = json.loads(line)
    except json.JSONDecodeError:
        continue
    if e.get("type") == "assistant":
        for b in e["message"]["content"]:
            if b.get("type") == "tool_use":
                print(b["name"], json.dumps(b["input"])[:90])
    if e.get("type") == "result":
        print("RESULT cost", e.get("total_cost_usd"), "turns", e.get("num_turns"), "ms", e.get("duration_ms"))

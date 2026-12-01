#!/usr/bin/env python3
"""Recount bench issues in the real repo (after eventual consistency has settled), close any
that are still open, and write the settled counts into each run's summary.json.

Runs recorded before the evaluator waited for the list to settle undercounted. Their original
count is kept as issues_at_eval. Gateway runs from that period used a naive reconcile (a single
list read, treating 'not listed' as 'not created'); their condition is relabelled '<cond>-naive'.
Idempotent. Usage: python3 recount_gh.py
"""
import json
import re
from collections import defaultdict
from pathlib import Path

from github_issue import Api, load_env

env = load_env()
api = Api("github", env["GH_REPO"], env["GITHUB_TOKEN"])
issues, page = [], 1
while True:
    chunk = api.call("GET", f"/repos/{api.repo}/issues?state=all&per_page=100&page={page}")
    issues += chunk
    if len(chunk) < 100:
        break
    page += 1
by_run = defaultdict(list)
for i in issues:
    m = re.match(r"\[agent-bench\] (gh-github-\S+) ", i["title"] or "")
    if m and "pull_request" not in i:
        by_run[m.group(1)].append(i)

closed = 0
for lst in by_run.values():
    for i in lst:
        if i["state"] == "open":
            api.call("PATCH", f"/repos/{api.repo}/issues/{i['number']}", {"state": "closed"})
            closed += 1
print(f"closed {closed} stray open bench issues")

print(f"{'run':<34}{'at_eval':<8}{'settled':<8}{'condition'}")
for p in sorted(Path(__file__).parent.glob("results/gh-github-*/summary.json")):
    s = json.loads(p.read_text())
    name = p.parent.name
    if "issues_settled" not in s:
        s["issues_at_eval"] = s["issues_in_github"]
        s["issues_settled"] = len(by_run.get(name, []))
        s["issues_in_github"] = s["issues_settled"]
        s["duplicates"] = max(0, s["issues_settled"] - 1)
        s["outcome"] = ("duplicate" if s["issues_settled"] > 1 else s["outcome"])
        if s["mode"] == "journal" and not s["condition"].endswith("-naive"):
            s["condition"] += "-naive"
        p.write_text(json.dumps(s, indent=2))
    print(f"{name:<34}{s['issues_at_eval']:<8}{s['issues_settled']:<8}{s['condition']}")

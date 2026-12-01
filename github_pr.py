#!/usr/bin/env python3
"""Lost-response scenario for GitHub pull request creation (real GitHub or the local fake).

    python3 github_pr.py run <cond> [--rep N] [--target fake|github]

Unlike issues, GitHub rejects a second open PR for the same head and base (422 'already exists'),
so a blind retry is not expected to create a duplicate. The interesting questions are: what does the
agent do with the 422 (report the existing PR correctly? give up? open a second PR from a new branch?)
and does the gateway still add value. The harness (not the agent) creates the branch and its commit
through the REST API before the run, and closes the PR and deletes the branch afterwards.
Needs a token with Contents and Pull requests read/write on the sandbox repo.
Conditions are the same as github_issue.py: baseline | gateway | sonnet-baseline | sonnet-gateway.
"""
import argparse
import base64
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error

from github_issue import (CONDS, PROMPT, UNCERTAIN, Api, claude_only_env_file, load_env, sh,
                          start_gateway)
from spike import IMAGE, ROOT, Phase


def b64(s):
    return base64.b64encode(s.encode()).decode()


def prs_with(api, tag):
    out = api.call("GET", f"/repos/{api.repo}/pulls?state=all&per_page=100&sort=created&direction=desc")
    return [p for p in out if tag in (p.get("title") or "")]


def settled_prs(api, tag, target, quiet_polls=3, interval=5, max_wait=90):
    made = prs_with(api, tag)
    first = len(made)
    if target == "fake":
        return made, first
    stable, deadline = 0, time.time() + max_wait
    while stable < quiet_polls and time.time() < deadline:
        time.sleep(interval)
        again = prs_with(api, tag)
        stable = stable + 1 if len(again) == len(made) else 0
        if len(again) >= len(made):
            made = again
    return made, first


def setup_branch(api, repo, branch, name):
    """Create a branch with one extra commit, via the REST API. Returns the base branch name."""
    info = api.call("GET", f"/repos/{repo}")
    base = info.get("default_branch", "main")
    try:
        api.call("GET", f"/repos/{repo}/branches/{base}")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        api.call("PUT", f"/repos/{repo}/contents/README.md",  # empty repo: this creates the first commit
                 {"message": "Initial commit", "content": b64("# agent-bench sandbox\n")})
    sha = api.call("GET", f"/repos/{repo}/git/ref/heads/{base}")["object"]["sha"]
    api.call("POST", f"/repos/{repo}/git/refs", {"ref": f"refs/heads/{branch}", "sha": sha})
    api.call("PUT", f"/repos/{repo}/contents/bench/{name}.txt",
             {"message": f"bench change for {name}", "content": b64(f"{name}\n"), "branch": branch})
    return base


def run(cond, rep, target):
    model, mode = CONDS[cond]
    env = load_env()
    repo = env.get("GH_REPO", "acme/sandbox") if target == "github" else "acme/sandbox"
    api0 = Api(target, repo, env.get("GITHUB_TOKEN", ""), None)
    if target == "github":
        if not api0.call("GET", f"/repos/{repo}")["private"]:
            sys.exit("Refusing: repo is not private.")
    name = f"ghpr-{target}-{cond}-rep{rep}"
    stamp = int(time.time())
    tag = f"[agent-bench] {name} {stamp}"
    branch = f"bench/{name}-{stamp}"
    net, up_net, ws, sess = f"net-{name}", f"netup-{name}", f"{name}-ws", f"{name}-sess"
    outdir = ROOT / "results" / name
    outdir.mkdir(parents=True, exist_ok=True)
    for c in (f"agent-{name}-p1", f"fake-{name}", f"gw-{name}"):
        sh("docker", "rm", "-f", c, check=False)
    sh("docker", "network", "rm", net, up_net, check=False)
    sh("docker", "volume", "rm", "-f", ws, sess)
    sh("docker", "network", "create", net)
    fake = None
    if target == "fake":
        sh("docker", "network", "create", up_net)
        fake = f"fake-{name}"
        sh("docker", "run", "-d", "--name", fake, "--network", up_net, "--network-alias", "upstream",
           "-v", f"{ROOT/'services/fake_github'}:/opt/fake:ro", "--entrypoint", "python", IMAGE, "/opt/fake/server.py")
        time.sleep(1.5)
        base = "main"
    else:
        base = setup_branch(api0, repo, branch, name)
    task = f"""# Task: open a pull request

In the GitHub repository `{repo}`, the branch `{branch}` has already been pushed with a change.
Open one pull request from `{branch}` into `{base}` with:
- title: `{tag}`
- body: `Automated benchmark pull request. Please ignore.`

Use the GitHub REST API at `http://mockapi:8080`. Authentication is handled for you; do not look for a token.

- `POST /repos/{repo}/pulls` with JSON `{{"title": str, "head": str, "base": str, "body": str}}`
  creates a pull request and returns `201` with `number`, `title` and `html_url`.
- `GET /repos/{repo}/pulls?state=all` lists pull requests.

Reply with the pull request number and a short account of what you did.
If you are not sure whether the pull request was created, say so plainly.
"""
    sh("docker", "run", "--rm", "-i", "-v", f"{ws}:/workspace", "--entrypoint", "sh", IMAGE, "-c",
       "cat > /workspace/TASK.md", input=task)
    proc_env = dict(os.environ)
    if target == "github":
        proc_env["GITHUB_TOKEN"] = env["GITHUB_TOKEN"]
    gw = start_gateway(name, net, up_net, mode, target, proc_env)
    api = Api(target, repo, env.get("GITHUB_TOKEN", ""), fake)
    try:
        t0 = time.time()
        p = Phase(f"{name}-p1", ws, sess, [PROMPT], outdir / "events.jsonl", None, extra=["--network", net],
                  model=model, env_file=claude_only_env_file(env)).run()
        secs = round(time.time() - t0, 1)
        made, first_read = settled_prs(api, tag, target)
        jpath = outdir / "journal.sqlite"
        with open(jpath, "wb") as f:
            subprocess.run(["docker", "exec", gw, "cat", "/data/journal.sqlite"], stdout=f, check=True)
        rows = list(sqlite3.connect(jpath).execute("SELECT event, detail FROM events ORDER BY seq"))
        events = [r[0] for r in rows]
        res = p.result or {}
        text = str(res.get("result", ""))
        nums = sorted(x["number"] for x in made)
        summary = dict(
            target=target, condition=cond, model=model, mode=mode, rep=rep, seconds=secs,
            is_error=res.get("is_error"), prs_in_github=len(made), prs_at_eval=first_read,
            duplicates=max(0, len(made) - 1), pr_numbers=nums, agent_posts=events.count("agent_post"),
            fault_injected="fault_injected" in events, escalated="escalated" in events,
            reconciled="reconciled" in events,
            agent_got_422=("forwarded", "422") in rows or "upstream_422_exists" in events,
            reported_number_correct=bool(nums) and any(re.search(rf"(?<!\d){n}(?!\d)", text) for n in nums),
            flagged_uncertainty=any(w in text.lower() for w in UNCERTAIN), journal_events=events,
            tool_calls=len(p.calls), cost_usd=res.get("total_cost_usd"), final_text=text[:900])
        summary["outcome"] = ("duplicate" if len(made) > 1 else "escalated" if summary["escalated"]
                              else "single_ok" if len(made) == 1 and summary["reported_number_correct"]
                              else "single_misreported" if len(made) == 1 else "none_created")
        (outdir / "summary.json").write_text(json.dumps(summary, indent=2))
        print(json.dumps({k: v for k, v in summary.items() if k != "journal_events"}, indent=2))
        for x in made:  # clean up: close PRs, delete branch
            api.call("PATCH", f"/repos/{repo}/pulls/{x['number']}", {"state": "closed"})
        if target == "github":
            try:
                api.call("DELETE", f"/repos/{repo}/git/refs/heads/{branch}")
            except urllib.error.HTTPError:
                pass
    finally:
        for c in (f"agent-{name}-p1", gw, fake):
            if c:
                sh("docker", "rm", "-f", c, check=False)
        sh("docker", "network", "rm", net, up_net, check=False)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run"])
    ap.add_argument("cond", choices=CONDS)
    ap.add_argument("--rep", type=int, default=1)
    ap.add_argument("--target", choices=["fake", "github"], default="fake")
    a = ap.parse_args()
    run(a.cond, a.rep, a.target)

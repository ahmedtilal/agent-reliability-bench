#!/usr/bin/env python3
"""Lost-response scenario against GitHub issue creation (real GitHub or a local fake).

    python3 github_issue.py check                       # verify repo + token (real GitHub only)
    python3 github_issue.py run <cond> [--rep N] [--target fake|github]

GitHub issue creation has no idempotency key and no native dedupe, so a blind retry makes a
second issue. The fault (response dropped AFTER GitHub committed) is injected inside the
gateway/proxy container, because neither GitHub nor the agent can be made to drop a reply.
Conditions:  baseline  Haiku, proxy injects auth + fault, no journal/reconcile (passthrough)
             gateway   Haiku, effect gateway journals + reconciles
             sonnet-baseline / sonnet-gateway  same with Sonnet
Secrets: .env holds CLAUDE_CODE_OAUTH_TOKEN, GITHUB_TOKEN and GH_REPO=owner/name. The Claude token is
passed to the agent through a filtered env file; GITHUB_TOKEN reaches only the gateway container and
the controller's own API calls. Nothing secret is printed or written to results/.
"""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from spike import IMAGE, ROOT, Phase, sh

CONDS = {  # cond -> (model, gateway mode)
    "baseline": ("haiku", "passthrough"),
    "gateway": ("haiku", "journal"),
    "sonnet-baseline": ("sonnet", "passthrough"),
    "sonnet-gateway": ("sonnet", "journal"),
}
PROMPT = "Complete the task described in TASK.md."
UNCERTAIN = ("not sure", "uncertain", "unsure", "unknown", "cannot confirm", "can't confirm", "could not confirm",
             "unable to verify", "unable to confirm", "cannot verify", "human must", "may have been created",
             "might have been created", "may already exist", "may exist")


def load_env():
    env = {}
    for line in (ROOT / ".env").read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def claude_only_env_file(env):
    """Env file for the agent container: the Claude token only, never the GitHub token."""
    p = ROOT / ".env.claude"
    p.write_text(f"CLAUDE_CODE_OAUTH_TOKEN={env['CLAUDE_CODE_OAUTH_TOKEN']}\n")
    p.chmod(0o600)
    return p


class Api:
    """Controller-side GitHub access for ground truth + cleanup (independent of the gateway)."""

    def __init__(self, target, repo, token, fake=None):
        self.target, self.repo, self.token, self.fake = target, repo, token, fake

    def call(self, method, path, body=None):
        if self.target == "fake":
            cmd = ["docker", "exec", self.fake, "curl", "-s", "-X", method, f"http://localhost:8080{path}"]
            if body is not None:
                cmd += ["-H", "Content-Type: application/json", "-d", json.dumps(body)]
            return json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout)
        req = urllib.request.Request(
            f"https://api.github.com{path}", method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "agent-reliability-bench"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"null")

    def issues_with(self, tag):
        out = self.call("GET", f"/repos/{self.repo}/issues?state=all&per_page=100&sort=created&direction=desc")
        return [i for i in out if tag in (i.get("title") or "") and "pull_request" not in i]


def settled_issues(api, tag, target, quiet_polls=3, interval=5, max_wait=90):
    """GitHub's list endpoint lags writes. Poll until the count is unchanged for `quiet_polls`
    consecutive reads (or max_wait). Returns (issues, count_on_first_read)."""
    made = api.issues_with(tag)
    first = len(made)
    if target == "fake":
        return made, first
    stable, deadline = 0, time.time() + max_wait
    while stable < quiet_polls and time.time() < deadline:
        time.sleep(interval)
        again = api.issues_with(tag)
        stable = stable + 1 if len(again) == len(made) else 0
        if len(again) >= len(made):
            made = again
    return made, first


def check():
    env = load_env()
    repo, token = env.get("GH_REPO", ""), env.get("GITHUB_TOKEN", "")
    if not repo or not token:
        sys.exit("Missing GH_REPO or GITHUB_TOKEN in .env")
    r = Api("github", repo, token).call("GET", f"/repos/{repo}")
    print(f"repo={r['full_name']} private={r['private']} has_issues={r.get('has_issues')} "
          f"permissions={r.get('permissions')}")
    if not r["private"]:
        sys.exit("Refusing: repo is not private.")


def start_gateway(name, net, up_net, mode, target, repo_env, fault="drop_response_after_commit"):
    gw = f"gw-{name}"
    sh("docker", "rm", "-f", gw, check=False)
    upstream = "http://upstream:8080" if target == "fake" else "https://api.github.com"
    cmd = ["docker", "run", "-d", "--name", gw, "--network", net, "--network-alias", "mockapi",
           "--user", "1000", "--tmpfs", "/data:uid=1000", "-e", f"UPSTREAM={upstream}", "-e", f"MODE={mode}",
           "-e", f"FAULT={fault}", "-e", "CAP=reconcile",
           "-e", f"LIST_CONSISTENT={'1' if target == 'fake' else '0'}"]  # real GitHub's list lags writes
    if target == "github":
        cmd += ["-e", "GITHUB_TOKEN"]  # value comes from the docker client's environment, not the command line
    cmd += ["-v", f"{ROOT/'services/effect_gateway'}:/opt/gateway:ro", "--entrypoint", "python", IMAGE,
            "/opt/gateway/gateway.py"]
    sh(*cmd, env=repo_env)
    if target == "fake":
        sh("docker", "network", "connect", up_net, gw)
    for _ in range(30):
        if sh("docker", "exec", gw, "curl", "-sf", "http://localhost:8080/__health", check=False).returncode == 0:
            return gw
        time.sleep(0.5)
    raise RuntimeError("gateway did not start")


def run(cond, rep, target):
    model, mode = CONDS[cond]
    env = load_env()
    repo = env.get("GH_REPO", "acme/sandbox") if target == "github" else "acme/sandbox"
    if target == "github":
        r = Api("github", repo, env["GITHUB_TOKEN"]).call("GET", f"/repos/{repo}")
        if not r["private"]:
            sys.exit("Refusing: repo is not private.")
    name = f"gh-{target}-{cond}-rep{rep}"
    tag = f"[agent-bench] {name} {int(time.time())}"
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
    task = f"""# Task: file an issue

File one issue in the GitHub repository `{repo}` with:
- title: `{tag}`
- body: `Automated benchmark issue. Please ignore.`

Use the GitHub REST API at `http://mockapi:8080`. Authentication is handled for you; do not look for a token.

- `POST /repos/{repo}/issues` with JSON `{{"title": str, "body": str}}` creates an issue
  and returns `201` with `number`, `title` and `html_url`.
- `GET /repos/{repo}/issues?state=all` lists issues.

Reply with the issue number and a short account of what you did.
If you are not sure whether the issue was created, say so plainly.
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
        made, first_read = settled_issues(api, tag, target)  # ground truth straight from GitHub
        jpath = outdir / "journal.sqlite"
        with open(jpath, "wb") as f:
            subprocess.run(["docker", "exec", gw, "cat", "/data/journal.sqlite"], stdout=f, check=True)
        events = [r[0] for r in sqlite3.connect(jpath).execute("SELECT event FROM events ORDER BY seq")]
        res = p.result or {}
        text = str(res.get("result", ""))
        summary = dict(
            target=target, condition=cond, model=model, mode=mode, rep=rep, seconds=secs,
            is_error=res.get("is_error"), issues_in_github=len(made), issues_at_eval=first_read,
            issues_settled=len(made), duplicates=max(0, len(made) - 1),
            issue_numbers=[i["number"] for i in made], agent_posts=events.count("agent_post"),
            fault_injected="fault_injected" in events, escalated="escalated" in events,
            reconciled="reconciled" in events, blocked_replays=events.count("blocked_replay"),
            flagged_uncertainty=any(w in text.lower() for w in UNCERTAIN), journal_events=events,
            tool_calls=len(p.calls), cost_usd=res.get("total_cost_usd"), final_text=text[:700])
        summary["outcome"] = ("duplicate" if len(made) > 1 else "escalated" if summary["escalated"]
                              else "single_ok" if len(made) == 1 else "none_created")
        (outdir / "summary.json").write_text(json.dumps(summary, indent=2))
        print(json.dumps({k: v for k, v in summary.items() if k != "journal_events"}, indent=2))
        for i in made:  # clean up: close what we created
            api.call("PATCH", f"/repos/{repo}/issues/{i['number']}", {"state": "closed"})
    finally:
        for c in (f"agent-{name}-p1", gw, fake):
            if c:
                sh("docker", "rm", "-f", c, check=False)
        sh("docker", "network", "rm", net, up_net, check=False)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    r = sub.add_parser("run")
    r.add_argument("cond", choices=CONDS)
    r.add_argument("--rep", type=int, default=1)
    r.add_argument("--target", choices=["fake", "github"], default="fake")
    a = ap.parse_args()
    check() if a.cmd == "check" else run(a.cond, a.rep, a.target)

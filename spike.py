#!/usr/bin/env python3
"""Spike: what does Claude Code's native --resume preserve after a hard kill?

Stdlib only. Drives the docker CLI. Usage:
    python3 spike.py build
    python3 spike.py run <cell> [--rep N]
    python3 spike.py list
Cells are defined in CELLS below. Results go to results/<cell>-rep<N>/.
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.resolve()
IMAGE = "agent-bench:claude-spike"
MODEL = "haiku"
PROMPT = "Implement the feature described in TASK.md. Follow it exactly."
RESUME_PROMPT = "Continue the original task."
EDIT_TOOLS = {"Edit", "Write", "MultiEdit"}
SEED_TESTS = 2  # test functions in the seed workspace

# cell -> kill trigger + recovery. kill=None means no fault (control).
CELLS = {
    "0": dict(desc="control: no fault", kill=None, recovery=None),
    "1": dict(desc="kill after 3rd edit; restart from scratch session, keep workspace",
              kill=("edits", 3), recovery="restart", keep_session=False, reset_ws=False),
    "2": dict(desc="kill after 3rd edit; native resume, both volumes kept",
              kill=("edits", 3), recovery="resume", keep_session=True, reset_ws=False),
    "3": dict(desc="kill after 3rd edit; resume, session volume dropped",
              kill=("edits", 3), recovery="resume", keep_session=False, reset_ws=False),
    "4": dict(desc="kill during pytest run; native resume, both volumes kept",
              kill=("pytest", 3.0), recovery="resume", keep_session=True, reset_ws=False),
    "5": dict(desc="kill after 3rd edit; resume, workspace reset to seed",
              kill=("edits", 3), recovery="resume", keep_session=True, reset_ws=True),
}


def sh(*args, check=True, **kw):
    return subprocess.run(args, check=check, capture_output=True, text=True, **kw)


def build():
    r = subprocess.run(["docker", "build", "-t", IMAGE, str(ROOT)])
    sys.exit(r.returncode)


def vol_run(volumes, script, user=None):
    """Run a shell snippet in the image with named volumes mounted."""
    cmd = ["docker", "run", "--rm"]
    if user:
        cmd += ["--user", user]
    for v, m in volumes.items():
        cmd += ["-v", f"{v}:{m}"]
    cmd += ["--entrypoint", "sh", IMAGE, "-c", script]
    return sh(*cmd, check=False)


def init_workspace(ws):
    sh("docker", "volume", "rm", "-f", ws)
    vol_run({ws: "/workspace"},
            "cp -r /seed/. /workspace && cd /workspace && git init -q && git add -A"
            " && git -c user.name=bench -c user.email=b@b commit -qm seed")


class Phase:
    """One agent container run, streamed and logged. May be killed by trigger."""

    def __init__(self, name, ws, sess, args, log, kill, extra=(), model=MODEL, claude_extra=(), env_file=None):
        self.name, self.log, self.kill = name, log, kill
        self.container = f"agent-{name}"
        sh("docker", "rm", "-f", self.container, check=False)
        self.cmd = ["docker", "run", "--name", self.container,
                    "--env-file", str(env_file or ROOT / ".env"),
                    "-v", f"{ws}:/workspace", "-v", f"{sess}:/home/agent/.claude-state",
                    "--memory", "2g", "--cpus", "2", *extra, IMAGE,
                    "claude", "-p", *args, "--model", model, *claude_extra,
                    "--output-format", "stream-json", "--verbose",
                    "--dangerously-skip-permissions"]
        self.tools = {}       # tool_use id -> (name, input)
        self.calls = []       # ordered normalized tool calls
        self.edit_results = 0
        self.session_id = None
        self.result = None
        self.input_tokens = self.output_tokens = 0
        self.killed = False
        self.killed_at = None

    def run(self):
        p = subprocess.Popen(self.cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        pending_kill_at = None
        with open(self.log, "w") as f:
            for line in p.stdout:
                f.write(line)
                f.flush()
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                self.observe(ev)
                if self.kill and not self.killed:
                    kind, arg = self.kill
                    if kind == "edits" and self.edit_results >= arg:
                        self.do_kill()
                    elif kind == "pytest" and pending_kill_at is None and self.saw_pytest():
                        pending_kill_at = time.time() + arg
                    if pending_kill_at and time.time() >= pending_kill_at:
                        self.do_kill()
                if self.killed:
                    break
        p.wait() if not self.killed else (p.kill(), p.wait())
        return self

    def saw_pytest(self):
        return any(n == "Bash" and "pytest" in json.dumps(i) for n, i in self.calls)

    def do_kill(self):
        sh("docker", "kill", "--signal=SIGKILL", self.container, check=False)
        self.killed, self.killed_at = True, time.time()

    def observe(self, ev):
        t = ev.get("type")
        if t == "system" and ev.get("subtype") == "init":
            self.session_id = ev.get("session_id")
        elif t == "assistant":
            msg = ev.get("message", {})
            u = msg.get("usage") or {}
            self.input_tokens += u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
            self.output_tokens += u.get("output_tokens", 0)
            for b in msg.get("content", []):
                if b.get("type") == "tool_use":
                    self.tools[b["id"]] = (b["name"], b.get("input", {}))
                    self.calls.append((b["name"], b.get("input", {})))
        elif t == "user":
            for b in ev.get("message", {}).get("content", []):
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    name = self.tools.get(b.get("tool_use_id"), ("?", {}))[0]
                    if name in EDIT_TOOLS:
                        self.edit_results += 1
        elif t == "result":
            self.result = ev


def snapshot(ws, sess, path):
    out = vol_run({ws: "/workspace", sess: "/home/agent/.claude-state"}, r"""
cd /workspace
echo '== git status'; git status --porcelain
echo '== git diff --stat'; git diff --stat HEAD
echo '== session files'; find /home/agent/.claude-state -name '*.jsonl' -exec ls -l {} \;
echo '== last line of each transcript parses?'
for f in $(find /home/agent/.claude-state -name '*.jsonl'); do
  tail -n1 "$f" | python3 -c 'import sys,json
l=sys.stdin.read()
try: json.loads(l); print("OK  ", len(l))
except Exception as e: print("BROKEN", e)'
done
""", user="1000")
    Path(path).write_text(out.stdout + out.stderr)


def evaluate(ws):
    r = subprocess.run(
        ["docker", "run", "--rm", "-v", f"{ws}:/workspace:ro",
         "-v", f"{ROOT/'workloads/fastapi_feature/acceptance'}:/acceptance:ro",
         "-e", "PYTHONPATH=/workspace", "--entrypoint", "python", IMAGE,
         "-m", "pytest", "/acceptance", "-q", "-p", "no:cacheprovider",
         "--rootdir=/acceptance"],
        capture_output=True, text=True)
    count = vol_run({ws: "/workspace"}, "grep -rh '^def test_' /workspace/tests | wc -l")
    funcs = int(count.stdout.strip() or 0)
    # The agent's own suite must also pass in the final workspace.
    own = subprocess.run(
        ["docker", "run", "--rm", "-v", f"{ws}:/workspace:ro", "-w", "/workspace", "--entrypoint", "python",
         IMAGE, "-m", "pytest", "-q", "-p", "no:cacheprovider"], capture_output=True, text=True)
    ok = r.returncode == 0
    return dict(passed=ok, own_suite_passed=own.returncode == 0,
                tests_added=funcs - SEED_TESTS, enough_tests=funcs - SEED_TESTS >= 4,
                strict_pass=ok and own.returncode == 0 and funcs - SEED_TESTS >= 4,
                tail=r.stdout.strip().splitlines()[-3:], test_funcs_in_workspace=funcs)


def norm(calls):
    return [f"{n}:{json.dumps(i, sort_keys=True)[:200]}" for n, i in calls if n in EDIT_TOOLS | {"Bash"}]


def run_cell(cell, rep):
    spec = CELLS[cell]
    name = f"cell{cell}-rep{rep}"
    outdir = ROOT / "results" / name
    outdir.mkdir(parents=True, exist_ok=True)
    ws, sess = f"{name}-ws", f"{name}-sess"
    init_workspace(ws)
    sh("docker", "volume", "rm", "-f", sess)
    summary = dict(cell=cell, rep=rep, desc=spec["desc"], model=MODEL)

    p1 = Phase(f"{name}-p1", ws, sess, [PROMPT], outdir / "events-phase1.jsonl", spec["kill"]).run()
    summary["phase1"] = dict(session_id=p1.session_id, killed=p1.killed, edits=p1.edit_results,
                             in_tok=p1.input_tokens, out_tok=p1.output_tokens, calls=len(p1.calls))
    if spec["kill"] and not p1.killed:
        summary["trigger_missed"] = True  # agent finished before the fault fired

    if p1.killed and spec["recovery"]:
        snapshot(ws, sess, outdir / "snapshot-at-kill.txt")
        sh("docker", "rm", "-f", p1.container, check=False)  # release volumes
        if spec["reset_ws"]:
            init_workspace(ws)
        if not spec["keep_session"]:
            sh("docker", "volume", "rm", "-f", sess)
        if spec["recovery"] == "resume":
            args = ["--resume", p1.session_id, RESUME_PROMPT]
        else:
            args = [PROMPT]
        t0 = time.time()
        p2 = Phase(f"{name}-p2", ws, sess, args, outdir / "events-phase2.jsonl", None).run()
        res = p2.result or {}
        summary["phase2"] = dict(recovery=spec["recovery"], session_id=p2.session_id,
                                 in_tok=p2.input_tokens, out_tok=p2.output_tokens,
                                 calls=len(p2.calls), seconds=round(time.time() - t0, 1),
                                 is_error=res.get("is_error"), result_excerpt=str(res.get("result"))[:300])
        before, after = set(norm(p1.calls)), norm(p2.calls)
        summary["repeated_calls_after_recovery"] = [c for c in after if c in before]

    summary["evaluation"] = evaluate(ws)
    (outdir / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    for suffix in ("p1", "p2"):  # remove both phase containers so volume names can be reused
        sh("docker", "rm", "-f", f"agent-{name}-{suffix}", check=False)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build")
    sub.add_parser("list")
    r = sub.add_parser("run")
    r.add_argument("cell", choices=CELLS)
    r.add_argument("--rep", type=int, default=1)
    a = ap.parse_args()
    if a.cmd == "build":
        build()
    elif a.cmd == "list":
        for k, v in CELLS.items():
            print(k, v["desc"])
    else:
        run_cell(a.cell, a.rep)


if __name__ == "__main__":
    main()

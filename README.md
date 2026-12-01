# agent-reliability-bench

Chaos-engineering benchmark for coding agents. This branch holds the first
**spike**, not the framework.

## Spike question

If Claude Code is SIGKILLed mid-task, does `--resume` plus persistent storage
finish the task without redoing work or leaving state inconsistent?

Hypotheses (written before running):
- H1: the session transcript survives a kill.
- H2: the workspace survives on a volume, but a kill mid-edit may leave partial state.
- H3: the resumed agent re-verifies rather than blindly redoing finished edits.
- H4: a kill during a tool call leaves a dangling tool_use; resume handles it somehow.

## Cells

| Cell | Fault | Recovery |
|---|---|---|
| 0 | none | control |
| 1 | kill after 3rd edit | new session, workspace kept |
| 2 | kill after 3rd edit | native resume, both volumes kept |
| 3 | kill after 3rd edit | resume, session volume dropped |
| 4 | kill during pytest | native resume, both volumes kept |
| 5 | kill after 3rd edit | resume, workspace reset to seed |

Model: `haiku` (pinned via `--model`). Claude Code pinned in the Dockerfile.
Kill points are approximate: the trigger fires on observing the stream event,
after the tool already ran.

## Run

```bash
# one-time: create .env (git-ignored) containing CLAUDE_CODE_OAUTH_TOKEN=...
python3 spike.py build
python3 spike.py run 0          # control first
python3 spike.py run 2 --rep 1
```

Outputs land in `results/cell<N>-rep<R>/` (git-ignored): raw stream logs per
phase, a workspace/session snapshot at kill time, and `summary.json`.
Acceptance tests (`workloads/fastapi_feature/acceptance/`) run in a separate
container and are never mounted into the agent's.

## Safety

Disposable containers (2 GB / 2 CPU), non-root user, no Docker socket, no home
directory mounted. The token is passed only via `--env-file .env`.

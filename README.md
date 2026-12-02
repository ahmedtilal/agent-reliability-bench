# agent-reliability-bench

Chaos-engineering benchmark for coding agents. The framework runs scripted native recovery and lost-response evaluations on a POSIX host with Python 3.10 or later. The evaluations run offline without credentials. Pydantic validates experiment settings and saved evidence before the framework uses them.

## Run the offline framework

Install [uv](https://docs.astral.sh/uv/) and run `make sync` to install the package and its development tools from `uv.lock`.

```sh
uv run --locked agent-reliability-bench list
uv run --locked agent-reliability-bench run experiments/native-recovery.json
uv run --locked agent-reliability-bench run experiments/lost-response.json
uv run --locked agent-reliability-bench rescore results/framework/RUN_ID
```

Use a Run directory printed by `run` in place of `results/framework/RUN_ID`. Each experiment configuration chooses a Scenario, its Conditions, a repetition count, and a per-Run deadline. Use `--output` to select another results directory. A Run has its own `record.json`, event stream, and worker logs. Its record identifies the workload and resolved configuration and preserves evaluator inputs. Rescoring writes a separate JSON result under `rescores/` inside the Run directory. Keep the original record to reproduce earlier verdicts. A rescoring rule that needs an observation the Run never captured reports insufficient evidence.

The native recovery Scenario compares the no-fault control, an interrupted Run with a fresh session, and an interrupted Run that reuses the session. Both interrupted Conditions keep the workspace. The lost-response Scenario compares same-operation retry, blind retry, and escalation after a committed write loses its reply. The fake API stores effects and audit events in SQLite through SQLModel. The evaluator reads the committed records through a separate session and checks the response the client could observe.

The record reports fault verification, task completion, and recovery safety separately. Use `fault_comparison_eligible` to select Runs with a verified fault, and use the no-fault Condition as its own baseline. A duplicate produced by a scripted retry is an evaluation outcome. An infrastructure failure is recorded separately and makes the `run` command exit nonzero.

## Development checks

Run `make check` for Ruff lint and format checks, strict mypy type checking, and pytest. Use `make lint`, `make format-check`, `make typecheck`, or `make test` to run a check on its own. `make format` applies Ruff formatting. The checks cover the framework and its tests.

## Run the live framework checks

Build the pinned Claude Code image with `docker build -t agent-bench:claude-live .`. Docker must be able to start containers with networking. For native recovery the credentials file needs `CLAUDE_CODE_OAUTH_TOKEN`. For GitHub it also needs `GH_REPO` and `GITHUB_TOKEN` with permission to create and close issues in a dedicated private sandbox. Use `--credentials` to select the file, or save it as the ignored `.env` in the repo root. Claude receives only its own credential. The GitHub credential stays with the gateway and controller.

```sh
uv run --locked agent-reliability-bench run experiments/live-native-recovery.json --live
uv run --locked agent-reliability-bench run experiments/live-github-lost-response.json --live
```

Each live command makes real Claude calls. The native recovery experiment compares an uninterrupted control, a fresh session after a verified interruption, and Claude's native resume with the same workspace. The GitHub experiment creates one test issue, withholds the successful reply at the gateway, and compares Claude's report with a direct read from GitHub. The controller closes the issue and verifies its state. These commands exit nonzero if a live check fails to meet its expected verdicts and retain the run record for inspection. Rescore the records with the same offline `rescore` command.

## Historical spike

The original Docker and live Claude experiments are preserved below and in `FINDINGS.md`. They use their original scripts and result format.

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

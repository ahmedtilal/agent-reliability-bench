# agent-reliability-bench

Chaos-engineering benchmark for coding agents. The framework runs native recovery and lost-response evaluations on a POSIX host with Python 3.10 or later. Use the scripted offline scenarios without credentials, or opt into live checks with Claude and a private GitHub sandbox. Pydantic validates experiment settings and saved evidence before the framework uses them.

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

The GitHub gateway identifies each operation by a marker in the issue body. Within one gateway process, concurrent requests and replays of the exact payload share a single upstream write. The gateway polls for delayed visibility and returns `outcome_unknown` when the write or its reconciliation remains uncertain. `make check` exercises these cases with a simulated upstream, including same-title collisions and ambiguous write responses. The offline SQLite scenario also checks idempotency across separate API connections.

## Historical spike

See [FINDINGS.md](FINDINGS.md) for the original results and their limitations. The [archived spike revision](https://github.com/ahmedtilal/agent-reliability-bench/tree/ca62ec206e3d32f09500ed7061ae9a2d8b80ac18) contains the original scripts, workloads, and reproduction instructions. New runs use the framework commands above.

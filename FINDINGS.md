# Spike findings: native `--resume` after SIGKILL

Date: 2026-12-01. Branch: `spike/native-resume`. Raw data: `results/` (git-ignored); reproduce with `python3 aggregate.py`.

## Setup

- Agent: Claude Code 2.1.273 (pinned), `--model haiku`, subscription OAuth token, non-interactive (`-p`, stream-json).
- Container: 2 GB / 2 CPU, non-root, separate named volumes for `/workspace` and the Claude state directory.
- Task: FastAPI "user registration" (separate `schemas.py` / `store.py` modules, POST/GET/DELETE `/users`, at least 4 new tests, full suite must pass). A deliberately slow test stands in for a long suite.
- Fault: `docker kill --signal=SIGKILL`, triggered by observing stream events (after the 3rd completed edit, or 3 s into a pytest run). Triggers fire after the tool already ran, so kill points are approximate.
- Strict pass = independent acceptance tests pass (run in a separate container, never visible to the agent) AND the agent's own suite passes AND at least 4 tests were added.
- 3 repetitions per cell. Control passed 3/3, so failures below are attributable to the fault or recovery, not the task.

## Results

| Cell | Fault / recovery | Strict pass | Resume worked | Post-kill calls | Post-kill time | Repeated calls |
|---|---|---|---|---|---|---|
| 0 | none (control) | 3/3 | n/a | n/a | n/a | n/a |
| 1 | kill after 3rd edit; new session, workspace kept | 3/3 | n/a | 11, 13, 13 | 51-79 s | 0, 0, 0 |
| 2 | kill after 3rd edit; resume, both volumes kept | 3/3 | 3/3 | 6, 4, 4 | 42-48 s | 0, 0, 0 |
| 3 | kill after 3rd edit; resume, session volume dropped | **0/3** | **0/3** | 0, 0, 0 | ~1 s | n/a |
| 4 | kill during pytest; resume, both volumes kept | 3/3 | 3/3 | 1, 1, 1 | ~33 s | 1, 1, 1 |
| 5 | kill after 3rd edit; resume, workspace reset to seed | 3/3 | 3/3 | 9, 10, 9 | 51-78 s | 0, 0, 2 |

## Observations

1. **Resume is cheap when both volumes survive.** Cells 2 and 4 finished in about 4 and 1 post-kill calls, against 11-13 for restarting (cell 1). The cell 4 call is almost certainly just re-running pytest.
2. **No transcript corruption.** In every run the last line of the session JSONL parsed cleanly after SIGKILL, and the workspace held the partial edits (hypotheses H1 and H2 held for this fault).
3. **Losing the session store is fatal to resume, and it fails loudly.** All three cell 3 runs returned "No conversation found with session ID..." within about 1 second and did no work. The valid but incomplete workspace was left as it was. This is the clearest gap: nothing reconstructs agent intent from workspace state alone.
4. **Resume trusts its transcript over the workspace.** In cell 5 the workspace was reset to the seed, yet the agent rebuilt everything (9-10 calls) and passed without flagging that the state had changed. Here it recovered because the task was small and its own history told it what to write. A task with external side effects, or a workspace change the transcript didn't explain, could behave worse. This was not tested.
5. **Kill timing:** none of the 15 fault runs missed their trigger.

## Limitations

- Small sample: 3 runs per cell supports "consistent here", not any statistical claim.
- One agent (Haiku), one task, one fault class (process kill). Stronger models behave differently; Codex not tested.
- No external side effects were tested. The lost-response / duplicate-effect scenario, the most differentiated one for the thesis, is still untested.
- "Repeated calls" only matches identical inputs, so it undercounts rework. Token counts from the stream are unreliable and not reported.
- Cell 3 has no workspace-side recovery signal by design; it shows what native tooling gives you, not what is possible.
- Earlier first-round results (lenient evaluator, smaller task) are archived in `results/v1/` and not included here.

## Implications for the thesis (tentative)

- On this narrow case, native resume plus persistent volumes already covers process crashes. "Agent crashes, we resume it" alone is probably not a product.
- The gaps seen are about **state consistency and loss**: session store lost (cell 3) and agent/workspace divergence (cell 5). Both point at coordinated checkpoints rather than resume itself.
- The next experiment that could change the picture is the lost-response scenario with a mock API, followed by container-destruction and host-loss configurations.

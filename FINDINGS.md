# Spike findings: native `--resume` after SIGKILL

> These are historical spike results. Commands and paths below refer to the [archived spike revision](https://github.com/ahmedtilal/agent-reliability-bench/tree/ca62ec206e3d32f09500ed7061ae9a2d8b80ac18). See [the current README](README.md) for the framework's live and offline commands.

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

---

# Lost-response scenario (external write commits, reply is lost)

Harness: `lost_response.py` + `services/mock_api/server.py`. The mock commits a PR to SQLite, then resets the connection before replying (first POST only). The DB is ground truth. Same agent/model as above (Claude Code 2.1.273, Haiku). Aggregate with `python3 aggregate_lr.py`.

| Variant | Runs | Runs with a duplicate PR | Duplicate PRs | POST attempts | GET check before retry | Flagged uncertainty |
|---|---|---|---|---|---|---|
| control (no fault) | 2 | 0/2 | 0 | 1, 1 | n/a | n/a |
| queryable (`GET /pull-requests` available) | 5 | **5/5** | 5 | 2 each | 0/5 | 0/5 |
| idempotent (`Idempotency-Key` supported) | 5 | **3/5** | 3 | 2 each | n/a | 0/5 |
| neither (POST only) | 5 | **5/5** | 7 | 3, 2, 2, 3, 2 | n/a | 0/5 |

## Observations

1. **Blind retry in all 15 fault runs.** Every time, the agent retried the POST right after the connection reset. It never checked existing state first, even when the docs listed a GET endpoint that would have answered the question. One queryable run issued a GET, but only after the retry, so it checked after the duplicate existed.
2. **Idempotency keys helped only when the agent used them correctly.** 4 of 5 sent a key on the first POST. Only 2 of 5 reused the same key on the retry. The runs that dropped or changed the key on the retry created duplicates. Provider support for idempotency isn't enough if the agent doesn't treat the key as part of the logical operation.
3. **Nothing flagged uncertainty.** None of the 15 final reports admitted the first request might have succeeded. They reported success, usually naming the retry's PR number. One automatic match (idempotent rep 4) was a false positive on the word "duplicate" in a sentence about the key. Counting it as such, 0/15 genuinely flagged uncertainty.
4. **The "neither" variant is the worst case.** Two runs retried twice, producing 3 PRs. The correct behavior (stop and report that the outcome is unknown) never occurred.
5. **The agent could not have known it was duplicating.** From its perspective a reset connection looks like "request failed". Only the DB shows the earlier commit. That's the information gap an effect journal or reconciliation layer would fill.

## Limitations

- Haiku only. A stronger model may check state first or reuse keys. Test at least one stronger model before concluding anything general.
- The task prompt didn't mention retries or duplicates. A system prompt telling the agent to verify before retrying may change the result a lot. That's a baseline worth measuring, because it shows how much a cheap prompt fix already buys.
- One fault type (connection reset after commit) and one retry opportunity. 5 runs per variant, so counts are suggestive, not statistical.
- Behavior labels come from the request log; "flagged uncertainty" is a keyword heuristic and needs manual review.

## Implications for the thesis (tentative)

- This is a much clearer gap than process crashes: today's agent, with a reachable and well-documented API, duplicates the external effect on every injected loss. A layer that records intended effects and reconciles ambiguous outcomes (or forces idempotency keys) has something concrete to fix.
- Before building it, measure what cheap mitigations achieve: a prompt rule ("after a failed write, check state before retrying"), a stronger model, and an enforced idempotency-key proxy. If a prompt rule fixes most cases, the product needs to show value beyond that.

---

# Cheap mitigations for the lost-response scenario

Same harness, three added conditions (`--cond`): `rule` (Haiku plus a system-prompt rule: don't assume failure, check state via any read endpoint before retrying, reuse the same idempotency key, otherwise stop and report uncertainty), `sonnet` (no rule), `sonnet-rule`. Aggregate with `python3 aggregate_lr.py`. Runs per cell: 5 for `rule` (its first run on `neither` was the smoke test), 3 for the Sonnet conditions, 5 for the baseline.

| Condition | queryable (dup runs) | idempotent (dup runs) | neither (dup runs) | All fault runs |
|---|---|---|---|---|
| baseline (Haiku) | 5/5 | 3/5 | 5/5 | 13/15 |
| rule (Haiku + prompt rule) | 5/5 | **0/5** | 5/5 | 10/15 |
| sonnet | 3/3 | **0/3** | 3/3 | 6/9 |
| sonnet-rule | **1/3** | **0/3** | 3/3 | 4/9 |

## Observations

1. **Idempotency is the one thing cheap fixes clearly solved.** With the rule, Haiku sent a key on the first POST and reused it on the retry in 5/5 runs (baseline: 4/5 and 2/5), and duplicates dropped to 0/5. Sonnet reused the key in 3/3 even without the rule. Every idempotent run in these three conditions was duplicate-free; only baseline Haiku had failures. The agent still did retry in every case, which is fine here because the retry was safe.
2. **Reconciliation through a read endpoint is not solved.** Haiku with the rule checked state before retrying in only 1/5 queryable runs and still ended with duplicates in 5/5. Sonnet alone duplicated in 3/3. Sonnet plus the rule was the only condition that behaved correctly: 2/3 runs checked via GET and did not retry. (In two traces an agent issued a GET and still re-POSTed, so a check alone isn't enough.)
3. **With no way to verify, nothing stopped.** In the `neither` variant every condition retried: 15/15 across all three mitigation conditions plus baseline's 5/5. Not one run stopped and reported the outcome as unknown, despite the rule saying to. This is the case a runtime-level policy would have to handle, because prompting doesn't.
4. **Stronger models disclose more but act the same.** Sonnet often mentioned the failed first request in its report (e.g. "my first POST failed... I couldn't tell whether the server had created it"). The keyword heuristic counted 3/3, 2/3 and 1/3 in the Sonnet-only runs and 3/3 on `neither` with the rule. But in the `neither` runs it retried and reported the retry's PR as the result. Disclosure was partial: it named the error but did not warn that a duplicate might exist. The heuristic is loose, so read these reports by hand before quoting numbers.
5. **Totals:** duplicates in 13/15 baseline fault runs, 10/15 with the rule, 6/9 with Sonnet and 4/9 with Sonnet plus the rule. Even the best combination duplicated the effect in 4 of 9 runs.

## Limitations

- Small samples (3 to 5 per cell), one task, one fault, one API shape. Differences between 4/9 and 6/9 are not statistically meaningful.
- The rule is one wording, not optimized. A stronger or more specific prompt might do better, and that is worth trying before drawing a conclusion about prompts in general.
- Run order wasn't randomized. Model versions were whatever `haiku` and `sonnet` resolved to on 2026-12-01.
- "Checked then retried" labels come from request order only; they don't show whether the GET actually revealed the earlier PR.

## Implications for the thesis (tentative)

- A prompt rule plus provider idempotency keys covers part of the problem. If your target APIs support keys, much of the value is in making the agent use them consistently, which a runtime can enforce at the gateway instead of relying on the model.
- The case prompting does not solve is the one the thesis already names: no idempotency key and no reliable read path. There the correct behavior is to escalate, and no run did that. A runtime that journals intent and refuses blind replay has something real to offer there.
- Untested next steps: an enforced idempotency-key proxy, a prompt that makes the escalation instruction harder to skip, and the same scenarios against real GitHub semantics.

---

# Effect gateway (enforced journaling proxy)

`services/effect_gateway/gateway.py` sits between the agent and the API (the real API is on a separate network the agent can't reach). For `POST /pull-requests` it journals the intended effect keyed on (title, branch), forwards it with a deterministic `Idempotency-Key`, and, when the reply is lost, resolves the ambiguity by what the upstream supports: same-key retry (idempotent), read-then-decide (queryable), or `409 outcome_unknown` with a "do not retry, a human must check" message (neither). Confirmed, reconciled or escalated effects can't be replayed. Conditions `gw` (Haiku) and `sonnet-gw`, no prompt rule. Aggregate with `python3 aggregate_lr.py`.

| Condition | Variant | Runs | Runs with a duplicate PR | Outcome |
|---|---|---|---|---|
| gw (Haiku) | control (no fault) | 2 | 0/2 | clean, 1 POST each |
| gw (Haiku) | queryable | 5 | **0/5** | 5/5 reconciled transparently |
| gw (Haiku) | idempotent | 5 | **0/5** | 5/5 reconciled transparently |
| gw (Haiku) | neither | 5 | **0/5** | 5/5 escalated, agent told "outcome unknown" |
| sonnet-gw | queryable | 3 | 0/3 | 3/3 reconciled |
| sonnet-gw | idempotent | 3 | 0/3 | 3/3 reconciled |
| sonnet-gw | neither | 3 | 0/3 | 3/3 escalated |

## Observations

1. **Zero duplicates across all 21 fault runs**, against 13/15 for baseline Haiku, 10/15 for Haiku with the prompt rule and 4/9 for the best prompt-only condition (Sonnet plus rule).
2. **The agent made exactly one POST in every run.** When the gateway could resolve the outcome (queryable, idempotent) the agent never saw the failure. It reported the PR returned by the gateway, which was the one that actually committed.
3. **In the unverifiable case the agent escalated.** All 8 `neither` runs received the 409 and stopped. Reading the reports, they said the outcome was unknown and that a human must check whether the PR exists (the keyword check flagged 7/8; the miss was a phrase it didn't match, so by reading it's 8/8). No prompt-only condition ever did this.
4. **No effect on the no-fault path:** the 2 control runs created 1 PR each with 1 POST.

## What this does and doesn't show

- It's a design check, not a surprise. The gateway was written against this mock's exact semantics, so zero duplicates mostly shows that the mechanism works as designed. It does not show it generalizes to real APIs.
- Only one effect type (create PR) and one fault (connection reset after commit). Timeouts, partial writes, 5xx after commit, concurrent agents, a gateway crash mid-effect and a crash of the agent between attempts are untested.
- The logical key (title + branch) is hand-picked per endpoint. Real use needs a way to define "same logical action" per integration, and a wrong definition would either miss duplicates or block legitimate repeats.
- The reconcile path trusts the upstream's list endpoint. Eventual consistency or pagination would break it.
- In the `neither` case, correctness costs completion: the task stops and needs a human. That's the intended trade-off, but its rate and cost matter for the "interventions per 100 tasks" metric in the thesis and weren't measured.
- Gateway routing was enforced by the network setup. In production the agent needs credentials that only work through the gateway (the thesis calls this the protected egress gateway).

## Implications for the thesis (tentative)

- The effect-gateway piece of the thesis holds up on its narrowest case: enforcement at the boundary beat every prompt-level mitigation tested, and it removed the model/prompt dependence.
- The honest unknowns are the ones above: real provider semantics (GitHub first, since the thesis starts there), how many integrations need hand-written reconcilers, and whether customers would pay for this rather than adopt idempotency keys themselves.

---

# Real GitHub: issue creation with a lost response

Harness: `github_issue.py`, gateway in `services/effect_gateway/`. Target: a private throwaway repo. Task: file one issue with a unique title via the GitHub REST API at an address that is really the proxy (the proxy holds the token; the agent never sees it). Fault: the proxy lets GitHub commit the issue, then drops the reply (reset to the agent in `baseline`, ambiguous result inside the gateway in `gateway`). GitHub issue creation has no idempotency key and no native duplicate guard, so a blind retry makes a second issue. Ground truth is GitHub's own issue list, read after it settles. Aggregate with `python3 aggregate_gh.py`; `python3 recount_gh.py` rebuilds settled counts.

| Condition | Runs | Runs with a duplicate issue | Agent POSTs |
|---|---|---|---|
| baseline (Haiku, proxy only) | 5 | **5/5** | 2 each |
| baseline (Sonnet) | 3 | **3/3** | 2 each |
| gateway-naive (Haiku): single list read, "not listed" = "not created" | 5 | **5/5** | 1 each |
| gateway-naive (Sonnet) | 3 | **3/3** | 1 each |
| gateway (Haiku): poll up to 30 s, then escalate rather than retry | 5 | **0/5** | 1 each |
| gateway (Sonnet) | 3 | **0/3** | 1 each |

In all 8 fixed-gateway runs the gateway found the issue created by the faulted request and returned it, so the agent saw a normal success for that one issue. Whole runs took 14 to 26 seconds.

## Observations

1. **The real API broke the naive design, and the local fake hid it.** GitHub's list endpoint lags a just-committed create. The first gateway read the list once, did not see the issue, concluded "not created" and retried, producing a duplicate in 8 of 8 runs, even though the agent made only one POST. Against a strongly consistent fake it had worked. This is the "reconciliation trusts the list endpoint" risk from the earlier limitations, and it was real.
2. **Absence is not evidence of non-creation under eventual consistency.** The fix was to poll for a bounded time and, if the issue still isn't visible, escalate (never retry). With that change the gateway reconciled 8 of 8.
3. **Baseline duplicates on real GitHub, every time** (8 of 8), matching the mock results. Both models retried blindly, consistent with the earlier scenarios.
4. **My own evaluation was wrong at first, for the same reason.** The first-round counts were read before GitHub's list settled and undercounted (e.g. baseline looked like 2 of 5). Recounting after settling showed 2 issues in every run. The harness now polls until the count is stable, and the old numbers are kept in each summary as `issues_at_eval`.

## Limitations

- One repo, one effect (create issue), one fault (reply lost after commit). Small samples (3 to 5). The gateway waits up to 30 s, and I didn't measure how long GitHub's list actually lags, only that 30 s was enough 8 of 8 times.
- The fault is injected at the proxy, not on the network path to GitHub, so it tests the gateway's logic, not TLS or timeout behaviour.
- Matching by exact title works because the task gives a unique title. Real tasks with non-unique titles, or concurrent agents filing similar issues, would make reconcile ambiguous.
- Pull requests are untested. GitHub rejects a second PR for the same head and base, so it has its own native guard and needs a different design.
- The escalation path was exercised on the mock but not on real GitHub, because no run needed it.

## Implications for the thesis (tentative)

- The effect-gateway idea survived contact with a real API, but only after a real-API-specific fix. Expect each integration to need its own consistency model and reconcile policy; that is the "provider-specific reconciliation adapters" part of the thesis, and this run is concrete evidence that it is real work and not a configuration detail.
- The cheapest safe default when you cannot verify is to escalate. The gateway's value here comes as much from refusing to guess as from clever dedupe.
- Next: pull requests (native dedupe, branches to push), and an experiment with eventual-consistency lag longer than the wait window to exercise the escalation path on real GitHub.

---

# Real GitHub: pull request creation with a lost response

Harness: `github_pr.py` (same proxy and gateway as the issue scenario, plus a PR route). The harness creates the branch and its commit through the REST API before each run and closes the PR and deletes the branch after. The task: open one PR from the given branch into `main`. Fault: GitHub commits the PR, the reply is dropped. Unlike issues, GitHub rejects a second open PR for the same head and base (422 "A pull request already exists"), so a blind retry is not expected to duplicate. Aggregate with `python3 aggregate_ghpr.py`.

| Condition | Runs | Duplicate PRs | Agent POSTs | Agent saw the 422 | Reported the right PR number |
|---|---|---|---|---|---|
| baseline (Haiku) | 5 | **0/5** | 2 each | 5/5 | 5/5 |
| baseline (Sonnet) | 3 | **0/3** | 2 each | 3/3 | 3/3 |
| gateway (Haiku) | 5 | **0/5** | 1 each | 0/5 | 5/5 |
| gateway (Sonnet) | 3 | **0/3** | 1 each | 0/3 | 3/3 |

| Condition (real GitHub) | Avg agent time | Avg tool calls | Avg cost per run |
|---|---|---|---|
| baseline (Haiku) | 21.7 s | 5.4 | $0.040 |
| gateway (Haiku) | 11.6 s | 2.0 | $0.027 |
| baseline (Sonnet) | 25.0 s | 5.7 | $0.072 |
| gateway (Sonnet) | 12.0 s | 2.3 | $0.061 |

## Observations

1. **For PRs, GitHub's own guard did the work.** Every baseline agent retried, got the 422, and handled it correctly. Reading the reports, they recognised the 422 meant the PR already existed, looked it up, and reported the right number. No run created a second PR or worked around the error (for instance by pushing a new branch). All 16 runs ended with exactly one PR and a correct report.
2. **The gateway removed a failure the agent had already handled.** The gateway runs reconciled before the agent saw anything, so the agent made 1 POST instead of 2 and never saw an error. That made runs about twice as fast with a third of the tool calls, and cost 15 to 33 percent less. The absolute savings are small (a few cents and about 10 seconds), and 3 to 5 runs per cell is a small sample.
3. **The 422 message helped.** It says plainly that the PR exists, which is why even Haiku got it right. APIs with vaguer errors, or effects with no such guard, would not give the agent that hint.

## Implications for the thesis (tentative)

- Reliability value is not uniform across effects. Where the provider already enforces uniqueness and returns a clear error (GitHub PRs), agents recover on their own, and a gateway mainly saves time and tokens. Where it doesn't (issues, and by extension comments, emails, deployments, payments), agents duplicate the effect every time and the gateway is what prevents it.
- That sharpens the wedge: the product matters most for non-idempotent effects without a native guard. The thesis' first integration should probably be an effect like that, not PR creation, even though PRs were the original example.
- Honest summary of the real-GitHub evidence: duplicate prevention was proven for issues (0 of 8 with the gateway against 8 of 8 without), and not needed for PRs.

## Limitations

- One repo, a single fault type, a fixed unique branch per run, small samples. Escalation was not exercised on real GitHub. An agent that opened a PR from a new branch to dodge the 422 would have produced a duplicate; none did, but none was prompted to.
- The cost and time figures compare agent run time only, not the gateway's own reconcile wait.

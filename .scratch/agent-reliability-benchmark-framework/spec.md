# Agent Reliability Benchmark Framework

Status: ready-for-agent

## Problem Statement

The spike showed how to compare native agent recovery and gateway behavior under controlled failures. Its scripts combine experiment setup, Docker lifecycle, fault injection, recovery, and scoring. Adding an evaluation means duplicating that machinery, and a missing agent result or an unverified fault can make a run misleading. We need a repeatable way to compare recovery behavior and inspect the evidence behind each result.

## Solution

Build a Python evaluation framework with one entry point for running named conditions and evaluating saved evidence. Start with two scenarios: interruption followed by a fresh session or native resume, and an external write that commits before its reply is lost. Both scenarios must run offline with scripted substitutes and produce inspectable run records. The agent, gateway, or policy under test determines how to recover. The framework controls the test and independently evaluates the outcome.

## User Stories

1. As an evaluation author, I want to define a scenario in Python, so that I can express its initial state, task, fault boundary, and evaluator.
2. As an evaluation author, I want named conditions to share one scenario, so that comparisons use the same task and evaluation rules.
3. As a benchmark operator, I want to select a scenario, conditions, and repetition count from configuration, so that I can repeat a comparison without editing Python.
4. As a benchmark operator, I want a common entry point for both scenarios, so that I can run either with the same workflow.
5. As a benchmark operator, I want an isolated initial state for each run, so that one repetition cannot contaminate another.
6. As a reviewer, I want each run to have a unique ID, so that I can trace its result and rerun the same condition without overwriting evidence.
7. As a reviewer, I want a no-fault control, so that I can distinguish basic task behavior from recovery behavior.
8. As a reviewer, I want fresh-session and native-resume conditions to face the same interruption, so that I can compare the value of preserving session state.
9. As a reviewer, I want the initial attempt and recovery launch recorded as phases of one run, so that I can reconstruct their sequence.
10. As an evaluation author, I want to declare which state survives a restart, so that the framework can apply the intended treatment explicitly.
11. As a reviewer, I want evidence that the planned fault actually occurred, so that a missed fault cannot count toward a fault comparison.
12. As a reviewer, I want the crash evaluator to inspect the final workspace independently, so that the agent's self-report cannot establish task success.
13. As a reviewer, I want the lost-response evaluator to inspect the target's committed records, so that it can distinguish one effect from duplicate effects.
14. As a reviewer, I want to see what reply the client received, so that I can distinguish safe escalation from an apparently successful result.
15. As a reviewer, I want task completion, fault verification, and recovery safety reported separately, so that I can see when escalation was safe but completion remains unknown.
16. As a reviewer, I want a missing terminal result or missing observation surfaced explicitly, so that incomplete evidence cannot become a success.
17. As a benchmark operator, I want finite deadlines and cleanup even when setup or execution fails, so that a stalled run does not strand resources.
18. As a reviewer, I want the resolved conditions, available component versions, workload identity, and raw evidence preserved, so that I can understand what was actually tested.
19. As an evaluation author, I want to rescore a run from saved evidence, so that changing the evaluator does not require another agent invocation.
20. As a reviewer, I want later verdicts to preserve the original verdict and flag insufficient evidence, so that I can audit a scoring change.
21. As a contributor, I want to exercise both scenarios offline with scripted actors and a local fake API, so that I can verify the framework without credentials or model calls.
22. As a maintainer, I want the spike findings and results preserved in their original format, so that the new framework does not rewrite the historical evidence.

## Implementation Decisions

- The runner owns run IDs, setup and teardown coordination, time limits, evidence capture, and cleanup. The scenario owns task setup, fault verification, and evaluation. The condition selects the system and strategy to exercise, including any explicit recovery launch. Adapters expose agent and environment operations. They preserve raw observations for review.
- A **Scenario** defines a task, shared initial state, evaluation rules, and an applicable fault boundary. A **Condition** selects comparison settings for a scenario. A **Run** is one execution of a condition and can span several **Phases**. A **Run record** preserves the resolved configuration, evidence, and original verdicts.
- Define scenario behavior in Python. Named configurations select scenarios, conditions, and repetitions. Keep the first interfaces specific to what the two migrated scenarios actually share.
- The native recovery scenario supports no fault, interruption followed by a fresh session, and interruption followed by native resume. Both recovery conditions preserve the workspace. Only native resume preserves and reuses the original conversation state. Verify the fault from execution evidence, then evaluate the final workspace independently.
- The lost-response scenario uses a local service that signals when a write has committed and drops the reply at the controlled boundary. Preserve the service's committed records independently of the agent or gateway lifecycle and capture the reply or disconnect the client observes. Evaluate the intended effect, duplicates, and whether the client can confirm the outcome.
- Each scenario declares the lifetime of agent environment state, external service state, and benchmark evidence. Capture fault timing and verification independently of the result emitted by the system under test.
- Record fault verification, task completion, and recovery safety as separate verdicts. Keep missed or unverified faults visible and exclude them from fault comparisons. Safe escalation can coexist with unknown completion. A missing terminal result cannot by itself establish success.
- The immutable run record contains a unique ID, resolved configuration, available component versions, workload identity, raw observations, fault evidence, evaluator inputs, and the original verdicts. Offline rescoring consumes only saved evidence, adds a separate verdict, and reports insufficient evidence when a required observation is absent.
- Reuse the existing Claude and Docker behavior where it supports the agreed contract. Establish both scenarios offline before scheduling live Claude comparisons. Preserve the spike as historical evidence in its original result format.

## Testing Decisions

- Use the public run entry point as the primary seam. Supply named conditions with scripted actors and controlled services, then inspect the run record, independent evidence, and verdicts. Avoid asserting private calls or runner internals. Exercise the public rescoring entry point using the resulting record.
- For native recovery, verify the no-fault control and the two recovery conditions. Synchronize the fault at a known boundary, verify that it occurred, and check which workspace and session state reached the second phase. Exercise a missed fault and a missing terminal result and verify their classification.
- For lost response, verify commit-before-drop and use the fake API's committed records as the oracle. Exercise one effect, a duplicate caused by retry, and safe escalation with an unresolved client outcome. Keep safety and completion assertions separate.
- Verify that two executions of the same condition retain distinct records, that a timed-out run still produces diagnostic evidence and cleans up, and that rescoring preserves the original verdict. Verify that a rescoring rule with missing evidence returns insufficient evidence.
- Reuse the spike's independent FastAPI acceptance suite and its SQLite-backed mock service as prior art. Prefer scripted agents and clients over live inference in automated tests.

## Out of Scope

- Live model matrices and real GitHub writes for the first milestone.
- Codex and other agent adapters, additional execution backends, and host-loss simulations.
- Making the gateway journal crash-safe or adding new provider reconciliation policies. Those are future systems or scenarios the framework can evaluate.
- A plugin marketplace, a custom language for declaring faults, distributed execution, and a dashboard.
- Converting archived spike results to the framework's new record format.

## Further Notes

The first milestone is complete when both scenarios run offline from the same entry point, produce independently verifiable evidence, and can be rescored from the saved run records. The existing spike observations remain exploratory. For example, fewer duplicates or faster recovery in a small live matrix is a result to investigate, rather than a required outcome for the framework.

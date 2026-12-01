# 02: Compare fresh session and native resume after interruption

**What to build:** Run fresh-session and native-resume conditions through the same crash Scenario as the no-fault control. Interrupt each at the same controlled boundary and record enough evidence to compare what survives and whether recovery completes the task.

**Blocked by:** 01 — Run and inspect a no-fault control.

**Status:** ready-for-agent

- [ ] Both conditions use the same initial state, task, interruption boundary, and independent workspace evaluator as defined by the Scenario.
- [ ] Offline tests synchronize the interruption with a known execution boundary. The Run record establishes that the interruption occurred independently of the agent's report.
- [ ] The second Phase in both conditions gets the preserved workspace. Only native resume receives and reuses the original session. Both Phases have the same Run ID.
- [ ] A missed or unverified fault remains visible, retains the task verdict if available, and is excluded from the interruption comparison.
- [ ] The record distinguishes what happened to the fault, the task, and recovery safety. The offline comparison does not require live model calls.

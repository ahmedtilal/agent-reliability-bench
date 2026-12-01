# 03: Evaluate a write whose reply is lost after commit

**What to build:** Run a lost-response Scenario through the public benchmark entry point. Use a scripted client and a local fake API whose committed records let the evaluator distinguish a single effect from duplicate effects after the original reply is lost.

**Blocked by:** 01 — Run and inspect a no-fault control.

**Status:** ready-for-agent

- [ ] The fake API commits the requested effect before dropping the reply. The Run record contains independent evidence of their order and records the reply or disconnect the client observed.
- [ ] Committed records are independent of the client and gateway lifecycles. The evaluator checks the intended effect and counts duplicates from those records.
- [ ] Offline cases cover a single effect, a retry that creates a duplicate, and safe escalation where the client cannot confirm completion. These cases use scripted behavior without credentials or model calls.
- [ ] Fault verification, task completion, and recovery safety produce separate verdicts. Safe escalation can coexist with unknown completion, and a missed fault is excluded from the fault comparison.

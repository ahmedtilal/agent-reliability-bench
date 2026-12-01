# 01: Run and inspect a no-fault control

**What to build:** Run a named no-fault condition for the crash Scenario from the public benchmark entry point. Use a scripted agent and independently check the final workspace. Leave a Run record that explains what happened, including when execution stops unexpectedly.

**Blocked by:** None (can start immediately).

**Status:** ready-for-agent

- [ ] A named configuration can run the Scenario and select its repetition count offline, without credentials or model calls.
- [ ] Each Run starts from isolated initial state. Repeating the condition creates distinct records and preserves each original record.
- [ ] The Run record captures resolved settings, workload identity, available component versions, raw observations, evaluator inputs, and the original verdicts. The control records the fault as not applicable.
- [ ] The workspace evaluator can distinguish a passing and failing task using Independent evidence. A missing terminal result is visible and does not itself count as success.
- [ ] A timed-out Run retains diagnostic evidence. Resources created during setup or execution are cleaned up on failure as well as success.

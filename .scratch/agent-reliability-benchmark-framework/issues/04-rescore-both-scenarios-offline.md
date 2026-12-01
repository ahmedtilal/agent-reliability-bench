# 04: Rescore both scenarios offline

**What to build:** Re-evaluate saved Run records for both Scenarios through a public rescoring entry point. Operators can inspect new verdicts while preserving the original evidence and results.

**Blocked by:** 02 — Compare fresh session and native resume after interruption, and 03 — Evaluate a write whose reply is lost after commit.

**Status:** ready-for-agent

- [ ] Run both Scenarios offline through the common entry point and rescore their saved records without restarting agents or services.
- [ ] The original evaluator can reproduce each verdict from the saved inputs. Rescoring adds a separate verdict and preserves the original configuration, evidence, and verdict.
- [ ] If a reevaluation requires an observation the Run did not capture, the new verdict reports insufficient evidence.
- [ ] Document how to run, inspect, and rescore both offline Scenarios. Preserve existing spike findings and results in their original format.

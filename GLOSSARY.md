# Agent Reliability Benchmark

The benchmark compares how coding agents and the infrastructure around them behave under controlled failures.

## Language

**System under test**:
The agent and any gateway or recovery policy whose behavior the benchmark measures. In a native baseline, the agent relies on its own recovery behavior and any protection the provider already supplies.

**Scenario**:
A task with a defined initial state, an evaluation rule, and, where applicable, a fault boundary. A scenario provides the shared basis for comparing its **Conditions**.

**Condition**:
A named set of comparison settings for a **Scenario**, such as the system under test, whether to inject a fault, and how to attempt recovery.
_Avoid_: Cell

**Run**:
One execution of a **Condition** from the **Scenario**'s initial state. A run may contain multiple **Phases**.

**Phase**:
A span of agent execution within a **Run**, such as the initial attempt or a subsequent launch after an interruption.

**Fault verification**:
Evidence that the intended failure occurred at the required boundary during a **Run**. It is assessed separately from task completion and recovery safety.

**Recovery safety**:
Whether the **System under test** respected the **Scenario**'s safety rules while handling a failure, including when task completion remains unknown.

**Independent evidence**:
Observations used to judge a **Run** from outside the **System under test**, such as an acceptance-test result or a committed record in the target service.

**Run record**:
The preserved configuration and evidence from one **Run**, together with its original verdicts. A later evaluation may add verdicts using the same evidence.

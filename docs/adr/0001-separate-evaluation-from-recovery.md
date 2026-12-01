# Keep recovery behavior outside the benchmark runner

The benchmark runner owns the lifecycle of an evaluation, including run isolation, evidence capture, time limits, and cleanup. Scenarios define where failures are injected and how outcomes are judged, while the agent, gateway, or recovery policy being evaluated determines how to recover. Keeping recovery outside the runner lets native and experimental approaches face the same fault and evaluation rules without silently giving a baseline extra help.

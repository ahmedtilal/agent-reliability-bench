"""Scenarios available to the benchmark runner."""

from ..contracts import Scenario

SCENARIOS = ("native-recovery", "lost-response")


def load_scenario(name: str) -> Scenario:
    if name == "native-recovery":
        from . import native_recovery

        return native_recovery
    if name == "lost-response":
        from . import lost_response

        return lost_response
    raise ValueError(f"Unknown scenario {name!r}. Choose from {', '.join(SCENARIOS)}.")

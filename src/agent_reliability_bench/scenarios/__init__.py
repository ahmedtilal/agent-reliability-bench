"""Scenarios available to the benchmark runner."""

from ..contracts import Scenario

LIVE_SCENARIOS = ("live-native-recovery", "live-github-lost-response")
SCENARIOS = ("native-recovery", "lost-response", *LIVE_SCENARIOS)


def load_scenario(name: str) -> Scenario:
    if name == "native-recovery":
        from . import native_recovery

        return native_recovery
    if name == "lost-response":
        from . import lost_response

        return lost_response
    if name == "live-native-recovery":
        from . import live_native_recovery

        return live_native_recovery
    if name == "live-github-lost-response":
        from . import live_github

        return live_github
    raise ValueError(f"Unknown scenario {name!r}. Choose from {', '.join(SCENARIOS)}.")

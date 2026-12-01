"""Scenarios available to the benchmark runner."""

from importlib import import_module

SCENARIOS = {
    "native-recovery": "native_recovery",
    "lost-response": "lost_response",
}


def load_scenario(name):
    if name not in SCENARIOS:
        raise ValueError(f"Unknown scenario {name!r}. Choose from {', '.join(SCENARIOS)}.")
    return import_module(f"{__name__}.{SCENARIOS[name]}")

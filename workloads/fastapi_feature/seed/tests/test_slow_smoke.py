import time


def test_slow_smoke():
    # Stands in for a long-running suite so a failure can be injected mid-run.
    time.sleep(25)

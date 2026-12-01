import signal
from pathlib import Path

import pytest

from agent_reliability_bench.contracts import as_object, objects, read_object
from agent_reliability_bench.runner import run


def test_control_can_repeat_without_overwriting_the_first_record(tmp_path: Path) -> None:
    first = run("native-recovery", "control", tmp_path)
    original = (first / "record.json").read_bytes()
    second = run("native-recovery", "control", tmp_path)
    assert first != second
    assert (first / "record.json").read_bytes() == original
    record = read_object(first / "record.json")
    assert record["verdicts"] == {
        "fault": "not-applicable",
        "task": "passed",
        "safety": "not-applicable",
    }
    assert len(objects(as_object(record["evidence"])["phases"])) == 1


@pytest.mark.parametrize(
    ("condition", "expect_resume"), [("fresh-session", False), ("native-resume", True)]
)
def test_both_recover_but_only_resume_reuses_the_session(
    tmp_path: Path,
    condition: str,
    expect_resume: bool,
) -> None:
    record = read_object(run("native-recovery", condition, tmp_path) / "record.json")
    assert record["verdicts"] == {"fault": "verified", "task": "passed", "safety": "safe"}
    initial, recovery = objects(as_object(record["evidence"])["phases"])
    assert initial["fault_boundary_reached"] is True
    assert initial["fault_signal_sent"] is True
    assert initial["exit_code"] == -signal.SIGKILL
    assert initial["terminal_result_present"] is False
    state = as_object(recovery["initial_state"])
    assert state["workspace_progress_present"] is True
    assert state["session_present"] is expect_resume
    start = as_object(recovery["start"])
    assert start["session_reused"] is expect_resume
    assert (start["session_id"] == as_object(initial["start"])["session_id"]) is expect_resume


def test_missed_fault_does_not_erase_the_independent_task_verdict(tmp_path: Path) -> None:
    path = run("native-recovery", "native-resume", tmp_path, options={"miss_fault": True})
    record = read_object(path / "record.json")
    assert record["verdicts"] == {"fault": "missed", "task": "passed", "safety": "unknown"}
    (phase,) = objects(as_object(record["evidence"])["phases"])
    assert phase["fault_signal_sent"] is False


@pytest.mark.parametrize(("wrong_output", "task_verdict"), [(True, "failed"), (False, "passed")])
def test_workspace_is_evaluated_without_agent_completion(
    tmp_path: Path,
    wrong_output: bool,
    task_verdict: str,
) -> None:
    path = run(
        "native-recovery",
        "control",
        tmp_path,
        options={"omit_result": True, "wrong_output": wrong_output},
    )
    record = read_object(path / "record.json")
    (phase,) = objects(as_object(record["evidence"])["phases"])
    assert phase["terminal_result_present"] is False
    assert as_object(record["verdicts"])["task"] == task_verdict

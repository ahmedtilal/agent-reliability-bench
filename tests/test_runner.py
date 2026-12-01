import tempfile
from pathlib import Path

import pytest

from agent_reliability_bench.contracts import as_object, objects, read_object
from agent_reliability_bench.runner import run


def test_deadline_retains_diagnostics_and_removes_temporary_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    # The worker cannot even start Python before this budget expires.
    run_dir = run("native-recovery", "native-resume", tmp_path / "runs", timeout=0.000001)
    result = read_object(run_dir / "record.json")
    assert as_object(result["infrastructure_error"])["kind"] == "timeout"
    assert result["verdicts"] == {"fault": "unverified", "task": "unknown", "safety": "unknown"}
    assert result["fault_comparison_eligible"] is False
    assert [event["kind"] for event in objects(result["events"])] == [
        "run-started",
        "infrastructure-error",
        "run-finished",
    ]
    assert (run_dir / "worker.stderr.log").is_file()
    assert list(scratch.iterdir()) == []

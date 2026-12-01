import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_reliability_bench.__main__ import main
from agent_reliability_bench.contracts import as_object, objects, read_object
from agent_reliability_bench.rescore import rescore
from agent_reliability_bench.runner import run


@pytest.mark.parametrize(
    ("field", "value"),
    [("repetitions", "2"), ("timeout_seconds", True), ("conditions", []), ("unknown", True)],
)
def test_invalid_experiment_is_rejected_before_starting_a_run(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    field: str,
    value: object,
) -> None:
    settings = {"scenario": "native-recovery", "conditions": ["control"], field: value}
    config = tmp_path / "experiment.json"
    config.write_text(json.dumps(settings), encoding="utf-8")
    results = tmp_path / "runs"

    with pytest.raises(SystemExit) as error:
        main(["run", str(config), "--output", str(results)])

    assert error.value.code == 2
    assert field in capsys.readouterr().err
    assert not results.exists()


def test_direct_run_rejects_an_invalid_deadline(tmp_path: Path) -> None:
    results = tmp_path / "runs"
    with pytest.raises(ValidationError, match="timeout"):
        run("native-recovery", "control", results, timeout=float("inf"))
    assert not results.exists()


def test_rescore_rejects_a_string_where_nested_evidence_requires_an_integer(tmp_path: Path) -> None:
    run_dir = run("lost-response", "single-effect", tmp_path)
    path = run_dir / "record.json"
    record = read_object(path)
    evidence = as_object(record["evidence"])
    events = objects(evidence["api_events"])
    events[0]["sequence"] = "1"
    evidence["api_events"] = events
    record["evidence"] = evidence
    path.write_text(json.dumps(record), encoding="utf-8")
    archived = path.read_bytes()

    result = read_object(rescore(run_dir))

    assert result["status"] == "insufficient-evidence"
    assert "api_events.0.sequence" in str(result["reason"])
    assert path.read_bytes() == archived

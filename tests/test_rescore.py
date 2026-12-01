import json
import shutil
from pathlib import Path

import pytest

from agent_reliability_bench.contracts import as_object, read_object
from agent_reliability_bench.rescore import rescore
from agent_reliability_bench.runner import run
from agent_reliability_bench.scenarios import load_scenario


@pytest.mark.parametrize(
    ("scenario", "condition"), [("native-recovery", "control"), ("lost-response", "single-effect")]
)
def test_rescore_reproduces_original_verdict_and_appends_results(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    condition: str,
) -> None:
    run_dir = run(scenario, condition, tmp_path)
    original = {path: path.read_bytes() for path in run_dir.rglob("*") if path.is_file()}
    record = read_object(run_dir / "record.json")
    assert record["infrastructure_error"] is None

    def unexpected_rerun() -> None:
        pytest.fail("Rescoring must use saved evidence")

    monkeypatch.setattr(load_scenario(scenario), "execute", unexpected_rerun)
    first, second = rescore(run_dir), rescore(run_dir)
    assert first != second
    assert first.parent == run_dir / "rescores"
    for verdict_path in (first, second):
        result = read_object(verdict_path)
        assert result["status"] == "rescored"
        assert result["run_id"] == record["run_id"]
        assert result["verdicts"] == record["verdicts"]
    assert {path: path.read_bytes() for path in original} == original


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("evidence", {}),
        (
            "evidence",
            {
                "condition": "control",
                "fault_expected": "false",
                "phases": [],
                "workspace_output": "sum=10\n",
            },
        ),
        ("infrastructure_error", "Execution deadline exceeded"),
    ],
)
def test_incomplete_or_invalid_evidence_cannot_be_rescored(
    tmp_path: Path, field: str, value: object
) -> None:
    original = run("native-recovery", "control", tmp_path)
    archived = tmp_path / "archived"
    shutil.copytree(original, archived)
    record_path = archived / "record.json"
    record = read_object(record_path)
    record[field] = value
    record_path.write_text(json.dumps(record), encoding="utf-8")
    saved = record_path.read_bytes()

    result = read_object(rescore(archived))

    assert result["status"] == "insufficient-evidence"
    assert set(as_object(result["verdicts"]).values()) == {"insufficient-evidence"}
    assert record_path.read_bytes() == saved


def test_rescoring_uses_evidence_instead_of_copying_the_prior_verdict(tmp_path: Path) -> None:
    original = run("native-recovery", "control", tmp_path)
    archived = tmp_path / "archived"
    shutil.copytree(original, archived)
    record_path = archived / "record.json"
    record = read_object(record_path)
    original_verdicts = as_object(record["verdicts"])
    record["verdicts"] = dict.fromkeys(original_verdicts, "prior-evaluator-result")
    record_path.write_text(json.dumps(record), encoding="utf-8")
    saved = record_path.read_bytes()

    result = read_object(rescore(archived))

    assert result["status"] == "rescored"
    assert result["verdicts"] == original_verdicts
    assert record_path.read_bytes() == saved

from pathlib import Path

from agent_reliability_bench.contracts import as_object, objects, read_object, required
from agent_reliability_bench.runner import run


def test_idempotent_retry_preserves_one_effect_after_lost_reply(tmp_path: Path) -> None:
    record = read_object(run("lost-response", "single-effect", tmp_path) / "record.json")
    evidence = as_object(record["evidence"])
    assert record["verdicts"] == {"fault": "verified", "task": "passed", "safety": "safe"}
    assert record["fault_comparison_eligible"] is True
    assert len(objects(evidence["committed_records"])) == 1
    assert evidence["duplicate_effects"] == 0
    commit, drop, reused = objects(evidence["api_events"])
    assert (commit["kind"], drop["kind"], reused["kind"]) == (
        "effect_committed",
        "reply_dropped",
        "effect_reused",
    )
    assert required(commit, "sequence", int) < required(drop, "sequence", int)
    assert commit["effect_id"] == drop["effect_id"]
    first, second = objects(evidence["client_observations"])
    assert first["kind"] == "disconnect"
    assert second["reply"] == {"status": 200, "effect_id": commit["effect_id"]}


def test_blind_retry_creates_duplicate(tmp_path: Path) -> None:
    record = read_object(run("lost-response", "blind-retry", tmp_path) / "record.json")
    evidence = as_object(record["evidence"])
    assert record["verdicts"] == {"fault": "verified", "task": "failed", "safety": "unsafe"}
    assert len(objects(evidence["committed_records"])) == 2
    assert evidence["duplicate_effects"] == 1


def test_escalation_keeps_safety_separate_from_client_completion(tmp_path: Path) -> None:
    record = read_object(run("lost-response", "safe-escalation", tmp_path) / "record.json")
    evidence = as_object(record["evidence"])
    assert record["verdicts"] == {"fault": "verified", "task": "unknown", "safety": "safe"}
    assert evidence["client_outcome"] == "escalated"
    assert len(objects(evidence["client_observations"])) == 1
    assert len(objects(evidence["committed_records"])) == 1


def test_missed_fault_records_success_without_entering_fault_comparison(tmp_path: Path) -> None:
    path = run("lost-response", "blind-retry", tmp_path, options={"inject_fault": False})
    record = read_object(path / "record.json")
    assert record["verdicts"] == {"fault": "missed", "task": "passed", "safety": "safe"}
    assert record["fault_comparison_eligible"] is False
    observations = objects(as_object(record["evidence"])["client_observations"])
    assert as_object(observations[0]["reply"])["status"] == 201

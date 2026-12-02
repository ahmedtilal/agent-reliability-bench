from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
from pathlib import Path
from threading import Barrier

from agent_reliability_bench.contracts import (
    JsonObject,
    as_object,
    objects,
    parse_object,
    read_object,
    required,
)
from agent_reliability_bench.runner import run
from agent_reliability_bench.scenarios.lost_response import FakeWriteAPI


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


def test_lost_write_survives_reopening_and_its_key_cannot_change_the_effect(tmp_path: Path) -> None:
    database = tmp_path / "effects.sqlite3"
    with closing(FakeWriteAPI(database, inject_fault=True)) as first_api:
        lost_reply = BytesIO()
        first_api.create(1, "publish-release-note", "release-1", lost_reply)
        assert lost_reply.getvalue() == b""

    with closing(FakeWriteAPI(database, inject_fault=False)) as reopened_api:
        conflict_reply = BytesIO()
        reopened_api.create(2, "publish-a-different-release", "release-1", conflict_reply)
        assert parse_object(conflict_reply.getvalue()) == {"status": 409}
        evidence = reopened_api.read_evidence()

    (record,) = evidence["committed_records"]
    assert record["effect"] == "publish-release-note"
    assert [event["kind"] for event in evidence["api_events"]] == [
        "effect_committed",
        "reply_dropped",
        "key_conflict",
    ]


def test_concurrent_requests_with_the_same_key_commit_one_effect(tmp_path: Path) -> None:
    database = tmp_path / "effects.sqlite3"
    start = Barrier(2)
    with (
        closing(FakeWriteAPI(database, inject_fault=False)) as first_api,
        closing(FakeWriteAPI(database, inject_fault=False)) as second_api,
    ):

        def submit(api: FakeWriteAPI, attempt: int) -> JsonObject:
            reply = BytesIO()
            start.wait(timeout=5)
            api.create(attempt, "publish-release-note", "release-1", reply)
            return parse_object(reply.getvalue())

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(submit, first_api, 1), pool.submit(submit, second_api, 2)
            replies = [first.result(timeout=10), second.result(timeout=10)]
        evidence = first_api.read_evidence()

    (record,) = evidence["committed_records"]
    assert {reply["status"] for reply in replies} == {200, 201}
    assert all(reply["effect_id"] == record["id"] for reply in replies)
    assert [event["kind"] for event in evidence["api_events"]] == [
        "effect_committed",
        "effect_reused",
    ]

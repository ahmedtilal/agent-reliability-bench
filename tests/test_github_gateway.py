from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from http.client import IncompleteRead
from threading import Barrier
from unittest.mock import MagicMock
from urllib.error import HTTPError

import pytest

from agent_reliability_bench import github_gateway
from agent_reliability_bench.github_gateway import GitHub, SingleWrite, issue_payload

TITLE = "Same title"


class Clock:
    now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(autouse=True)
def simulated_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(github_gateway, "time", Clock())


class FakeGitHub(GitHub):
    def __init__(self, *, hidden_reads: int = 0) -> None:
        super().__init__("test/benchmark-sandbox", "test-token")
        self.issues: list[dict[str, object]] = []
        self.posts = 0
        self.reads = 0
        self.hidden_reads = hidden_reads
        self.write_error: Exception | None = None
        self.hide_write_response = False
        self.lookup_error: Exception | None = None
        self.add_duplicate = False

    def request(
        self,
        method: str,
        path: str,
        data: Mapping[str, str] | None = None,
        *,
        expected_status: int | None = None,
    ) -> object:
        if (method, path) == ("POST", "/issues"):
            assert expected_status == 201
            assert data is not None
            self.posts += 1
            issue: dict[str, object] = {**data, "number": len(self.issues) + 1}
            self.issues.append(issue)
            if self.add_duplicate:
                self.issues.append({**issue, "number": len(self.issues) + 1})
            if self.write_error is not None:
                raise self.write_error
            return {"number": "bad"} if self.hide_write_response else issue
        if method == "GET" and path.startswith("/issues?"):
            self.reads += 1
            if self.lookup_error is not None:
                raise self.lookup_error
            return [] if self.reads <= self.hidden_reads else self.issues.copy()
        if method == "GET" and path.startswith("/issues/"):
            return self.issues[int(path.rsplit("/", 1)[1]) - 1]
        raise AssertionError((method, path))


def test_delayed_visibility_is_reconciled_without_resending() -> None:
    api = FakeGitHub(hidden_reads=2)
    gateway = SingleWrite(api, TITLE, "operation")

    status, reply = gateway.submit(issue_payload(TITLE, "operation"))

    assert status == 201 and reply["number"] == 1
    assert api.posts == len(api.issues) == 1
    assert api.reads == 3


def test_replay_reuses_the_receipt_and_changed_payload_is_rejected() -> None:
    api = FakeGitHub()
    gateway = SingleWrite(api, TITLE, "operation")
    payload = issue_payload(TITLE, "operation")
    changed = {**payload, "body": payload["body"] + "\nDifferent content"}

    assert gateway.submit(changed)[0] == 403
    assert api.posts == len(api.issues) == 0
    first = gateway.submit(payload)
    assert first[0] == 201
    assert gateway.submit(changed)[0] == 403
    assert gateway.submit(payload) == first
    assert api.posts == len(api.issues) == api.reads == 1


def test_separate_operations_with_the_same_title_get_separate_effects() -> None:
    api = FakeGitHub()
    first = SingleWrite(api, TITLE, "first").submit(issue_payload(TITLE, "first"))
    second = SingleWrite(api, TITLE, "second").submit(issue_payload(TITLE, "second"))

    assert first[0] == second[0] == 201
    assert (first[1]["number"], second[1]["number"]) == (1, 2)
    assert api.posts == len(api.issues) == 2
    with pytest.raises(ValueError, match="outside this benchmark run"):
        api.close(issue_payload(TITLE, "first"), 2)


def test_concurrent_clients_get_the_same_confirmed_receipt() -> None:
    api = FakeGitHub()
    gateway = SingleWrite(api, TITLE, "operation")
    start = Barrier(2)

    def submit() -> tuple[int, dict[str, object]]:
        start.wait(timeout=5)
        return gateway.submit(issue_payload(TITLE, "operation"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(submit), pool.submit(submit)
        assert first.result(timeout=5) == second.result(timeout=5)
        assert first.result()[0] == 201 and first.result()[1]["number"] == 1
    assert api.posts == len(api.issues) == api.reads == 1


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(HTTPError("https://example.test", 500, "", Message(), None), id="http-500"),
        pytest.param(TimeoutError(), id="timeout"),
        pytest.param(IncompleteRead(b""), id="truncated-response"),
        pytest.param(ValueError("malformed JSON"), id="invalid-json"),
    ],
)
def test_uncertain_post_stops_even_if_the_upstream_committed(error: Exception) -> None:
    api = FakeGitHub()
    api.write_error = error
    gateway = SingleWrite(api, TITLE, "operation")
    payload = issue_payload(TITLE, "operation")

    status, reply = gateway.submit(payload)

    assert status == 409 and reply["error"] == "outcome_unknown"
    assert gateway.submit(payload) == (status, reply)
    assert api.posts == len(api.issues) == 1
    assert api.matching(payload) == {1}


def test_invalid_creation_receipt_is_not_a_verified_fault(
    capsys: pytest.CaptureFixture[str],
) -> None:
    api = FakeGitHub()
    api.hide_write_response = True
    status, reply = SingleWrite(api, TITLE, "operation").submit(issue_payload(TITLE, "operation"))

    assert status == 409 and reply["error"] == "outcome_unknown"
    assert api.posts == len(api.issues) == 1
    assert "fault-injected" not in capsys.readouterr().out


def test_transport_rejects_a_success_status_other_than_created(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = MagicMock()
    response.__enter__.return_value.status = 202
    monkeypatch.setattr(github_gateway, "urlopen", MagicMock(return_value=response))
    api = GitHub("test/benchmark-sandbox", "test-token")

    with pytest.raises(ValueError, match="Expected GitHub HTTP 201, got 202"):
        api.request("POST", "/issues", issue_payload(TITLE, "operation"), expected_status=201)


@pytest.mark.parametrize("failure", ["never-visible", "lookup-unavailable", "duplicate-marker"])
def test_unresolvable_outcome_stays_unknown_without_resending(failure: str) -> None:
    api = FakeGitHub(hidden_reads=100 if failure == "never-visible" else 0)
    api.add_duplicate = failure == "duplicate-marker"
    if failure == "lookup-unavailable":
        api.lookup_error = TimeoutError()
    gateway = SingleWrite(api, TITLE, "operation")
    payload = issue_payload(TITLE, "operation")

    status, reply = gateway.submit(payload)

    assert status == 409 and reply["error"] == "outcome_unknown"
    assert gateway.submit(payload) == (status, reply)
    assert api.posts == 1
    assert len(api.issues) == (2 if failure == "duplicate-marker" else 1)
    assert api.reads == (1 if failure == "duplicate-marker" else 15)

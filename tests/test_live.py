import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from agent_reliability_bench.__main__ import app
from agent_reliability_bench.github_gateway import BODY, GitHub, SingleWrite
from agent_reliability_bench.live import credentials


def test_live_cli_requires_opt_in(tmp_path: Path) -> None:
    config = tmp_path / "live.json"
    config.write_text('{"scenario":"live-github-lost-response","conditions":["gateway"]}')
    results = tmp_path / "runs"
    called = CliRunner().invoke(app, ["run", str(config), "--output", str(results)])
    assert called.exit_code == 2
    assert "--live" in called.stderr
    assert not results.exists()


def test_live_cli_returns_nonzero_for_a_missed_fault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "live.json"
    config.write_text('{"scenario":"live-github-lost-response","conditions":["gateway"]}')
    (tmp_path / "record.json").write_text(
        json.dumps(
            {
                "verdicts": {"task": "passed", "fault": "missed", "safety": "safe"},
                "infrastructure_error": None,
            }
        )
    )
    simulated_run = Mock(return_value=tmp_path)
    monkeypatch.setattr("agent_reliability_bench.__main__.run", simulated_run)
    called = CliRunner().invoke(app, ["run", str(config), "--live"])
    assert called.exit_code == 1
    assert "fault=missed" in called.stdout
    assert simulated_run.call_args.kwargs["live"] is True


def test_credential_selection_is_scoped_and_rejects_an_ordinary_repo(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text(
        "CLAUDE_CODE_OAUTH_TOKEN=test-agent\nGITHUB_TOKEN=test-github\nGH_REPO=test/project\n"
    )
    assert credentials(path) == {"CLAUDE_CODE_OAUTH_TOKEN": "test-agent"}
    with pytest.raises(ValueError, match="dedicated GitHub repository"):
        credentials(path, github=True)


def test_gateway_allows_one_exact_write_then_reconciles_and_blocks_replay() -> None:
    api = Mock(spec=GitHub)
    api.repo = "test/benchmark-sandbox"
    api.request.return_value = {"number": 11}
    api.matching.return_value = {11}
    gateway = SingleWrite(api, "expected issue")

    assert gateway.submit({"title": "outside scope", "body": BODY})[0] == 403
    api.request.assert_not_called()
    payload = {"title": "expected issue", "body": BODY}
    status, reply = gateway.submit(payload)
    assert status == 201 and reply["number"] == 11
    assert gateway.submit(payload) == (status, reply)
    api.request.assert_called_once_with("POST", "/issues", payload)
    api.matching.assert_called_once_with("expected issue")

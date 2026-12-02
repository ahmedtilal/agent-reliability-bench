import json
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from agent_reliability_bench.__main__ import app
from agent_reliability_bench.github_gateway import issue_payload, issue_title
from agent_reliability_bench.live import cleanup, credentials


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


def test_cleanup_reconstructs_the_issue_identity_after_worker_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id = "1" * 32
    api = Mock()
    api.matching.return_value = {42}
    api.close.return_value = True
    monkeypatch.setattr(
        "agent_reliability_bench.live.subprocess.run",
        Mock(return_value=CompletedProcess(["docker"], 0, stdout="", stderr="")),
    )
    monkeypatch.setattr(
        "agent_reliability_bench.live.credentials",
        Mock(return_value={"GH_REPO": "test/benchmark-sandbox", "GITHUB_TOKEN": "test-token"}),
    )
    monkeypatch.setattr("agent_reliability_bench.live.GitHub", Mock(return_value=api))

    assert (
        cleanup("live-github-lost-response", run_id, tmp_path / ".env", github_verified=False)
        is None
    )
    expected = issue_payload(issue_title(run_id), run_id)
    api.matching.assert_called_once_with(expected)
    api.close.assert_called_once_with(expected, 42)

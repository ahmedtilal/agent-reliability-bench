import json
from pathlib import Path

from typer.testing import CliRunner

from agent_reliability_bench.__main__ import app
from agent_reliability_bench.contracts import read_object


def test_cli_lists_conditions_runs_an_experiment_and_rescores_it(tmp_path: Path) -> None:
    cli = CliRunner()
    listed = cli.invoke(app, ["list"])
    assert listed.exit_code == 0
    assert "native-recovery\tcontrol\tfresh-session\tnative-resume" in listed.stdout

    config = tmp_path / "control.json"
    config.write_text(json.dumps({"scenario": "native-recovery", "conditions": ["control"]}))
    executed = cli.invoke(app, ["run", str(config), "--output", str(tmp_path / "runs")])
    assert executed.exit_code == 0, executed.output
    condition, verdicts, run_dir = executed.stdout.strip().split("\t")
    assert condition == "control"
    assert "task=passed" in verdicts

    rescored = cli.invoke(app, ["rescore", run_dir])
    assert rescored.exit_code == 0, rescored.output
    path = Path(rescored.stdout.strip())
    assert path.parent == Path(run_dir) / "rescores"
    assert read_object(path)["status"] == "rescored"


def test_cli_exits_one_when_the_run_has_an_infrastructure_error(tmp_path: Path) -> None:
    config = tmp_path / "deadline.json"
    config.write_text(
        json.dumps(
            {
                "scenario": "native-recovery",
                "conditions": ["control"],
                "timeout_seconds": 0.000001,
            }
        )
    )
    result = CliRunner().invoke(app, ["run", str(config), "--output", str(tmp_path / "runs")])
    assert result.exit_code == 1
    run_dir = Path(result.stdout.strip().split("\t")[-1])
    assert read_object(run_dir / "record.json")["infrastructure_error"] is not None

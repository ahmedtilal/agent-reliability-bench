"""Run named experiments and rescore their saved records."""

from pathlib import Path
from typing import Annotated

import typer
from pydantic import Field, field_validator

from .contracts import JsonObject, PositiveSeconds, StrictModel, as_object, read_object
from .rescore import rescore
from .runner import run
from .scenarios import SCENARIOS, load_scenario

app = typer.Typer(
    help="Run named experiments and rescore their saved records.",
    context_settings={"help_option_names": ["-h", "--help"]},
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,
)


class ExperimentConfiguration(StrictModel):
    scenario: str
    conditions: Annotated[list[str], Field(min_length=1)]
    repetitions: Annotated[int, Field(gt=0)] = 1
    timeout_seconds: PositiveSeconds = 10
    options: JsonObject = Field(default_factory=dict)

    @field_validator("conditions")
    @classmethod
    def unique_conditions(cls, conditions: list[str]) -> list[str]:
        if len(set(conditions)) != len(conditions):
            raise ValueError("List each condition once and use repetitions to repeat it")
        return conditions


@app.command("list")
def list_conditions() -> None:
    """List available scenarios and conditions."""
    for scenario in SCENARIOS:
        typer.echo("\t".join((scenario, *sorted(load_scenario(scenario).CONDITIONS))))


@app.command("run")
def run_experiment(
    experiment: Annotated[Path, typer.Argument(help="Path to an experiment JSON file.")],
    output: Annotated[Path, typer.Option("--output", help="Directory for new run records.")] = Path(
        "results/framework"
    ),
) -> None:
    """Execute a named experiment configuration."""
    try:
        configuration = ExperimentConfiguration.model_validate_json(experiment.read_bytes())
        supported = load_scenario(configuration.scenario).CONDITIONS
        for condition in configuration.conditions:
            if condition not in supported:
                raise ValueError(
                    f"Unknown condition {condition!r} for {configuration.scenario}. "
                    f"Choose from {', '.join(supported)}."
                )
        failed = False
        for condition in configuration.conditions:
            for _ in range(configuration.repetitions):
                run_dir = run(
                    configuration.scenario,
                    condition,
                    output,
                    timeout=configuration.timeout_seconds,
                    options=configuration.options,
                )
                record = read_object(run_dir / "record.json")
                verdicts = " ".join(
                    f"{key}={value}" for key, value in as_object(record["verdicts"]).items()
                )
                typer.echo(f"{condition}\t{verdicts}\t{run_dir}")
                failed = failed or record["infrastructure_error"] is not None
    except (OSError, ValueError, KeyError) as exc:
        raise typer.BadParameter(str(exc), param_hint="EXPERIMENT") from exc
    if failed:
        raise typer.Exit(code=1)


@app.command("rescore")
def rescore_run(run_dir: Annotated[Path, typer.Argument(help="Directory of a saved run.")]) -> None:
    """Reevaluate a saved run without rerunning it."""
    try:
        result = rescore(run_dir)
    except (OSError, ValueError, KeyError) as exc:
        raise typer.BadParameter(str(exc), param_hint="RUN_DIR") from exc
    typer.echo(str(result))


def main() -> None:
    app()


if __name__ == "__main__":
    main()

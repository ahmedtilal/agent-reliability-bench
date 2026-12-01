"""Run named experiments and rescore their saved records."""

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator

from .contracts import JsonObject, PositiveSeconds, StrictModel, as_object, read_object
from .rescore import rescore
from .runner import run
from .scenarios import SCENARIOS, load_scenario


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


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list available scenarios and conditions")
    execute = commands.add_parser("run", help="execute a named experiment configuration")
    execute.add_argument("experiment", type=Path)
    execute.add_argument("--output", type=Path, default=Path("results/framework"))
    score = commands.add_parser("rescore", help="reevaluate a saved run without rerunning it")
    score.add_argument("run_dir", type=Path)
    args = parser.parse_args(argv)

    try:
        if args.command == "list":
            for scenario in SCENARIOS:
                print(scenario, *sorted(load_scenario(scenario).CONDITIONS), sep="\t")
            return 0
        if args.command == "rescore":
            print(rescore(args.run_dir))
            return 0
        experiment = ExperimentConfiguration.model_validate_json(args.experiment.read_bytes())
        supported = load_scenario(experiment.scenario).CONDITIONS
        for condition in experiment.conditions:
            if condition not in supported:
                raise ValueError(
                    f"Unknown condition {condition!r} for {experiment.scenario}. "
                    f"Choose from {', '.join(supported)}."
                )
        failed = False
        for condition in experiment.conditions:
            for _ in range(experiment.repetitions):
                run_dir = run(
                    experiment.scenario,
                    condition,
                    args.output,
                    timeout=experiment.timeout_seconds,
                    options=experiment.options,
                )
                record = read_object(run_dir / "record.json")
                verdicts = " ".join(
                    f"{key}={value}" for key, value in as_object(record["verdicts"]).items()
                )
                print(f"{condition}\t{verdicts}\t{run_dir}")
                failed = failed or record["infrastructure_error"] is not None
        return int(failed)
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())

"""Run named experiments and rescore their saved records."""

import argparse
from collections.abc import Sequence
from pathlib import Path

from .contracts import JsonObject, as_object, read_object
from .rescore import rescore
from .runner import run
from .scenarios import SCENARIOS, load_scenario


def _experiment(path: Path) -> tuple[str, list[str], int, float, JsonObject]:
    config = read_object(path)
    allowed = {"scenario", "conditions", "repetitions", "timeout_seconds", "options"}
    if config.keys() - allowed:
        raise ValueError(
            "Expected an experiment object with scenario, conditions and optional run settings"
        )
    name, conditions = config.get("scenario"), config.get("conditions")
    if not isinstance(name, str) or not isinstance(conditions, list) or not conditions:
        raise ValueError("Select a scenario and at least one condition")
    supported = load_scenario(name).CONDITIONS
    selected: list[str] = []
    for condition in conditions:
        if not isinstance(condition, str) or condition not in supported:
            raise ValueError(f"Unknown condition for {name}. Choose from {', '.join(supported)}.")
        selected.append(condition)
    if len(set(selected)) != len(selected):
        raise ValueError("List each condition once and use repetitions to repeat it")
    repetitions = config.get("repetitions", 1)
    if type(repetitions) is not int or repetitions < 1:
        raise ValueError("Repetitions must be a positive integer")
    timeout = config.get("timeout_seconds", 10)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise ValueError("Timeout must be a finite positive number of seconds")
    return name, selected, repetitions, timeout, as_object(config.get("options", {}))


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
        name, conditions, repetitions, timeout, options = _experiment(args.experiment)
        failed = False
        for condition in conditions:
            for _ in range(repetitions):
                run_dir = run(name, condition, args.output, timeout=timeout, options=options)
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

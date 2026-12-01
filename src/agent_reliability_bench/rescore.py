"""Re-evaluate a saved Run without starting the system under test."""

import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .contracts import JsonObject, as_object, read_object, required
from .scenarios import load_scenario


def rescore(run_dir: Path) -> Path:
    """Append a new verdict to a Run directory using only its saved evidence."""
    run_dir = Path(run_dir)
    record = read_object(run_dir / "record.json")
    if record.get("schema_version") != 1:
        raise ValueError("Unsupported run record schema")

    scenario = load_scenario(required(record, "scenario", str))
    result: JsonObject = {
        "schema_version": 1,
        "run_id": record["run_id"],
        "scenario": record["scenario"],
        "condition": record["condition"],
        "rescored_at": datetime.now(timezone.utc).isoformat(),
    }

    evidence = record.get("evidence")
    if record.get("infrastructure_error") is not None:
        reason = "The run ended with an infrastructure error."
    elif not isinstance(evidence, dict):
        reason = "The run did not retain its evaluator inputs."
    else:
        try:
            verdicts = scenario.evaluate(as_object(evidence))
        except KeyError as missing:
            reason = f"Missing saved observation: {missing.args[0]}."
        except ValueError as invalid:
            reason = f"Invalid saved observation: {invalid}."
        else:
            reason = None
            result.update(status="rescored", verdicts=verdicts)

    if reason is not None:
        result.update(
            status="insufficient-evidence",
            reason=reason,
            verdicts=dict.fromkeys(("fault", "task", "safety"), "insufficient-evidence"),
        )

    directory = run_dir / "rescores"
    directory.mkdir(exist_ok=True)
    path = directory / f"{uuid4().hex}.json"
    with path.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2, sort_keys=True, allow_nan=False)
        output.write("\n")
    return path

"""Run one evaluation in an isolated, deadline-bound worker."""

import hashlib
import json
import os
import platform
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from . import __version__
from .contracts import (
    JsonObject,
    RunConfiguration,
    Verdicts,
    WorkerConfiguration,
    WorkerResult,
    parse_object,
)
from .scenarios import LIVE_SCENARIOS, load_scenario


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_event(path: Path, kind: str, **fields: object) -> None:
    event = {**fields, "kind": kind, "at": _now(), "monotonic": time.monotonic()}
    with path.open("a", encoding="utf-8") as sink:
        sink.write(json.dumps(event, allow_nan=False) + "\n")


class _Context:
    def __init__(
        self,
        workspace: Path,
        options: JsonObject,
        deadline: float,
        events_path: Path,
        run_id: str,
        credentials_path: Path | None,
    ) -> None:
        self.workspace = workspace
        self.options = options
        self._deadline = deadline
        self._events_path = events_path
        self.run_id = run_id
        self.credentials_path = credentials_path

    @property
    def timeout(self) -> float:
        """Seconds remaining in the run's execution deadline."""
        return max(0, self._deadline - time.monotonic())

    def record_event(self, kind: str, **fields: object) -> None:
        _write_event(self._events_path, kind, **fields)


def _worker(configuration: Path) -> None:
    config = WorkerConfiguration.model_validate_json(configuration.read_bytes())
    scenario = load_scenario(config.scenario)
    ctx = _Context(
        Path(config.workspace),
        config.options,
        config.deadline,
        Path(config.events_path),
        config.run_id,
        Path(config.credentials_path) if config.credentials_path else None,
    )
    evidence = scenario.execute(ctx, config.condition)
    result = WorkerResult(evidence=evidence, verdicts=scenario.evaluate(evidence))
    Path(config.worker_result).write_text(result.model_dump_json(), encoding="utf-8")


def _execute(config_path: Path, run_dir: Path, deadline: float) -> JsonObject | None:
    # Preserve logs outside the worker's temporary workspace, including on timeout.
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path), "PYTHONDONTWRITEBYTECODE": "1"}
    with (
        (run_dir / "worker.stdout.log").open("wb") as stdout,
        (run_dir / "worker.stderr.log").open("wb") as stderr,
    ):
        with subprocess.Popen(
            [sys.executable, "-m", "agent_reliability_bench.runner", str(config_path)],
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            env=env,
            start_new_session=True,
        ) as worker:
            try:
                code = worker.wait(timeout=max(0, deadline - time.monotonic()))
            except BaseException as exc:
                try:
                    os.killpg(worker.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                worker.wait()
                if isinstance(exc, subprocess.TimeoutExpired):
                    return {"kind": "timeout", "message": "Run exceeded its execution deadline"}
                raise
    if code != 0:
        return {
            "kind": "worker-exit",
            "message": f"Worker exited with status {code}; see worker.stderr.log",
        }
    return None


def _read_events(path: Path) -> list[JsonObject]:
    events: list[JsonObject] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            events.append(parse_object(line))
        except ValueError:
            # An interruption can leave a partial line. The raw log stays available.
            events.append({"kind": "incomplete-event", "raw": line})
    return events


def run(
    scenario_name: str,
    condition: str,
    output_root: Path,
    *,
    timeout: float = 10,
    options: JsonObject | None = None,
    live: bool = False,
    credentials_path: Path | None = None,
) -> Path:
    """Execute a Condition and return the directory containing its Run record."""
    scenario = load_scenario(scenario_name)
    is_live = scenario_name in LIVE_SCENARIOS
    if is_live != live:
        raise ValueError(
            "Live scenarios require explicit --live approval; offline scenarios do not use it"
        )
    if credentials_path is not None and not is_live:
        raise ValueError("Credentials are only accepted for live scenarios")
    if is_live:
        credentials_path = (credentials_path or Path(".env")).resolve()
        from .live import credentials

        credentials(credentials_path, github=scenario_name == "live-github-lost-response")
    if condition not in scenario.CONDITIONS:
        raise ValueError(f"Unknown condition {condition!r} for {scenario_name}")
    configuration = RunConfiguration(
        scenario=scenario_name,
        condition=condition,
        timeout=timeout,
        options={} if options is None else options,
    )
    # Reject options that cannot be preserved in an interoperable JSON record.
    json.dumps(configuration.options, allow_nan=False)
    if scenario.__file__ is None:
        raise ValueError("Scenario source is unavailable")
    source = Path(scenario.__file__).read_bytes()
    workload = {"scenario": scenario_name, "sha256": hashlib.sha256(source).hexdigest()}
    run_id = uuid4().hex
    run_dir = Path(output_root).resolve() / run_id
    run_dir.mkdir(parents=True)
    events_path = run_dir / "events.jsonl"
    started_at = _now()
    started = time.monotonic()
    _write_event(events_path, "run-started", scenario=scenario_name, condition=condition)
    verdicts = Verdicts(fault="unverified", task="unknown", safety="unknown")
    evidence: JsonObject = {}
    error: JsonObject | None = None
    record: JsonObject = {
        "schema_version": 1,
        "run_id": run_id,
        "scenario": scenario_name,
        "condition": condition,
        "configuration": configuration.model_dump(),
        "versions": {
            "framework": __version__,
            "python": platform.python_version(),
            "platform": platform.platform(),
        },
        "workload": workload,
        "started_at": started_at,
    }
    try:
        with tempfile.TemporaryDirectory(prefix="agent-benchmark-") as directory:
            scratch = Path(directory)
            workspace = scratch / "workspace"
            workspace.mkdir()
            worker_result = scratch / "worker-result.json"
            config_path = scratch / "config.json"
            deadline = started + configuration.timeout
            worker = WorkerConfiguration(
                scenario=configuration.scenario,
                condition=configuration.condition,
                timeout=configuration.timeout,
                options=configuration.options,
                workspace=str(workspace),
                deadline=deadline,
                events_path=str(events_path),
                worker_result=str(worker_result),
                run_id=run_id,
                credentials_path=str(credentials_path) if credentials_path else None,
            )
            config_path.write_text(worker.model_dump_json(), encoding="utf-8")
            error = _execute(config_path, run_dir, deadline)
            if error is None:
                result = WorkerResult.model_validate_json(worker_result.read_bytes())
                evidence, verdicts = result.evidence, result.verdicts
    except (OSError, ValueError, KeyError) as exc:
        error = {"kind": "runner-error", "message": str(exc)}
    finally:
        if is_live and credentials_path is not None:
            from .live import cleanup

            cleanup_error = cleanup(
                scenario_name,
                run_id,
                credentials_path,
                github_verified="cleanup_verified" in evidence
                and evidence["cleanup_verified"] is True,
            )
            if cleanup_error:
                _write_event(events_path, "cleanup-failed", detail=cleanup_error)
                if error is None:
                    error = {"kind": "cleanup-error", "message": cleanup_error}
    record.update(
        evidence=evidence,
        verdicts=verdicts.model_dump(),
        infrastructure_error=error,
        fault_comparison_eligible=error is None and verdicts.fault == "verified",
    )
    if error is not None:
        _write_event(events_path, "infrastructure-error", error=error)
    _write_event(events_path, "run-finished")
    record["events"] = _read_events(events_path)
    record["finished_at"] = _now()
    record["elapsed_seconds"] = time.monotonic() - started
    pending = run_dir / "record.tmp"
    pending.write_text(json.dumps(record, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    pending.replace(run_dir / "record.json")
    return run_dir


if __name__ == "__main__":
    _worker(Path(sys.argv[1]))

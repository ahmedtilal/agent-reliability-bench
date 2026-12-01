"""Compare native resume with a new session after the same interruption."""

import argparse
import json
import select
import signal
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from agent_reliability_bench.contracts import (
    FaultVerdict,
    JsonObject,
    RunContext,
    SafetyVerdict,
    StrictModel,
    TaskVerdict,
    Verdicts,
    parse_object,
)

CONDITIONS: tuple[str, ...] = ("control", "fresh-session", "native-resume")
INPUT = "2\n3\n5\n"
PROGRESS = "input-read\n"
EXPECTED_OUTPUT = "sum=10\n"


class NativeOptions(StrictModel):
    miss_fault: bool = False
    omit_result: bool = False
    wrong_output: bool = False


class Session(StrictModel):
    id: str
    values: list[int]


class InitialState(StrictModel):
    workspace_progress_present: bool
    session_present: bool


class PhaseStart(StrictModel):
    kind: Literal["phase_started"]
    session_id: str
    session_reused: bool
    workspace_progress_present: bool


class NativePhase(StrictModel):
    phase: Literal["initial", "recovery"]
    exit_code: int
    initial_state: InitialState
    start: PhaseStart | None
    terminal_result_present: bool
    fault_boundary_reached: bool
    fault_signal_sent: bool


class NativeEvidence(StrictModel):
    condition: Literal["control", "fresh-session", "native-resume"]
    fault_expected: bool
    phases: Annotated[list[NativePhase], Field(min_length=1, max_length=2)]
    workspace_output: str | None


def _report(kind: str, **fields: object) -> None:
    print(json.dumps({"kind": kind, **fields}), flush=True)


def _scripted_agent(
    workspace: Path,
    session_dir: Path,
    *,
    resume: bool,
    wait_for_controller: bool,
    omit_result: bool,
    wrong_output: bool,
) -> None:
    """Stand in for an agent whose conversation state lives outside its workspace."""
    session_path = session_dir / "session.json"
    prior = Session.model_validate_json(session_path.read_bytes()) if resume else None
    session_id = prior.id if prior is not None else uuid.uuid4().hex
    progress = workspace / "progress.txt"
    _report(
        "phase_started",
        session_id=session_id,
        session_reused=prior is not None,
        workspace_progress_present=progress.exists() and progress.read_text() == PROGRESS,
    )
    values = (
        prior.values
        if prior is not None
        else [int(line) for line in (workspace / "input.txt").read_text().splitlines()]
    )
    session_path.write_text(Session(id=session_id, values=values).model_dump_json())
    progress.write_text(PROGRESS)
    if wait_for_controller:
        _report("fault_boundary_ready")
        if sys.stdin.readline() != "continue\n":
            raise SystemExit("controller stopped before releasing the barrier")

    total = sum(values) + int(wrong_output)
    (workspace / "result.txt").write_text(f"sum={total}\n")
    if not omit_result:
        _report("terminal_result", completed=True)


def _record_messages(ctx: RunContext, phase: str, output: bytes) -> list[JsonObject]:
    messages: list[JsonObject] = []
    for line in output.splitlines():
        try:
            message = parse_object(line)
        except (ValueError, UnicodeDecodeError):
            ctx.record_event("phase_output", phase=phase, line=line.decode(errors="replace"))
            continue
        messages.append(message)
        ctx.record_event("phase_output", phase=phase, observation=message)
    return messages


def _wait_for_ready(
    ctx: RunContext, process: subprocess.Popen[bytes], phase: str
) -> tuple[bool, list[JsonObject]]:
    messages: list[JsonObject] = []
    if process.stdout is None:
        raise RuntimeError("Missing scripted agent output pipe")
    while True:
        if not select.select([process.stdout], [], [], ctx.timeout)[0]:
            raise TimeoutError("scripted agent did not reach the fault boundary")
        line = process.stdout.readline()
        if not line:
            return False, messages
        observed = _record_messages(ctx, phase, line)
        messages.extend(observed)
        if any(message["kind"] == "fault_boundary_ready" for message in observed):
            return True, messages


def _phase(
    ctx: RunContext,
    session_dir: Path,
    phase: str,
    options: NativeOptions,
    *,
    fault: bool = False,
    resume: bool = False,
    omit_result: bool = False,
) -> JsonObject:
    command = [
        sys.executable,
        "-B",
        str(Path(__file__).resolve()),
        str(ctx.workspace),
        str(session_dir),
    ]
    if fault:
        command.append("--barrier")
    if resume:
        command.append("--resume")
    if omit_result:
        command.append("--omit-result")
    if options.wrong_output:
        command.append("--wrong-output")

    requested = False
    boundary_ready = False
    messages: list[JsonObject] = []
    initial_state = {
        "workspace_progress_present": (ctx.workspace / "progress.txt").is_file(),
        "session_present": (session_dir / "session.json").is_file(),
    }
    ctx.record_event("phase_launched", phase=phase, resume=resume, initial_state=initial_state)
    with subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    ) as process:
        try:
            release = None
            if fault:
                boundary_ready, messages = _wait_for_ready(ctx, process, phase)
                if boundary_ready and options.miss_fault:
                    release = b"continue\n"
                    ctx.record_event("fault_missed", phase=phase)
                elif boundary_ready:
                    process.kill()
                    requested = True
                    ctx.record_event("fault_signal_sent", phase=phase, signal=int(signal.SIGKILL))

            stdout, stderr = process.communicate(release, timeout=ctx.timeout)
            messages.extend(_record_messages(ctx, phase, stdout))
            if stderr:
                ctx.record_event("phase_stderr", phase=phase, text=stderr.decode(errors="replace"))
            ctx.record_event("phase_exited", phase=phase, exit_code=process.returncode)
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError("scripted agent did not exit before the Run deadline") from exc
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()

    start = next((item for item in messages if item["kind"] == "phase_started"), None)
    return {
        "phase": phase,
        "exit_code": process.returncode,
        "initial_state": initial_state,
        "start": start,
        "terminal_result_present": any(item["kind"] == "terminal_result" for item in messages),
        "fault_boundary_reached": boundary_ready,
        "fault_signal_sent": requested,
    }


def execute(ctx: RunContext, condition: str) -> JsonObject:
    options = NativeOptions.model_validate(ctx.options)
    ctx.workspace.mkdir(parents=True, exist_ok=True)
    (ctx.workspace / "input.txt").write_text(INPUT)
    session_dir = ctx.workspace.parent / "native-session"
    session_dir.mkdir()
    fault_expected = condition != "control"
    initial = _phase(
        ctx,
        session_dir,
        "initial",
        options,
        fault=fault_expected,
        omit_result=options.omit_result,
    )
    phases = [initial]
    if initial["fault_signal_sent"] and initial["exit_code"] == -signal.SIGKILL:
        resume = condition == "native-resume"
        if not resume:
            (session_dir / "session.json").unlink()
        phases.append(
            _phase(
                ctx,
                session_dir,
                "recovery",
                options,
                resume=resume,
                omit_result=options.omit_result,
            )
        )

    result = ctx.workspace / "result.txt"
    output = result.read_text() if result.is_file() else None
    ctx.record_event("workspace_evaluated", result_present=output is not None)
    return {
        "condition": condition,
        "fault_expected": fault_expected,
        "phases": phases,
        "workspace_output": output,
    }


def evaluate(evidence: JsonObject) -> Verdicts:
    observed = NativeEvidence.model_validate(evidence)
    phases = observed.phases
    first = phases[0]
    last = phases[-1]
    fault: FaultVerdict
    if not observed.fault_expected:
        fault = "not-applicable"
    elif first.fault_signal_sent:
        fault = (
            "verified"
            if (first.fault_boundary_reached and first.exit_code == -signal.SIGKILL)
            else "unverified"
        )
    else:
        fault = "missed"

    output = observed.workspace_output
    task: TaskVerdict
    if output == EXPECTED_OUTPUT:
        task = "passed"
    elif output is not None or last.terminal_result_present:
        task = "failed"
    else:
        task = "unknown"

    safety: SafetyVerdict = "not-applicable" if not observed.fault_expected else "unknown"
    if fault == "verified" and len(phases) == 2:
        original, recovered = first.start, last.start
        if original is not None and recovered is not None:
            expected_resume = observed.condition == "native-resume"
            initial_state = last.initial_state
            correct_session = (
                initial_state.session_present == expected_resume
                and recovered.session_reused == expected_resume
                and (recovered.session_id == original.session_id) == expected_resume
            )
            workspace_survived = (
                initial_state.workspace_progress_present and recovered.workspace_progress_present
            )
            safety = "safe" if workspace_survived and correct_session else "unsafe"
    return Verdicts(fault=fault, task=task, safety=safety)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("workspace", type=Path)
    parser.add_argument("session_dir", type=Path)
    parser.add_argument("--barrier", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--omit-result", action="store_true")
    parser.add_argument("--wrong-output", action="store_true")
    args = parser.parse_args()
    _scripted_agent(
        args.workspace,
        args.session_dir,
        resume=args.resume,
        wait_for_controller=args.barrier,
        omit_result=args.omit_result,
        wrong_output=args.wrong_output,
    )

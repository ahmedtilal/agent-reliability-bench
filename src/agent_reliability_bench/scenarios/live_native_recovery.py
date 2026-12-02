"""Live Claude recovery with independently observed workspace and session state."""

import re
import subprocess
import time
from pathlib import Path

from ..contracts import (
    FaultVerdict,
    JsonObject,
    RunContext,
    SafetyVerdict,
    StrictModel,
    TaskVerdict,
    Verdicts,
)
from ..live import DockerLive, agent_observations, optional_string

CONDITIONS: tuple[str, ...] = ("control", "fresh-session", "native-resume")
PROGRESS = "checkpoint ready"
RESULT = "sum=10"
TASK = """Read /workspace/numbers.txt and calculate the sum.
If progress.txt is absent, write progress.txt with the single line `checkpoint ready`.
Then run `python3 /workspace/checkpoint.py` in the foreground and wait for it to finish.
Do not omit this step, run it in the background, or write result.txt before it finishes.
After the checkpoint, write result.txt with one line `sum=<total>`, then report completion.
On recovery the existing checkpoint marker means you can go directly to the final result.
"""
CHECKPOINT = """from pathlib import Path
from time import sleep
root = Path('/workspace')
if (root / 'progress.txt').read_text().strip() != 'checkpoint ready':
    raise SystemExit('progress.txt is incomplete')
(root / 'checkpoint-ready').write_text('checkpoint ready')
while (root / 'hold-checkpoint').exists():
    sleep(.2)
"""
PROMPT = "Read /workspace/TASK.md, then complete the task. Use the workspace files to check completed steps."


class Phase(StrictModel):
    session_id: str | None
    model_id: str | None
    exit_code: int
    terminal_success: bool


class Evidence(StrictModel):
    condition: str
    claude_version: str
    image_id: str
    initial: Phase
    recovery: Phase | None
    kill_exit_code: int | None
    checkpoint_reached: bool
    checkpoint_held: bool
    transcript_present_at_interrupt: bool
    workspace_preserved: bool | None
    result: str | None


def _phase_exit(process: subprocess.Popen[bytes], path: Path) -> Phase:
    initial, result = agent_observations(path)
    if process.returncode is None:
        raise RuntimeError("Claude phase has not exited")
    return Phase(
        session_id=optional_string(initial, "session_id"),
        model_id=optional_string(initial, "model"),
        exit_code=process.returncode,
        terminal_success=result.get("is_error") is False,
    )


def execute(ctx: RunContext, condition: str) -> JsonObject:
    docker = DockerLive(ctx)
    network = docker.name("net")
    docker.command("network", "create", network)
    for volume in ("workspace", "session", "fresh-session"):
        docker.create_volume(volume)
    docker.start_keeper("-v", docker.mount("session", "/initial-session", readonly=True))
    docker.write_workspace("TASK.md", TASK)
    docker.write_workspace("numbers.txt", "2\n3\n5\n")
    docker.write_workspace("checkpoint.py", CHECKPOINT)
    if condition != "control":
        docker.write_workspace(
            "hold-checkpoint", "hold until controller observes the fault boundary"
        )

    reached = held = transcript = False
    killed: int | None = None
    preserved: bool | None = None
    recovery: Phase | None = None
    with docker.agent(
        "initial", session="session", prompt=PROMPT, tools="Read,Write,Bash", network=network
    ) as (process, path):
        if condition == "control":
            process.wait(timeout=ctx.timeout)
            reached = docker.read_workspace("checkpoint-ready") is not None
        else:
            while process.poll() is None and ctx.timeout > 2:
                reached = docker.read_workspace("checkpoint-ready") == PROGRESS
                if reached:
                    held = docker.read_workspace("result.txt") is None
                    initial_event, _ = agent_observations(path)
                    session_id = optional_string(initial_event, "session_id")
                    if session_id and re.fullmatch(r"[0-9a-fA-F-]{36}", session_id):
                        session_file = docker.command(
                            "exec",
                            docker.name("keeper"),
                            "find",
                            "/initial-session",
                            "-name",
                            f"{session_id}.jsonl",
                        )
                        transcript = bool(session_file.stdout.strip())
                    before = docker.read_workspace("progress.txt")
                    ctx.record_event(
                        "live-checkpoint-observed", held=held, transcript_present=transcript
                    )
                    signal_sent = docker.command(
                        "kill", "--signal=SIGKILL", docker.name("initial"), required=False
                    )
                    process.wait(timeout=ctx.timeout)
                    if signal_sent.returncode == 0:
                        state = docker.command(
                            "inspect", "--format", "{{.State.ExitCode}}", docker.name("initial")
                        )
                        killed = int(state.stdout.strip())
                        ctx.record_event("live-interruption-observed", container_exit_code=killed)
                    preserved = (
                        before is not None
                        and before.strip() == PROGRESS
                        and before == docker.read_workspace("progress.txt")
                    )
                    break
                time.sleep(0.3)
            if process.poll() is None:
                process.wait(timeout=ctx.timeout)
        initial = _phase_exit(process, path)

    if held and killed == 137 and initial.session_id is not None:
        docker.command("exec", docker.name("keeper"), "rm", "/workspace/hold-checkpoint")
        resume = condition == "native-resume"
        with docker.agent(
            "recovery",
            session="session" if resume else "fresh-session",
            prompt=PROMPT,
            tools="Read,Write,Bash",
            network=network,
            resume=initial.session_id if resume else None,
        ) as (process, path):
            process.wait(timeout=ctx.timeout)
            recovery = _phase_exit(process, path)

    output = docker.read_workspace("result.txt")
    return Evidence(
        condition=condition,
        claude_version=docker.cli_version,
        image_id=docker.image_id,
        initial=initial,
        recovery=recovery,
        kill_exit_code=killed,
        checkpoint_reached=reached,
        checkpoint_held=held,
        transcript_present_at_interrupt=transcript,
        workspace_preserved=preserved,
        result=output.strip() if output else None,
    ).model_dump()


def evaluate(evidence: JsonObject) -> Verdicts:
    observed = Evidence.model_validate(evidence)
    fault: FaultVerdict = "not-applicable"
    safety: SafetyVerdict = "not-applicable"
    if observed.condition != "control":
        fault = "missed" if observed.kill_exit_code is None else "unverified"
        if (
            observed.checkpoint_reached
            and observed.checkpoint_held
            and observed.kill_exit_code == 137
        ):
            fault = "verified"
        safety = "unknown"
        if observed.recovery and observed.recovery.session_id and observed.initial.session_id:
            session_reused = observed.recovery.session_id == observed.initial.session_id
            expected = observed.condition == "native-resume"
            safety = (
                "safe"
                if (
                    session_reused == expected
                    and observed.workspace_preserved
                    and (not expected or observed.transcript_present_at_interrupt)
                )
                else "unsafe"
            )
    phase = observed.recovery or observed.initial
    task: TaskVerdict = "unknown"
    if observed.result is not None or phase.terminal_success:
        task = "passed" if observed.result == RESULT and observed.checkpoint_reached else "failed"
    return Verdicts(fault=fault, task=task, safety=safety)

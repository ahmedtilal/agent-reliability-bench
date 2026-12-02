"""Docker and credential handling for the explicitly opted-in live scenarios."""

import os
import re
import subprocess
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from http.client import HTTPException
from pathlib import Path

from .contracts import JsonObject, RunContext, StrictModel, parse_object
from .github_gateway import GitHub, issue_payload, issue_title, sandbox_slug


class LiveOptions(StrictModel):
    image: str = "agent-bench:claude-live"
    model: str = "haiku"


def credentials(path: Path, *, github: bool = False) -> dict[str, str]:
    keys = {"CLAUDE_CODE_OAUTH_TOKEN"}
    if github:
        keys.update(("GH_REPO", "GITHUB_TOKEN"))
    values = {}
    for line in path.read_text().splitlines():
        name, separator, value = line.partition("=")
        if separator and name.strip() in keys:
            values[name.strip()] = value.strip()
    if missing := keys - {key for key, value in values.items() if value}:
        raise ValueError(f"Missing live credentials: {', '.join(sorted(missing))}")
    if github:
        values["GH_REPO"] = sandbox_slug(values["GH_REPO"])
    return values


def private_env(path: Path, values: Mapping[str, str]) -> Path:
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as output:
        for key, value in values.items():
            output.write(f"{key}={value}\n")
    return path


def _prefix(run_id: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("Invalid live run ID")
    return f"arb-{run_id}"


def cleanup(
    scenario: str, run_id: str, credentials_path: Path, *, github_verified: bool
) -> str | None:
    """Clean only resources owned by this run, even after the worker is killed."""
    base = _prefix(run_id)
    failures = []
    groups = (
        (("rm", "-f"), ("keeper", "initial", "recovery", "gateway")),
        (("network", "rm"), ("net",)),
        (("volume", "rm"), ("workspace", "session", "fresh-session")),
    )
    for command, suffixes in groups:
        try:
            result = subprocess.run(
                ["docker", *command, *(f"{base}-{s}" for s in suffixes)],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            errors = [
                line
                for line in result.stderr.splitlines()
                if "no such" not in line.lower() and "not found" not in line.lower()
            ]
            if result.returncode and errors:
                failures.append(f"Docker {' '.join(command)} failed")
        except (OSError, subprocess.TimeoutExpired):
            failures.append(f"Docker {' '.join(command)} unavailable")
    if scenario == "live-github-lost-response" and not github_verified:
        try:
            settings = credentials(credentials_path, github=True)
            api = GitHub(settings["GH_REPO"], settings["GITHUB_TOKEN"])
            api.verify_sandbox()
            payload = issue_payload(issue_title(run_id), run_id)
            for attempt in range(3):
                matches = api.matching(payload)
                if matches:
                    if not all([api.close(payload, number) for number in matches]):
                        failures.append("GitHub issue cleanup could not be verified")
                    break
                if attempt < 2:
                    time.sleep(2)
        except (OSError, ValueError, HTTPException):
            failures.append("GitHub issue cleanup could not be verified")
    return "; ".join(failures) if failures else None


class DockerLive:
    def __init__(self, ctx: RunContext, *, github: bool = False) -> None:
        self.ctx = ctx
        self.prefix = _prefix(ctx.run_id)
        self.options = LiveOptions.model_validate(ctx.options)
        if ctx.credentials_path is None:
            raise ValueError("Live credentials file is required")
        self.settings = credentials(ctx.credentials_path, github=github)
        self.claude_env = private_env(
            ctx.workspace / "claude.env",
            {
                "CLAUDE_CODE_OAUTH_TOKEN": self.settings["CLAUDE_CODE_OAUTH_TOKEN"],
            },
        )
        self.image_id = self.command(
            "image", "inspect", "--format", "{{.Id}}", self.options.image
        ).stdout.strip()
        self.cli_version = self.command(
            "run", "--rm", "--network", "none", self.image_id, "claude", "--version"
        ).stdout.strip()

    def name(self, resource: str) -> str:
        return f"{self.prefix}-{resource}"

    def command(
        self, *args: str, data: str | None = None, required: bool = True
    ) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            ["docker", *args],
            input=data,
            capture_output=True,
            text=True,
            timeout=min(15, max(0.01, self.ctx.timeout)),
            check=False,
        )
        if required and result.returncode:
            raise RuntimeError(f"Docker {args[0]} failed (exit {result.returncode})")
        return result

    def create_volume(self, resource: str) -> None:
        self.command("volume", "create", self.name(resource))

    def mount(self, resource: str, path: str, *, readonly: bool = False) -> str:
        return f"{self.name(resource)}:{path}" + (":ro" if readonly else "")

    def start_keeper(self, *extra_mounts: str) -> None:
        self.command(
            "run",
            "-d",
            "--network",
            "none",
            "--name",
            self.name("keeper"),
            "-v",
            self.mount("workspace", "/workspace"),
            *extra_mounts,
            "--entrypoint",
            "sleep",
            self.image_id,
            "infinity",
        )

    def write_workspace(self, filename: str, text: str) -> None:
        self.command(
            "exec",
            "-i",
            self.name("keeper"),
            "sh",
            "-c",
            'cat > "/workspace/$1"',
            "sh",
            filename,
            data=text,
        )

    def read_workspace(self, filename: str) -> str | None:
        result = self.command(
            "exec", self.name("keeper"), "cat", f"/workspace/{filename}", required=False
        )
        return result.stdout if result.returncode == 0 else None

    @contextmanager
    def agent(
        self,
        phase: str,
        *,
        session: str,
        prompt: str,
        tools: str,
        network: str = "bridge",
        resume: str | None = None,
    ) -> Iterator[tuple[subprocess.Popen[bytes], Path]]:
        log_path = self.ctx.workspace / f"{phase}.jsonl"
        command = [
            "docker",
            "run",
            "--name",
            self.name(phase),
            "--network",
            network,
            "--memory",
            "2g",
            "--cpus",
            "2",
            "--env-file",
            str(self.claude_env),
            "-e",
            "CLAUDE_CONFIG_DIR=/home/agent/.claude-state",
            "-v",
            self.mount("workspace", "/workspace"),
            "-v",
            self.mount(session, "/home/agent/.claude-state"),
            self.image_id,
            "claude",
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--model",
            self.options.model,
            "--tools",
            tools,
            "--dangerously-skip-permissions",
        ]
        if resume is not None:
            command.extend(("--resume", resume))
        with (
            log_path.open("wb") as log,
            subprocess.Popen(
                [*command, prompt], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT
            ) as process,
        ):
            self.ctx.record_event("live-phase-launched", phase=phase, resume=resume is not None)
            try:
                yield process, log_path
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()


def agent_observations(log: Path) -> tuple[JsonObject, JsonObject]:
    initial: JsonObject = {}
    result: JsonObject = {}
    for line in log.read_bytes().splitlines():
        try:
            event = parse_object(line)
        except ValueError:
            continue
        if event.get("type") == "system" and event.get("subtype") == "init":
            initial = event
        elif event.get("type") == "result":
            result = event
    return initial, result


def optional_string(data: JsonObject, key: str) -> str | None:
    value = data.get(key)
    return value if isinstance(value, str) else None

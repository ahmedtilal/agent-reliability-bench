"""Contracts for scenarios and validation at JSON boundaries."""

from pathlib import Path
from typing import Annotated, Literal, Protocol, TypeVar

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

JsonObject = dict[str, object]
T = TypeVar("T")
PositiveSeconds = Annotated[float, Field(gt=0, allow_inf_nan=False)]
FaultVerdict = Literal["not-applicable", "verified", "missed", "unverified"]
TaskVerdict = Literal["passed", "failed", "unknown"]
SafetyVerdict = Literal["not-applicable", "safe", "unsafe", "unknown"]
OBJECT: TypeAdapter[JsonObject] = TypeAdapter(JsonObject, config=ConfigDict(strict=True))
OBJECTS: TypeAdapter[list[JsonObject]] = TypeAdapter(
    list[JsonObject], config=ConfigDict(strict=True)
)


class StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Verdicts(StrictModel):
    fault: FaultVerdict
    task: TaskVerdict
    safety: SafetyVerdict


class RunConfiguration(StrictModel):
    scenario: str
    condition: str
    timeout: PositiveSeconds
    options: JsonObject = Field(default_factory=dict)


class WorkerConfiguration(RunConfiguration):
    run_id: str
    credentials_path: str | None
    workspace: str
    deadline: float
    events_path: str
    worker_result: str


class WorkerResult(StrictModel):
    evidence: JsonObject
    verdicts: Verdicts


class SavedRun(BaseModel):
    """Record fields required for rescoring, independent of runner metadata."""

    model_config = ConfigDict(strict=True, extra="ignore")

    schema_version: Annotated[int, Field(strict=True, ge=1, le=1)]
    run_id: str
    scenario: str
    condition: str
    evidence: object = None
    infrastructure_error: object = None


class RunContext(Protocol):
    @property
    def run_id(self) -> str: ...

    @property
    def credentials_path(self) -> Path | None: ...

    @property
    def workspace(self) -> Path: ...

    @property
    def options(self) -> JsonObject: ...

    @property
    def timeout(self) -> float: ...

    def record_event(self, kind: str, **fields: object) -> None: ...


class Scenario(Protocol):
    __file__: str | None
    CONDITIONS: tuple[str, ...]

    def execute(self, ctx: RunContext, condition: str) -> JsonObject: ...

    def evaluate(self, evidence: JsonObject) -> Verdicts: ...


def as_object(value: object) -> JsonObject:
    return OBJECT.validate_python(value)


def objects(value: object) -> list[JsonObject]:
    return OBJECTS.validate_python(value)


def required(data: JsonObject, key: str, expected: type[T]) -> T:
    return TypeAdapter(expected).validate_python(data[key], strict=True)


def parse_object(data: str | bytes) -> JsonObject:
    return OBJECT.validate_json(data)


def read_object(path: Path) -> JsonObject:
    return parse_object(path.read_bytes())

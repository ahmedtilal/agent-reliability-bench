"""Contracts for scenarios and validation at JSON boundaries."""

import json
from pathlib import Path
from typing import Protocol, TypedDict, TypeVar, cast

JsonObject = dict[str, object]
T = TypeVar("T")


class Verdicts(TypedDict):
    fault: str
    task: str
    safety: str


class RunContext(Protocol):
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
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ValueError("Expected an object with string keys")
    return cast(JsonObject, value)


def objects(value: object) -> list[JsonObject]:
    if not isinstance(value, list):
        raise ValueError("Expected a list of objects")
    return [as_object(item) for item in value]


def required(data: JsonObject, key: str, expected: type[T]) -> T:
    value = data[key]
    if not isinstance(value, expected):
        raise ValueError(f"Expected {key!r} to be {expected.__name__}")
    return value


def parse_object(data: str | bytes) -> JsonObject:
    return as_object(json.loads(data))


def read_object(path: Path) -> JsonObject:
    return parse_object(path.read_bytes())

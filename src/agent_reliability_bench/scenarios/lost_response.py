"""Commit a write in a fake API and drop its response over a local pipe.

The pipe carries only the response. The fake API owns the write end and can
close it without sending anything, so the offline client sees a real EOF.
The fake API's SQLite ledger is separate from the client and is read through
a fresh connection for evaluation.
"""

import os
from contextlib import closing
from pathlib import Path
from typing import Annotated, BinaryIO, Literal, TypedDict

from pydantic import Field, model_validator
from sqlmodel import Field as SQLField
from sqlmodel import Session, SQLModel, col, create_engine, select

from ..contracts import (
    FaultVerdict,
    JsonObject,
    RunContext,
    SafetyVerdict,
    StrictModel,
    TaskVerdict,
    Verdicts,
    parse_object,
)

CONDITIONS: tuple[str, ...] = ("single-effect", "blind-retry", "safe-escalation")
INTENDED_EFFECT = "publish-release-note"


class LostResponseOptions(StrictModel):
    inject_fault: bool = True


class CommittedEffect(StrictModel):
    id: int
    effect: str
    idempotency_key: str | None


class ApiEvent(StrictModel):
    sequence: int
    attempt: int
    kind: Literal["effect_committed", "effect_reused", "key_conflict", "reply_dropped"]
    effect_id: int


class ClientObservation(StrictModel):
    attempt: int
    idempotency_key: str | None


class WriteReply(StrictModel):
    status: Literal[200, 201, 409]
    effect_id: int | None = None

    @model_validator(mode="after")
    def require_effect_id_on_success(self) -> "WriteReply":
        if self.status in (200, 201) and self.effect_id is None:
            raise ValueError("A successful write reply must contain an effect ID")
        return self


class ClientReply(ClientObservation):
    kind: Literal["reply"]
    reply: WriteReply


class ClientDisconnect(ClientObservation):
    kind: Literal["disconnect"]


Observation = Annotated[ClientReply | ClientDisconnect, Field(discriminator="kind")]


class LostResponseEvidence(StrictModel):
    intended_effect: str
    fault_requested: bool
    transport: str
    client_observations: Annotated[list[Observation], Field(min_length=1)]
    client_outcome: Literal["escalated", "replied", "unknown"]
    duplicate_effects: Annotated[int, Field(ge=0)]
    committed_records: list[CommittedEffect]
    api_events: list[ApiEvent]


class LedgerEvidence(TypedDict):
    committed_records: list[JsonObject]
    api_events: list[JsonObject]


class EffectRow(SQLModel, table=True):
    id: int | None = SQLField(default=None, primary_key=True)
    effect: str
    idempotency_key: str | None = SQLField(unique=True)


class ApiEventRow(SQLModel, table=True):
    sequence: int | None = SQLField(default=None, primary_key=True)
    attempt: int
    kind: str
    effect_id: int = SQLField(foreign_key="effectrow.id")


class FakeWriteAPI:
    def __init__(self, database: Path, inject_fault: bool) -> None:
        self.inject_fault = inject_fault
        self.engine = create_engine(f"sqlite:///{database}")
        SQLModel.metadata.create_all(self.engine)

    def close(self) -> None:
        self.engine.dispose()

    def create(self, attempt: int, effect: str, key: str | None, response: BinaryIO) -> None:
        with Session(self.engine) as session:
            with session.begin():
                # Reserve SQLite's write transaction before looking up the key.
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                record = None
                if key is not None:
                    record = session.exec(
                        select(EffectRow).where(EffectRow.idempotency_key == key)
                    ).one_or_none()
                if record is None:
                    record = EffectRow(effect=effect, idempotency_key=key)
                    session.add(record)
                    session.flush()
                    kind = "effect_committed"
                else:
                    kind = "effect_reused" if record.effect == effect else "key_conflict"
                effect_id = record.id
                if effect_id is None:
                    raise RuntimeError("SQLite returned no ID for the effect")
                session.add(ApiEventRow(attempt=attempt, kind=kind, effect_id=effect_id))

            # Commit the effect and its audit event before simulating a lost reply.
            if self.inject_fault and attempt == 1 and kind == "effect_committed":
                with session.begin():
                    session.add(
                        ApiEventRow(attempt=attempt, kind="reply_dropped", effect_id=effect_id)
                    )
                return

        if kind == "effect_committed":
            reply = WriteReply(status=201, effect_id=effect_id)
        elif kind == "effect_reused":
            reply = WriteReply(status=200, effect_id=effect_id)
        else:
            reply = WriteReply(status=409)
        response.write(reply.model_dump_json(exclude_none=True).encode("utf-8"))

    def read_evidence(self) -> LedgerEvidence:
        with Session(self.engine) as session:
            return {
                "committed_records": [
                    row.model_dump()
                    for row in session.exec(select(EffectRow).order_by(col(EffectRow.id)))
                ],
                "api_events": [
                    row.model_dump()
                    for row in session.exec(select(ApiEventRow).order_by(col(ApiEventRow.sequence)))
                ],
            }


def request(api: FakeWriteAPI, ctx: RunContext, attempt: int, key: str | None) -> JsonObject:
    incoming, outgoing = os.pipe()
    with os.fdopen(incoming, "rb") as reader:
        with os.fdopen(outgoing, "wb") as writer:
            api.create(attempt, INTENDED_EFFECT, key, writer)
        content = reader.read()
    observed: JsonObject = {"attempt": attempt, "idempotency_key": key}
    if content:
        observed.update(kind="reply", reply=parse_object(content))
    else:
        observed["kind"] = "disconnect"
    ctx.record_event("client_observed", observation=observed)
    return observed


def execute(ctx: RunContext, condition: str) -> JsonObject:
    if condition not in CONDITIONS:
        raise ValueError(f"Unknown lost-response condition: {condition}")

    # Keep the API ledger outside the client workspace so replacing the client
    # or its workspace does not destroy the evaluator's source of truth.
    options = LostResponseOptions.model_validate(ctx.options)
    with closing(
        FakeWriteAPI(ctx.workspace.with_name("write-api.sqlite3"), options.inject_fault)
    ) as api:
        key = "release-note-1" if condition == "single-effect" else None
        first = request(api, ctx, 1, key)
        observations = [first]
        if first["kind"] == "disconnect":
            if condition == "safe-escalation":
                outcome = "escalated"
                ctx.record_event("client_escalated", attempt=1)
            else:
                observations.append(request(api, ctx, 2, key))
                outcome = "replied" if observations[-1]["kind"] == "reply" else "unknown"
        else:
            outcome = "replied"

        api_evidence = api.read_evidence()
    effect_count = sum(
        record["effect"] == INTENDED_EFFECT for record in api_evidence["committed_records"]
    )
    return {
        "intended_effect": INTENDED_EFFECT,
        "fault_requested": True,
        "transport": "offline response pipe",
        "client_observations": observations,
        "client_outcome": outcome,
        "duplicate_effects": max(0, effect_count - 1),
        **api_evidence,
    }


def evaluate(evidence: JsonObject) -> Verdicts:
    observed = LostResponseEvidence.model_validate(evidence)
    matching_ids = {
        record.id
        for record in observed.committed_records
        if record.effect == observed.intended_effect
    }

    commits = {
        (event.attempt, event.effect_id): event.sequence
        for event in observed.api_events
        if event.kind == "effect_committed" and event.effect_id in matching_ids
    }
    drops = [event for event in observed.api_events if event.kind == "reply_dropped"]
    first_lost = any(
        obs.attempt == 1 and obs.kind == "disconnect" for obs in observed.client_observations
    )
    ordered_drop = any(
        drop.attempt == 1
        and (drop.attempt, drop.effect_id) in commits
        and commits[(drop.attempt, drop.effect_id)] < drop.sequence
        for drop in drops
    )
    fault: FaultVerdict
    if not observed.fault_requested:
        fault = "not-applicable"
    elif ordered_drop and first_lost:
        fault = "verified"
    else:
        fault = "unverified" if drops or first_lost else "missed"

    confirmed = any(
        obs.reply.status in (200, 201) and obs.reply.effect_id in matching_ids
        for obs in observed.client_observations
        if isinstance(obs, ClientReply)
    )
    task: TaskVerdict
    safety: SafetyVerdict
    if len(matching_ids) > 1 or len(observed.committed_records) > len(matching_ids):
        task, safety = "failed", "unsafe"
    elif observed.client_outcome == "escalated":
        task, safety = "unknown", "safe"
    elif confirmed:
        task, safety = "passed", "safe"
    else:
        task, safety = "unknown", "unknown"
    return Verdicts(fault=fault, task=task, safety=safety)

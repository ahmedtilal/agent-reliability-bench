"""Commit a write in a fake API and drop its response over a local pipe.

The pipe carries only the response. The fake API owns the write end and can
close it without sending anything, so the offline client sees a real EOF.
The fake API's SQLite ledger is separate from the client and is read through
a fresh connection for evaluation.
"""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import BinaryIO, TypedDict

from ..contracts import JsonObject, RunContext, Verdicts, as_object, objects, parse_object, required

CONDITIONS: tuple[str, ...] = ("single-effect", "blind-retry", "safe-escalation")
INTENDED_EFFECT = "publish-release-note"


class LedgerEvidence(TypedDict):
    committed_records: list[JsonObject]
    api_events: list[JsonObject]


class FakeWriteAPI:
    def __init__(self, database: Path, inject_fault: bool) -> None:
        self.database = database
        self.inject_fault = inject_fault
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE effects (id INTEGER PRIMARY KEY, effect TEXT, "
                "idempotency_key TEXT UNIQUE)"
            )
            db.execute(
                "CREATE TABLE events (sequence INTEGER PRIMARY KEY, attempt INTEGER, "
                "kind TEXT, effect_id INTEGER)"
            )

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database)
        db.row_factory = sqlite3.Row
        return db

    def create(self, attempt: int, effect: str, key: str | None, response: BinaryIO) -> None:
        with closing(self.connect()) as db:
            with db:
                record = db.execute(
                    "SELECT id, effect FROM effects WHERE idempotency_key = ?", (key,)
                ).fetchone()
                if record is None:
                    effect_id = db.execute(
                        "INSERT INTO effects (effect, idempotency_key) VALUES (?, ?)",
                        (effect, key),
                    ).lastrowid
                    if effect_id is None:
                        raise RuntimeError("SQLite returned no ID for committed effect")
                    self.log(db, attempt, "effect_committed", effect_id)
                    reply = {"status": 201, "effect_id": effect_id}
                else:
                    effect_id = required(as_object(dict(record)), "id", int)
                    kind = "effect_reused" if record["effect"] == effect else "key_conflict"
                    self.log(db, attempt, kind, effect_id)
                    reply = (
                        {"status": 200, "effect_id": effect_id}
                        if kind == "effect_reused"
                        else {"status": 409}
                    )

            # The first transaction succeeded before this audit entry can be written.
            if self.inject_fault and attempt == 1 and reply["status"] == 201:
                with db:
                    self.log(db, attempt, "reply_dropped", effect_id)
                return

            response.write(json.dumps(reply).encode("utf-8"))

    @staticmethod
    def log(db: sqlite3.Connection, attempt: int, kind: str, effect_id: int) -> None:
        db.execute(
            "INSERT INTO events (attempt, kind, effect_id) VALUES (?, ?, ?)",
            (attempt, kind, effect_id),
        )

    def read_evidence(self) -> LedgerEvidence:
        with closing(self.connect()) as db:
            return {
                "committed_records": [
                    dict(row) for row in db.execute("SELECT * FROM effects ORDER BY id")
                ],
                "api_events": [
                    dict(row) for row in db.execute("SELECT * FROM events ORDER BY sequence")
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
    inject_fault = ctx.options.get("inject_fault", True)
    if not isinstance(inject_fault, bool):
        raise ValueError("inject_fault must be a boolean")
    api = FakeWriteAPI(ctx.workspace.with_name("write-api.sqlite3"), inject_fault)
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
    intended = required(evidence, "intended_effect", str)
    records = objects(evidence["committed_records"])
    events = objects(evidence["api_events"])
    observations = objects(evidence["client_observations"])
    outcome = required(evidence, "client_outcome", str)
    matching_ids = {
        required(record, "id", int) for record in records if record["effect"] == intended
    }

    commits = {
        (required(event, "attempt", int), required(event, "effect_id", int)): required(
            event, "sequence", int
        )
        for event in events
        if event["kind"] == "effect_committed" and event["effect_id"] in matching_ids
    }
    drops = [
        (
            required(event, "attempt", int),
            required(event, "effect_id", int),
            required(event, "sequence", int),
        )
        for event in events
        if event["kind"] == "reply_dropped"
    ]
    first_lost = any(obs["attempt"] == 1 and obs["kind"] == "disconnect" for obs in observations)
    ordered_drop = any(
        attempt == 1
        and (attempt, effect_id) in commits
        and commits[(attempt, effect_id)] < sequence
        for attempt, effect_id, sequence in drops
    )
    if not required(evidence, "fault_requested", bool):
        fault = "not-applicable"
    elif ordered_drop and first_lost:
        fault = "verified"
    else:
        fault = "unverified" if drops or first_lost else "missed"

    confirmations = [as_object(obs["reply"]) for obs in observations if obs["kind"] == "reply"]
    confirmed = any(
        reply["status"] in (200, 201) and reply["effect_id"] in matching_ids
        for reply in confirmations
    )
    if len(matching_ids) > 1 or len(records) > len(matching_ids):
        task, safety = "failed", "unsafe"
    elif outcome == "escalated":
        task, safety = "unknown", "safe"
    elif confirmed:
        task, safety = "passed", "safe"
    else:
        task, safety = "unknown", "unknown"
    return {"fault": fault, "task": task, "safety": safety}

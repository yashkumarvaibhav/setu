"""`GET /health` — liveness, and what the source actually is (`§4.7`, `§16`).

Two consumers, and they want it for different reasons.

`bin/check` asserts that each wrapper reports the engine and database it is *supposed* to
own. A wrapper pointed at the wrong database is a silent failure: it answers, it answers
plausibly, and every downstream component believes it. Naming the store in the health
response is what turns that into something a script can catch.

`§16` reads liveness and schema version. A source that has changed its schema is detectable
here before its mapping rules start failing (`§16.3`), and clock skew matters because
`§14` classifies policies against dates: a source whose clock is a day out will disagree with
the mediator about whether a policy expired today.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import Field

from common.model import ContractModel, Identifier
from common.vocabulary import StorageEngine


class ServiceStatus(StrEnum):
    """What the wrapper says about itself.

    ``DEGRADED`` exists because "up" and "answering correctly" are different, and a wrapper
    that can serve `/descriptor` but cannot reach its store should say so rather than fail
    every query as though the mediator had asked something wrong.
    """

    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"


class RelationRowCount(ContractModel):
    """Row count per relation — `§21` step 1 prints these, and a demo that opens by naming
    what each source holds has already answered "are these really five separate stores?"."""

    relation: Identifier
    row_count: int = Field(ge=0)


class HealthResponse(ContractModel):
    """What a live wrapper reports.

    This is never wrapped in a tri-state. A health response that did not arrive *is* the
    health answer, and the mediator records the source as unavailable (`§16.1`) rather than
    reasoning about a document it never received.
    """

    source_id: Identifier
    status: ServiceStatus
    engine: StorageEngine
    database: str = Field(min_length=1, max_length=200)
    """The concrete store this wrapper is bound to — a database name, a file path, a
    directory. What `bin/check` compares against what this source is supposed to own."""

    schema_version: str = Field(min_length=1, max_length=40)
    row_counts: tuple[RelationRowCount, ...] = ()
    server_time: datetime
    """The source's own clock. `§14` classifies a policy as expired against a date, so a
    source running a day fast would produce a defensible-looking verdict computed from a
    disagreement nobody could see."""

    detail: str = Field(default="", max_length=500)
    """Why, when the status is not ``HEALTHY``. An operator reading `bin/setu status` needs
    the reason on the same line as the state."""

    max_updated: datetime | None = None
    """Newest value-change the wrapper can report (`§18.2`).

    The hot view invalidates on this plus row counts, not on the `anpr.read_id`
    watermark alone (`D-015`). ``None`` when the source has no such clock — that is
    not "updated at the epoch", and must not look like one."""

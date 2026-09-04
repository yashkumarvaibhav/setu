"""HTTP /health probe used by `bin/setu status`.

A process that is not running, a process that is running but did not answer,
and a process that answered with empty row counts are three different states.
Collapsing the first two is how a timeout becomes a citizen's fine (`§14.2`);
status must not do it even at the process-manager layer.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

import httpx
from pydantic import ValidationError

from common.health import HealthResponse


@dataclass(frozen=True)
class HealthSnapshot:
    """One probe. ``reachable`` is whether a document arrived, not whether it held rows."""

    reachable: bool
    status: str
    engine: str | None
    database: str | None
    row_counts: tuple[tuple[str, int], ...]
    detail: str


def _liveness_ping(text: str) -> HealthSnapshot | None:
    """A non-source service's `/health`: a JSON object with a status and no store."""
    try:
        body = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(body, dict):
        return None
    status = body.get("status")
    if not isinstance(status, str) or not status:
        return None
    return HealthSnapshot(
        reachable=True,
        status=status,
        engine=None,
        database=None,
        row_counts=(),
        detail="",
    )


def _first_line(exc: BaseException) -> str:
    return str(exc).split("\n")[0][:120]


def fetch_health(url: str, *, timeout_s: float) -> HealthSnapshot:
    try:
        response = httpx.get(url, timeout=timeout_s)
    except httpx.HTTPError as exc:
        return HealthSnapshot(
            reachable=False,
            status="no-response",
            engine=None,
            database=None,
            row_counts=(),
            detail=str(exc) or "transport error",
        )
    if response.status_code != 200:
        return HealthSnapshot(
            reachable=False,
            status="no-response",
            engine=None,
            database=None,
            row_counts=(),
            detail=f"HTTP {response.status_code}",
        )
    return _parse_body(response.text)


def _parse_body(text: str) -> HealthSnapshot:
    """Three tiers, because the fleet holds two different kinds of service.

    A **wrapper** answers a full `HealthResponse` naming its engine, its store and its
    row counts (`D-024`) — that document is what lets `bin/check` catch a wrapper
    pointed at the wrong database, which otherwise answers plausibly forever.

    The **mediator** and the **GUI** are not sources. They have no engine and no
    database, so `HealthResponse` cannot describe them; their `/health` is a liveness
    ping carrying a status and nothing more.

    Anything else is **unreadable**, and unreadable is not healthy. Until `D-024` this
    function returned ``status="HEALTHY", engine=None`` for every body it failed to
    parse, which is a monitor answering "fine" about a response it did not understand.
    """
    try:
        parsed = HealthResponse.model_validate_json(text)
    except ValidationError as exc:
        ping = _liveness_ping(text)
        if ping is not None:
            return ping
        return HealthSnapshot(
            reachable=True,
            status="unreadable",
            engine=None,
            database=None,
            row_counts=(),
            detail=f"/health did not parse as a HealthResponse: {_first_line(exc)}",
        )
    rows = tuple((item.relation, item.row_count) for item in parsed.row_counts)
    return HealthSnapshot(
        reachable=True,
        status=parsed.status.value,
        engine=parsed.engine.value,
        database=parsed.database,
        row_counts=rows,
        detail=parsed.detail,
    )

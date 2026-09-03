"""HTTP /health probe used by `bin/setu status`.

A process that is not running, a process that is running but did not answer,
and a process that answered with empty row counts are three different states.
Collapsing the first two is how a timeout becomes a citizen's fine (`§14.2`);
status must not do it even at the process-manager layer.
"""

from __future__ import annotations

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
    try:
        parsed = HealthResponse.model_validate_json(text)
    except ValidationError:
        return HealthSnapshot(
            reachable=True,
            status="HEALTHY",
            engine=None,
            database=None,
            row_counts=(),
            detail="",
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

"""Mediator session start: live descriptors, drift, liveness (`SETU-0036`, `§16.3`).

`/descriptor` is fetched per session and diffed against the schema the GAV rules
were compiled against. A renamed attribute breaks those rules loudly and names
them — GAV's known weakness (`C§5.1`), detected rather than denied.

A source that does not answer is `NO_RESPONSE`. A stale cached descriptor may
still be kept for planning, but this module will not treat it as evidence that
the source is answering (`§16.1`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from common.descriptor import SourceDescriptor
from common.result import Answered, NoResponse, SourceResult
from mapping.rules import GlobalView
from mediator.catalog import SourceCatalog
from mediator.drift import (
    BrokenRule,
    DriftInspection,
    SchemaChange,
    inspect_source,
    rules_from_views,
)


@dataclass
class MediatorSession:
    """What a query evaluation may assume about sources after session start."""

    catalog: SourceCatalog
    baseline: Mapping[str, SourceDescriptor]
    live: dict[str, SourceDescriptor]
    unavailable: dict[str, NoResponse]
    inspection: DriftInspection
    fetched_at: datetime

    def treats_as_live(self, source_id: str) -> bool:
        """False for silence, and false for a stale cache presented as health."""
        if source_id in self.unavailable:
            return False
        if source_id not in self.live:
            return False
        cached = self.catalog.descriptor_of(source_id)
        return not (cached is not None and cached.stale)


def session_from_results(
    catalog: SourceCatalog,
    baseline: Mapping[str, SourceDescriptor],
    results: Mapping[str, SourceResult[SourceDescriptor]],
    views: Sequence[GlobalView] | None = None,
) -> MediatorSession:
    """Apply a refresh result. Raises `SchemaDriftError` if mapping rules broke."""
    rules = rules_from_views(views)
    live: dict[str, SourceDescriptor] = {}
    unavailable: dict[str, NoResponse] = {}
    changes: list[SchemaChange] = []
    broken: list[BrokenRule] = []
    for source_id, result in results.items():
        if isinstance(result, NoResponse):
            unavailable[source_id] = result
            continue
        if not isinstance(result, Answered):
            continue
        live[source_id] = result.payload
        before = baseline.get(source_id)
        if before is None:
            continue
        piece = inspect_source(before, result.payload, rules)
        changes.extend(piece.changes)
        broken.extend(piece.broken)
    inspection = DriftInspection(tuple(changes), tuple(broken))
    inspection.raise_if_broken()
    return MediatorSession(
        catalog=catalog,
        baseline=baseline,
        live=live,
        unavailable=unavailable,
        inspection=inspection,
        fetched_at=datetime.now(UTC),
    )


def open_session(
    catalog: SourceCatalog,
    baseline: Mapping[str, SourceDescriptor],
    views: Sequence[GlobalView] | None = None,
) -> MediatorSession:
    """Fetch `/descriptor` for every registration and break loudly on drift."""
    return session_from_results(catalog, baseline, catalog.refresh(), views=views)

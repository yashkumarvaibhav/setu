"""Part B source snapshots over HTTP only; no five-source profile/mapping dependency."""

from __future__ import annotations

import time
from pathlib import Path

import httpx

from common.records import (
    ProjectionSnapshot,
    QueryInput,
    SnapshotReport,
    SourceRetrievalTrace,
    VehicleMatches,
)
from mediator.catalog import SourceCatalog
from record_match.rank import comparison, load_config, rank_vehicles


def fetch_snapshot(catalog: SourceCatalog, source: str) -> SnapshotReport:
    started = time.monotonic()
    try:
        registration = catalog.registration(source)
        client = catalog.client
        response = (
            client.get(registration.url("/records"), timeout=registration.budget_s)
            if client
            else httpx.get(registration.url("/records"), timeout=registration.budget_s)
        )
        response.raise_for_status()
        snapshot = ProjectionSnapshot.model_validate_json(response.content)
        if snapshot.source_id != source:
            raise ValueError("wrong source")
        return SnapshotReport(
            source_id=source,
            state=(
                "incomplete"
                if not snapshot.complete
                else "answered"
                if snapshot.records
                else "empty"
            ),
            reason=snapshot.reason,
            snapshot=snapshot,
            latency_ms=(time.monotonic() - started) * 1000,
        )
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        return SnapshotReport(
            source_id=source,
            state="no-response",
            reason=type(exc).__name__,
            latency_ms=(time.monotonic() - started) * 1000,
        )


def match_vehicles(
    root: Path,
    query: str,
    *,
    inputs: tuple[QueryInput, ...] = (),
    catalog: SourceCatalog | None = None,
    config: dict[str, str | int | float] | None = None,
) -> VehicleMatches:
    started = time.monotonic()
    queries = inputs or (QueryInput(text=query),)
    if len(queries) > 32 or any(not comparison(q.text) or len(q.text) > 128 for q in queries):
        raise ValueError("Type a plate containing letters or digits (up to 128 characters)")
    held = catalog if catalog is not None else SourceCatalog.from_app(root)
    cfg = config if config is not None else load_config(root)
    reports = tuple(fetch_snapshot(held, source) for source in ("rto", "anpr"))
    rto, anpr = (report.snapshot for report in reports)
    # A failed evidence source leaves RTO ranking usable, but explicitly incomplete.
    from common.records import make_snapshot

    retrieval: list[SourceRetrievalTrace] = []
    candidates = (
        ()
        if rto is None
        else rank_vehicles(
            query,
            rto,
            anpr if anpr is not None else make_snapshot("anpr", []),
            cfg,
            trace=retrieval,
            inputs=queries,
        )
    )
    complete = all(r.snapshot is not None and r.snapshot.complete for r in reports)
    capped = any(r.reason == "row_cap" for r in reports)
    message = (
        "Results incomplete: source row cap exceeded"
        if capped
        else "Results incomplete"
        if not complete
        else "Matching vehicles"
        if candidates
        else "No matching vehicles"
    )
    return VehicleMatches(
        inputs=queries,
        input_origin=queries[0].origin,
        query_raw=query or " | ".join(q.text for q in queries),
        query_comparison=" | ".join(comparison(q.text) for q in queries),
        complete=complete,
        kind="incomplete" if not complete else "matches" if candidates else "no_match",
        message=message,
        config=cfg,
        candidates=candidates,
        sources=reports,
        elapsed_ms=(time.monotonic() - started) * 1000,
        retrieval=tuple(retrieval),
    )

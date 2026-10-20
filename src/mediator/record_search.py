"""Part B source snapshots over HTTP only; no five-source profile/mapping dependency."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

import httpx

from common.records import (
    ProjectionSnapshot,
    QueryContext,
    QueryInput,
    SnapshotReport,
    VehicleMatches,
)
from mediator.catalog import SourceCatalog
from record_match.five import rank_all
from record_match.rank import comparison, load_config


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
    context: QueryContext | None = None,
    reverse: bool = False,
) -> VehicleMatches:
    context = context or QueryContext()
    started = time.monotonic()
    queries = inputs or (QueryInput(text=query),)
    if len(queries) > 32 or any(not comparison(q.text) or len(q.text) > 128 for q in queries):
        raise ValueError("Type a plate containing letters or digits (up to 128 characters)")
    held = catalog if catalog is not None else SourceCatalog.from_app(root)
    cfg = config if config is not None else load_config(root)
    with ExitStack() as stack:
        if held.client is None:
            # One disposable pool per search avoids five independent trust-store loads.
            # Every source still receives one fresh GET; no client/cache survives this call.
            held = SourceCatalog(
                held.registrations, client=stack.enter_context(httpx.Client()), app_root=root
            )
        with ThreadPoolExecutor(max_workers=5) as executor:
            reports = tuple(
                executor.map(
                    lambda source: fetch_snapshot(held, source),
                    ("rto", "anpr", "insurance", "theft", "morth"),
                )
            )
    ranked = rank_all(
        queries,
        tuple(r.snapshot for r in reports if r.snapshot is not None),
        cfg,
        context=context,
        reverse=reverse,
    )
    candidates = ranked.candidates
    complete = all(r.snapshot is not None and r.snapshot.complete for r in reports)
    capped = any(r.reason == "row_cap" for r in reports)
    message = (
        "Results incomplete: source row cap exceeded"
        if capped
        else "Results incomplete"
        if not complete
        else ("Matching noisy records" if reverse else "Matching vehicles")
        if candidates
        else ("No matching records" if reverse else "No matching vehicles")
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
        sources=tuple(
            r.model_copy(
                update={
                    "snapshot": r.snapshot.model_copy(update={"records": ()})
                    if r.snapshot
                    else None
                }
            )
            for r in reports
        ),
        direction="reverse" if reverse else "forward",
        scoring=ranked.scoring,
        input_groups=ranked.input_groups,
        query_context=context,
        record_pool=ranked.records,
        record_sets=ranked.record_sets,
        elapsed_ms=(time.monotonic() - started) * 1000,
        retrieval=ranked.retrieval,
    )

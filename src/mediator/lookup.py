"""Compact search payload from a Q1 evaluation (`SETU-0039`, `§19.1`, `§14.2`).

The GUI calls this over HTTP. It must not collapse a silent source into an
empty answer: `UNRESOLVED` plus `no-response` is `unavailable`, not `not_found`.
When a vehicle is found, the same document carries the `§14` banner and the
`§15` Q1 envelope so the 360 view never has to invent provenance.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from common.descriptor import SourceDescriptor
from common.result import Outcome
from common.verdict import VERDICT_CRITICAL_SOURCES, VerdictDocument
from match.store import CorrespondenceStore, load_store
from mediator.catalog import SourceCatalog
from mediator.evaluate import Evaluation, evaluate_query
from mediator.execute import SourceReport, SourceState
from mediator.normalize import canon_vrn
from mediator.plan import identity_source_id
from mediator.reformulate import q1_for_vrn
from mediator.resolve import (
    SightingEvidence,
    VehicleResolution,
    is_exact_identity,
    resolve_against_rto,
)
from mediator.stp import apply_stp

SOURCE_ORDER: tuple[str, ...] = ("anpr", "insurance", "rto", "theft", "morth")


def chip_state(report: SourceReport) -> str:
    """Map an executed-plan report onto the four GUI source-chip states."""
    if report.state is SourceState.PRUNED or report.state is SourceState.BLOCKED:
        return "pruned"
    if report.outcome is Outcome.NO_RESPONSE:
        return "no-response"
    if report.outcome is Outcome.ANSWERED_EMPTY:
        return "empty"
    if report.outcome is Outcome.ANSWERED:
        return "answered"
    return "no-response"


def search_kind(sources: Sequence[Mapping[str, Any]]) -> str:
    """Page-level result from what the sources *did*, not from a typed plate.

    Exact-path identity will happily 'resolve' an observed spelling that no
    registry holds. Search must not turn that into a loaded vehicle: if nobody
    answered with rows, the plate is H10 (`not_found`). A silent *verdict-
    critical* source (`§14.4`) blocks that conclusion (`§14.2`). MoRTH and
    ANPR silence do not — they cannot invent a vehicle the others denied.
    """
    if any(item.get("state") == "answered" for item in sources):
        return "found"
    if any(
        item.get("state") == "no-response"
        and str(item.get("source_id")) in VERDICT_CRITICAL_SOURCES
        for item in sources
    ):
        return "unavailable"
    return "not_found"


def banner_payload(verdict: VerdictDocument | None) -> dict[str, Any] | None:
    """The 360 banner. Confidence and completeness sit beside the word, never inside it."""
    if verdict is None:
        return None
    return {
        "verdict": verdict.verdict.value,
        "confidence": verdict.confidence,
        "completeness": verdict.completeness,
        "reason": verdict.reason,
        "resolution_hint": verdict.resolution_hint,
        "days_since_lapse": verdict.days_since_lapse,
        "partial": verdict.partial,
        "partially_reconstructed": verdict.partially_reconstructed,
        "action_blocked": verdict.action_blocked,
        "missing_required": list(verdict.missing_required),
        "failed_sources": list(verdict.failed_sources),
        "asof": verdict.asof.isoformat(),
    }


def unresolved_document(resolution: VehicleResolution) -> dict[str, Any]:
    """Stage 1 declined to name a vehicle. Say which silence this was (`§14.2`).

    A quiet anchor is `unavailable` — the registry may hold the vehicle and simply
    did not answer. An anchor that answered and offered nothing close enough is
    `not_found`, which is information. `AMBIGUOUS` is also `not_found` at page level
    (no single vehicle was loaded) but keeps its own `identity_outcome`, because
    "several vehicles look like this" is not "no vehicle looks like this".
    """
    silent = resolution.anchor_outcome is Outcome.NO_RESPONSE
    anchor = identity_source_id()
    sources = [
        {
            "source_id": source_id,
            "state": ("no-response" if silent else "empty") if source_id == anchor else "pruned",
            "latency_ms": None,
        }
        for source_id in SOURCE_ORDER
    ]
    return {
        "canonical": resolution.observed_canon,
        "kind": "unavailable" if silent else "not_found",
        "identity_outcome": resolution.outcome.value,
        "verdict": None,
        "sources": sources,
        "banner": None,
        "q1": None,
        "identity": {
            "observed": resolution.observed,
            "observed_canon": resolution.observed_canon,
            "path": resolution.path.value,
            "reason": resolution.reason,
            "truncated": resolution.truncated,
            "candidates": [
                {
                    "vrn": candidate.vrn,
                    "source_spelling": candidate.source_spelling,
                    "distance": candidate.distance_tenths / 10.0,
                }
                for candidate in resolution.candidates
            ],
        },
    }


def search_document(
    evaluation: Evaluation,
    *,
    observed: str,
    stp: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    reports = {item.source_id: item for item in evaluation.executed.sources}
    sources: list[dict[str, Any]] = []
    for source_id in SOURCE_ORDER:
        report = reports.get(source_id)
        if report is None:
            sources.append({"source_id": source_id, "state": "no-response", "latency_ms": None})
            continue
        latency = None if report.latency_ms is None else round(report.latency_ms)
        sources.append(
            {
                "source_id": source_id,
                "state": chip_state(report),
                "latency_ms": latency,
            }
        )
    identity = "UNRESOLVED"
    if evaluation.response is not None:
        identity = evaluation.response.identity.outcome
    kind = search_kind(sources)
    verdict: str | None = None
    if evaluation.verdict is not None and kind == "found":
        verdict = evaluation.verdict.verdict.value
    canonical = observed
    if evaluation.fused is not None:
        canonical = evaluation.fused.vrn
    elif evaluation.response is not None:
        canonical = evaluation.response.vrn
    q1 = None
    banner = None
    if kind == "found":
        banner = banner_payload(evaluation.verdict)
        if evaluation.response is not None:
            q1 = evaluation.response.model_dump(mode="json")
    payload: dict[str, Any] = {
        "canonical": canonical,
        "kind": kind,
        "identity_outcome": identity,
        "verdict": verdict,
        "sources": sources,
        "banner": banner,
        "q1": q1,
    }
    if stp is not None:
        payload["stp"] = stp
    return payload


def lookup_vehicle(
    app_root: Path,
    vrn: str,
    *,
    store: CorrespondenceStore | None = None,
    catalog: SourceCatalog | None = None,
    descriptors: Mapping[str, SourceDescriptor] | None = None,
    sighting: SightingEvidence | None = None,
) -> dict[str, Any]:
    """Run Q1 for a canonical plate and return the search / 360 document.

    `sighting` is what the camera reported *besides* the characters — body type and
    the capturing jurisdiction. It is the independent evidence `§12.1` step 3 needs to
    accept a repaired plate. Without it a damaged plate stays `UNRESOLVED` even when
    exactly one candidate is close, which is the refusal H12 is meant to demonstrate.
    """
    from mediator.explain import load_wrapper_descriptors

    observed = canon_vrn(vrn)
    held_catalog = catalog if catalog is not None else SourceCatalog.from_app(app_root)
    held_desc = descriptors if descriptors is not None else load_wrapper_descriptors()
    snapshot = (store if store is not None else load_store(app_root)).accepted_set()

    # `§12.1` stage 1. A plate that will not invert is not yet a malformed plate:
    # OCR damage (H12) is exactly what the identity anchor's candidate block exists
    # to repair. Only when stage 1 declines does the caller get a non-answer, and
    # even then it says which kind of non-answer it is (`§14.2`).
    resolution: VehicleResolution | None = None
    target = observed
    if not is_exact_identity(observed):
        resolution = resolve_against_rto(
            observed, held_catalog, held_desc, sighting=sighting
        )
        if not resolution.fan_out or resolution.resolved_vrn is None:
            return unresolved_document(resolution)
        target = resolution.resolved_vrn

    evaluation = evaluate_query(
        q1_for_vrn(target),
        held_catalog,
        held_desc,
        accepted=snapshot.members,
        mapping_version=snapshot.content_hash,
        identity=resolution,
    )
    document = search_document(evaluation, observed=target)
    if document["kind"] == "found":
        result = apply_stp(
            verdict=evaluation.verdict,
            response=evaluation.response,
            app_root=app_root,
            catalog=held_catalog,
        )
        document["stp"] = result.as_dict()
    return document

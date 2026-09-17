"""Search lookup document (`SETU-0039`, `§19.1`, `§14.2`).

Silence on a verdict-critical source with no rows is `unavailable`, not H10.
MoRTH/ANPR silence does not invent a vehicle and does not block H10.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from common.result import Outcome
from common.verdict import VehicleVerdict, VerdictDocument
from mediator.app import create_app
from mediator.lookup import banner_payload, search_kind, unresolved_document
from mediator.resolve import (
    Corroboration,
    IdentityOutcome,
    RankedCandidate,
    ResolutionPath,
    VehicleResolution,
)


def _chips(*pairs: tuple[str, str]) -> list[dict[str, str]]:
    return [{"source_id": source_id, "state": state} for source_id, state in pairs]


def test_a_source_that_holds_rows_is_found_even_when_another_is_silent() -> None:
    assert (
        search_kind(
            _chips(
                ("anpr", "answered"),
                ("insurance", "answered"),
                ("rto", "answered"),
                ("theft", "empty"),
                ("morth", "no-response"),
            )
        )
        == "found"
    )


def test_critical_silence_with_no_rows_is_unavailable_not_not_found() -> None:
    """Collapsing these is the `§14.2` bug on the search screen."""
    assert (
        search_kind(
            _chips(
                ("anpr", "empty"),
                ("insurance", "no-response"),
                ("rto", "empty"),
                ("theft", "empty"),
                ("morth", "pruned"),
            )
        )
        == "unavailable"
    )


def test_morth_silence_does_not_block_h10() -> None:
    assert (
        search_kind(
            _chips(
                ("anpr", "empty"),
                ("insurance", "empty"),
                ("rto", "empty"),
                ("theft", "empty"),
                ("morth", "no-response"),
            )
        )
        == "not_found"
    )


def test_all_empty_is_h10() -> None:
    assert (
        search_kind(
            _chips(
                ("anpr", "empty"),
                ("insurance", "empty"),
                ("rto", "empty"),
                ("theft", "empty"),
                ("morth", "empty"),
            )
        )
        == "not_found"
    )


def test_lookup_refuses_a_blank_vrn(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path, autorun=False))
    missing = client.get("/lookup")
    assert missing.status_code == 400
    blank = client.get("/lookup", params={"vrn": "   "})
    assert blank.status_code == 400


def test_no_route_kills_the_process(tmp_path: Path) -> None:
    """`bin/setu stop` signals the pid; no HTTP route may exit the process."""
    client = TestClient(create_app(tmp_path, autorun=False))
    assert client.get("/halt").status_code == 404


def test_banner_payload_keeps_confidence_beside_the_word() -> None:
    document = VerdictDocument(
        vrn="ZZ0AAA0001",
        asof=date(2026, 9, 4),
        verdict=VehicleVerdict.INSURED,
        confidence=0.94,
        completeness=1.0,
        identity_confidence=0.94,
        identity_outcome="RESOLVED",
    )
    banner = banner_payload(document)
    assert banner is not None
    assert banner["verdict"] == "INSURED"
    assert banner["confidence"] == 0.94
    assert banner["completeness"] == 1.0
    assert banner["reason"] == ""


def test_insufficient_banner_carries_reason_and_hint() -> None:
    document = VerdictDocument(
        vrn="ZZ0AAA0001",
        asof=date(2026, 9, 4),
        verdict=VehicleVerdict.INSUFFICIENT_EVIDENCE,
        confidence=0.67,
        completeness=0.67,
        identity_confidence=1.0,
        identity_outcome="RESOLVED",
        reason="theft did not answer (timeout)",
        resolution_hint="restore theft and re-query",
        partial=True,
        failed_sources=("theft",),
        missing_required=("theft",),
    )
    banner = banner_payload(document)
    assert banner is not None
    assert banner["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert "theft did not answer" in banner["reason"]
    assert "restore theft" in banner["resolution_hint"]
    assert banner["failed_sources"] == ["theft"]


def _resolution(
    *,
    outcome: IdentityOutcome,
    anchor: Outcome | None,
    candidates: tuple[RankedCandidate, ...] = (),
) -> VehicleResolution:
    return VehicleResolution(
        outcome=outcome,
        observed="ZZOAOI15O8",
        observed_canon="ZZOAOI15O8",
        path=ResolutionPath.BLOCKED,
        resolved_vrn=None,
        candidates=candidates,
        truncated=False,
        reason="test",
        anchor_outcome=anchor,
    )


def test_a_quiet_anchor_is_unavailable_not_not_found() -> None:
    """`§14.2` again, one stage earlier: stage 1 can fail for two different reasons."""
    doc = unresolved_document(
        _resolution(outcome=IdentityOutcome.UNRESOLVED, anchor=Outcome.NO_RESPONSE)
    )
    assert doc["kind"] == "unavailable"
    assert doc["identity_outcome"] == "UNRESOLVED"
    assert doc["verdict"] is None
    states = {item["source_id"]: item["state"] for item in doc["sources"]}
    assert states["rto"] == "no-response"


def test_an_answering_anchor_with_no_close_candidate_is_not_found() -> None:
    doc = unresolved_document(
        _resolution(outcome=IdentityOutcome.UNRESOLVED, anchor=Outcome.ANSWERED)
    )
    assert doc["kind"] == "not_found"
    states = {item["source_id"]: item["state"] for item in doc["sources"]}
    assert states["rto"] == "empty"


def test_ambiguous_keeps_its_own_name_and_carries_the_candidates() -> None:
    """"Several vehicles look like this" must not read as "no vehicle does"."""
    ranked = (
        RankedCandidate(
            vrn="ZZ0AOI1508",
            source_spelling="ZZ-0A-OI-1508",
            distance_tenths=6,
            corroboration=Corroboration(),
        ),
    )
    doc = unresolved_document(
        _resolution(
            outcome=IdentityOutcome.AMBIGUOUS, anchor=Outcome.ANSWERED, candidates=ranked
        )
    )
    assert doc["identity_outcome"] == "AMBIGUOUS"
    identity = doc["identity"]
    assert isinstance(identity, dict)
    assert identity["candidates"] == [
        {"vrn": "ZZ0AOI1508", "source_spelling": "ZZ-0A-OI-1508", "distance": 0.6}
    ]

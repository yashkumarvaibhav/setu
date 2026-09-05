"""Search lookup document (`SETU-0039`, `§19.1`, `§14.2`).

Silence on a verdict-critical source with no rows is `unavailable`, not H10.
MoRTH/ANPR silence does not invent a vehicle and does not block H10.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from common.verdict import VehicleVerdict, VerdictDocument
from mediator.app import create_app
from mediator.lookup import banner_payload, search_kind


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

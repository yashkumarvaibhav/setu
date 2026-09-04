"""Search lookup document (`SETU-0039`, `§19.1`, `§14.2`).

Silence on a verdict-critical source with no rows is `unavailable`, not H10.
MoRTH/ANPR silence does not invent a vehicle and does not block H10.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from mediator.app import create_app
from mediator.lookup import search_kind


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

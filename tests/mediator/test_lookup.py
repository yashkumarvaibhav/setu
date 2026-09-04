"""Search lookup document (`SETU-0039`, `§19.1`, `§14.2`).

Silence plus an unresolved identity is `unavailable`, not H10 not-found.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from mediator.app import create_app
from mediator.lookup import search_kind


def test_resolved_vehicle_is_found_even_when_a_source_is_silent() -> None:
    assert search_kind("RESOLVED", ("answered", "no-response")) == "found"


def test_unresolved_with_silence_is_unavailable_not_not_found() -> None:
    """Collapsing these is the `§14.2` bug on the search screen."""
    assert search_kind("UNRESOLVED", ("empty", "no-response")) == "unavailable"
    assert search_kind("UNRESOLVED", ("empty", "empty", "pruned")) == "not_found"


def test_ambiguous_identity_is_not_h10() -> None:
    assert search_kind("AMBIGUOUS", ("answered", "empty")) == "found"


def test_lookup_refuses_a_blank_vrn(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path, autorun=False))
    missing = client.get("/lookup")
    assert missing.status_code == 400
    blank = client.get("/lookup", params={"vrn": "   "})
    assert blank.status_code == 400

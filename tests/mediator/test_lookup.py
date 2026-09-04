"""Search lookup document (`SETU-0039`, `§19.1`, `§14.2`).

Silence with no answering source is `unavailable`, not H10 not-found.
A typed plate that identity 'resolved' still needs a source that holds it.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from mediator.app import create_app
from mediator.lookup import search_kind


def test_a_source_that_holds_rows_is_found_even_when_another_is_silent() -> None:
    assert search_kind(("answered", "no-response")) == "found"


def test_silence_with_no_rows_is_unavailable_not_not_found() -> None:
    """Collapsing these is the `§14.2` bug on the search screen."""
    assert search_kind(("empty", "no-response")) == "unavailable"
    assert search_kind(("empty", "empty", "pruned")) == "not_found"


def test_rows_from_any_source_are_a_loaded_vehicle() -> None:
    assert search_kind(("answered", "empty")) == "found"


def test_resolved_spelling_with_no_rows_is_h10() -> None:
    """Identity may resolve the typed plate; search still requires a source that holds it."""
    assert search_kind(("empty", "empty", "pruned")) == "not_found"


def test_no_rows_and_a_silent_source_is_unavailable() -> None:
    assert search_kind(("empty", "no-response")) == "unavailable"


def test_lookup_refuses_a_blank_vrn(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path, autorun=False))
    missing = client.get("/lookup")
    assert missing.status_code == 400
    blank = client.get("/lookup", params={"vrn": "   "})
    assert blank.status_code == 400

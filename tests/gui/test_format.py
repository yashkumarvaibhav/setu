"""Operator-facing display helpers (`SETU-0049`)."""

from __future__ import annotations

from datetime import UTC, datetime

from gui.format import (
    human_display,
    human_failure,
    human_utc,
    human_vocab,
    operator_text,
)


def test_human_utc_drops_microseconds_and_states_the_zone() -> None:
    assert (
        human_utc("2026-09-05T01:27:46.519610+00:00")
        == "2026-09-05 01:27 UTC"
    )
    assert human_utc("2026-09-03") == "2026-09-03"
    assert human_utc(None) == "—"
    assert human_utc("") == "—"
    assert human_utc("not-a-time") == "not-a-time"
    naive = datetime(2026, 9, 4, 12, 0, 0, tzinfo=UTC)
    assert human_utc(naive) == "2026-09-04 12:00 UTC"


def test_human_vocab_keeps_known_abbreviations() -> None:
    assert human_vocab("THIRD_PARTY") == "Third party"
    assert human_vocab("INACTIVE") == "Inactive"
    assert human_vocab("SEDAN") == "Sedan"
    assert human_vocab("LMV") == "LMV"
    assert human_vocab("SYNIN20260000001") == "SYNIN20260000001"
    assert human_vocab("MARUTI") == "MARUTI"
    assert human_vocab(None) == "—"


def test_human_display_formats_times_and_enums() -> None:
    assert human_display("2026-08-01T10:00:00") == "2026-08-01 10:00 UTC"
    assert human_display("COMPREHENSIVE") == "Comprehensive"
    assert human_display(True) == "Yes"
    assert human_display(None) == "—"


def test_human_failure_rewrites_transport_and_timeout() -> None:
    assert (
        human_failure("insurance did not answer (TIMEOUT)")
        == "insurance did not answer (timed out)"
    )
    assert (
        human_failure("morth wrapper is not reachable (TRANSPORT)")
        == "morth wrapper is not reachable (unreachable)"
    )
    assert human_failure("ordinary prose") == "ordinary prose"


def test_operator_text_strips_course_refs_and_internal_names() -> None:
    text = operator_text(
        "INSUFFICIENT_EVIDENCE — never auto-filed (§17.1, §17.2): "
        "insurance did not answer (TIMEOUT)"
    )
    assert "§" not in text
    assert "TIMEOUT" not in text
    assert "Insufficient evidence" in text
    assert "timed out" in text
    assert "morth wrapper" not in operator_text("morth wrapper SOURCE_ERROR")
    assert "store failed" in operator_text("morth wrapper SOURCE_ERROR")

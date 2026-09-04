"""`docs/06-federation.md` must not drift from the federation CLI (`SETU-0037`).

A rubric document is graded. The first line, the five inverted literals, the
four §10.5 queries, the failure matrix and the owner-check commands are
checked here against the code that produced them.
"""

from __future__ import annotations

from pathlib import Path

from mediator.explain import format_literals, load_wrapper_descriptors
from mediator.query import Q1_VRN, Q4_VRN_A, Q4_VRN_B
from mediator.reformulate import q1_for_vrn, reformulate
from sources.generator import (
    FIXTURE_CLEAN_INSURED,
    FIXTURE_NEVER_INSURED,
    FIXTURE_OWNER_WITH_TWO_VEHICLES,
    FIXTURE_OWNER_WITH_TWO_VEHICLES_B,
    FIXTURE_SCRAPPED_STILL_SIGHTED,
)

APP_ROOT = Path(__file__).resolve().parents[2]
DOC = APP_ROOT / "docs" / "06-federation.md"


def test_the_document_states_rubric_item_6_on_the_first_line() -> None:
    """A TA grading item 6 should not have to search for where federation is described."""
    first = DOC.read_text(encoding="utf-8").splitlines()[0]
    assert first == "**Rubric item 6 — SQL decomposition and federation.**"


def test_the_document_contains_a_full_q1_trace_and_five_literals() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert "global query Q1" in text
    assert "Vehicle.vrn = 'ZZ0AAA0001'" in text
    assert "ZZ 0A AA 0001" in text
    assert "ZZ-0A-AA-0001" in text
    assert "zz0aaa0001" in text
    for source_id in ("anpr", "insurance", "rto", "theft", "morth"):
        assert source_id in text
    unfold = reformulate(q1_for_vrn(FIXTURE_CLEAN_INSURED), load_wrapper_descriptors())
    for line in format_literals(unfold).splitlines():
        stripped = line.strip()
        if not stripped or stripped in {"literals"}:
            continue
        if stripped.startswith("one global"):
            continue
        assert stripped in text
    unfold_block = text.split("```\nglobal query Q1", 1)[1].split("```", 1)[0]
    assert "FROM" not in unfold_block
    assert "WHERE" not in unfold_block


def test_named_fixtures_and_the_four_queries_are_in_the_document() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert FIXTURE_CLEAN_INSURED == Q1_VRN
    assert FIXTURE_OWNER_WITH_TWO_VEHICLES == Q4_VRN_A
    assert FIXTURE_OWNER_WITH_TWO_VEHICLES_B == Q4_VRN_B
    for needle in (
        "Q1",
        "Q2",
        "Q3",
        "Q4",
        FIXTURE_CLEAN_INSURED,
        FIXTURE_NEVER_INSURED,
        FIXTURE_SCRAPPED_STILL_SIGHTED,
        FIXTURE_OWNER_WITH_TWO_VEHICLES,
        FIXTURE_OWNER_WITH_TWO_VEHICLES_B,
        Q4_VRN_A,
        Q4_VRN_B,
    ):
        assert needle in text


def test_the_failure_matrix_and_the_owner_check_are_in_the_document() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert "--trace" in text
    assert "bin/setu stop insurance" in text
    assert "INSUFFICIENT_EVIDENCE" in text
    assert "NO_RESPONSE" in text
    assert "ANSWERED_EMPTY" in text
    assert "PRUNED" in text
    assert "silence is not 'no policy'" in text
    assert "UNINSURED" in text
    assert "action blocked" in text
    assert "C§2.8" in text
    assert "§14.2" in text
    assert "SETU-0040" in text
    assert "uninsured_sighting_daily" in text
    assert "SETU-0044" in text
    assert "wall" in text.lower()
    assert "MR-004" in text

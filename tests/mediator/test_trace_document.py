"""Federation trace JSON (`SETU-0041`, `§19.3`, `§10.2`, `§10.3`).

The GUI consumes this document. Five inverted literals, Q3's insurance prune,
and four plan states that must not collapse.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from common.result import FailureReason, Outcome
from mediator.app import create_app
from mediator.catalog import SourceCatalog
from mediator.execute import SourceReport, SourceState
from mediator.explain import load_wrapper_descriptors
from mediator.plan import plan_query
from mediator.query import Q3_ADVERSE_ON_ROAD
from mediator.reformulate import q1_for_vrn, reformulate
from mediator.trace import (
    execution_chip_state,
    literals_payload,
    plan_payload,
    unfolding_payload,
)
from sources.generator import FIXTURE_CLEAN_INSURED

APP = Path(__file__).resolve().parents[2]


def test_q1_literals_are_five_source_spellings() -> None:
    descriptors = load_wrapper_descriptors()
    unfold = reformulate(q1_for_vrn(FIXTURE_CLEAN_INSURED), descriptors)
    rows = literals_payload(unfold)
    by_id = {item["source_id"]: item for item in rows}
    assert list(by_id) == ["anpr", "insurance", "rto", "theft", "morth"]
    assert by_id["anpr"]["literal"] == "ZZ 0A AA 0001"
    assert by_id["theft"]["literal"] == "zz0aaa0001"
    assert by_id["rto"]["literal"] == "ZZ-0A-AA-0001"
    assert by_id["insurance"]["literal"] == "ZZ0AAA0001"
    assert by_id["morth"]["literal"] == "ZZ0AAA0001"
    assert by_id["anpr"]["literal"] != by_id["theft"]["literal"]


def test_q1_unfolding_names_gav_substitution() -> None:
    descriptors = load_wrapper_descriptors()
    unfold = reformulate(q1_for_vrn(FIXTURE_CLEAN_INSURED), descriptors)
    kinds = {step["kind"] for step in unfolding_payload(unfold)}
    assert "unfold" in kinds
    assert "invert" in kinds


def test_q3_plan_prunes_insurance_with_a_reason() -> None:
    descriptors = load_wrapper_descriptors()
    catalog = SourceCatalog.from_app(APP)
    plan = plan_query(Q3_ADVERSE_ON_ROAD, descriptors, catalog.registrations)
    payload = plan_payload(plan)
    insurance = next(
        item for item in payload["sources"] if item["source_id"] == "insurance"
    )
    assert insurance["disposition"] == "PRUNED"
    assert "not asked" in insurance["reason"]
    assert (
        "insurance" in insurance["reason"]
        or "InsuranceCover" in insurance["reason"]
        or "Q3" in insurance["reason"]
    )


def test_execution_chip_states_do_not_collapse() -> None:
    pruned = SourceReport(
        source_id="insurance",
        state=SourceState.PRUNED,
        reason="not asked",
        budget_ms=200,
        wave=None,
        latency_ms=None,
        row_count=None,
        outcome=None,
        failure_reason=None,
    )
    blocked = SourceReport(
        source_id="insurance",
        state=SourceState.BLOCKED,
        reason="no identity keys",
        budget_ms=200,
        wave=1,
        latency_ms=None,
        row_count=None,
        outcome=None,
        failure_reason=None,
    )
    empty = SourceReport(
        source_id="theft",
        state=SourceState.CALLED,
        reason="wave 0",
        budget_ms=200,
        wave=0,
        latency_ms=8.0,
        row_count=0,
        outcome=Outcome.ANSWERED_EMPTY,
        failure_reason=None,
    )
    failed = SourceReport(
        source_id="morth",
        state=SourceState.CALLED,
        reason="wrapper error",
        budget_ms=200,
        wave=0,
        latency_ms=7.0,
        row_count=None,
        outcome=Outcome.NO_RESPONSE,
        failure_reason=FailureReason.SOURCE_ERROR,
    )
    assert execution_chip_state(pruned) == "pruned"
    assert execution_chip_state(blocked) == "blocked"
    assert execution_chip_state(empty) == "empty"
    assert execution_chip_state(failed) == "no-response"
    assert len({execution_chip_state(item) for item in (pruned, blocked, empty, failed)}) == 4


def test_trace_http_requires_vrn_for_q1(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path, autorun=False))
    missing = client.get("/trace", params={"query": "Q1"})
    assert missing.status_code == 400
    unknown = client.get("/trace", params={"query": "Q9"})
    assert unknown.status_code == 400

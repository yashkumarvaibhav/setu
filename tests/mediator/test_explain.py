"""Federation trace CLI (`SETU-0037`, `§10.2`, `§10.5`).

The P04 owner check is terminal, not a GUI: `--vrn <fixture> --trace` must show
the global query, five source-side subqueries, five inverted literals, per-source
timings, and the verdict. `SETU-0040` is the GUI.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from common.result import Outcome
from common.verdict import VehicleVerdict, VerdictDocument
from mediator.catalog import SourceCatalog
from mediator.execute import ExecutedPlan, SourceReport, SourceState
from mediator.explain import format_literals, format_trace, load_wrapper_descriptors
from mediator.plan import compile_plan
from mediator.query import DEFAULT_ASOF, Q1_VRN
from mediator.reformulate import q1_for_vrn, reformulate
from mediator.verdict import format_verdict
from sources.generator import FIXTURE_CLEAN_INSURED

APP = Path(__file__).resolve().parents[2]


def test_fixture_clean_insured_is_q1_vrn() -> None:
    assert FIXTURE_CLEAN_INSURED == Q1_VRN == "ZZ0AAA0001"


def test_help_names_the_trace_flag() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "src.mediator.explain", "--help"],
        cwd=APP,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "--trace" in proc.stdout
    assert "timings" in proc.stdout.lower() or "per-source" in proc.stdout.lower()


def test_trace_without_vrn_is_refused() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "src.mediator.explain", "--trace"],
        cwd=APP,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "--trace requires --vrn" in proc.stderr or "--trace requires --vrn" in proc.stdout


def test_literals_are_five_source_spellings_of_one_plate() -> None:
    descriptors = load_wrapper_descriptors()
    unfold = reformulate(q1_for_vrn(FIXTURE_CLEAN_INSURED), descriptors)
    text = format_literals(unfold)
    assert "ZZ0AAA0001" in text
    assert "ZZ 0A AA 0001" in text
    assert "ZZ-0A-AA-0001" in text
    assert "zz0aaa0001" in text
    for source_id in ("anpr", "insurance", "rto", "theft", "morth"):
        assert source_id in text
    assert "SELECT" not in text
    assert text.index("anpr") < text.index("theft")


def test_format_trace_names_query_literals_execution_and_verdict() -> None:
    descriptors = load_wrapper_descriptors()
    query = q1_for_vrn(FIXTURE_CLEAN_INSURED)
    unfold = reformulate(query, descriptors)
    catalog = SourceCatalog.from_app(APP)
    plan = compile_plan(unfold, descriptors, catalog.registrations)
    executed = ExecutedPlan(
        plan=plan,
        calls=(),
        results={},
        sources=tuple(
            SourceReport(
                source_id=item.source_id,
                state=SourceState.CALLED,
                reason="",
                budget_ms=item.budget_ms,
                wave=item.wave,
                latency_ms=12.0,
                row_count=1,
                outcome=Outcome.ANSWERED,
                failure_reason=None,
            )
            for item in plan.sources
        ),
        wall_ms=20.0,
    )
    verdict = VerdictDocument(
        vrn=FIXTURE_CLEAN_INSURED,
        asof=DEFAULT_ASOF,
        verdict=VehicleVerdict.INSURED,
        confidence=1.0,
        completeness=1.0,
        identity_confidence=1.0,
        identity_outcome="RESOLVED",
        reason="",
        resolution_hint="",
    )
    text = format_trace(unfold, plan, executed, verdict)
    assert "global query Q1" in text
    assert "literals" in text
    assert "ZZ 0A AA 0001" in text
    assert "execution" in text
    assert "INSURED" in text
    assert format_verdict(verdict).strip() in text
    assert "SELECT" not in text

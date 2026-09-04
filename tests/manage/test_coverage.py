"""`bin/setu coverage` and `heterogeneity` (`SETU-0011`, `§5`, `§6.2`, `H10`, `§14.2`).

Two things are pinned here beyond "the report runs". First, every `§5` row H1..H13
resolves to a named fixture that is actually in a live source — `§5` calls itself an
acceptance checklist, so an unresolvable row is a failure, not a formatting gap.
Second, the report refuses to draw conclusions it has not earned: an unreachable
source does not become an empty one, and "nothing leaked" from a source holding
nothing is reported as unconfirmable rather than as a pass.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest

from manage.coverage import (
    DELIBERATE_GAPS,
    collect,
    coverage_report,
    format_coverage,
    format_heterogeneity,
)
from manage.inspect import SOURCE_ORDER
from sources.anpr.load import load_app as load_anpr
from sources.insurance.load import load_app as load_insurance
from sources.morth.load import load_app as load_morth
from sources.provision import provision
from sources.rto.load import load_app as load_rto
from sources.settings import load_settings
from sources.theft.load import load_app as load_theft

APP_ROOT = Path(__file__).resolve().parents[2]
HETEROGENEITY_ROWS = tuple(f"H{i}" for i in range(1, 14))


@pytest.fixture(scope="module")
def seeded() -> Any:
    provision(APP_ROOT)
    for load_one in (load_anpr, load_insurance, load_rto, load_theft, load_morth):
        load_one(APP_ROOT)
    return load_settings(APP_ROOT)


@pytest.fixture(scope="module")
def fixtures() -> dict[str, Any]:
    path = APP_ROOT / "var" / "corpus" / "fixtures.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_every_source_reports_its_own_vehicles(seeded: Any) -> None:
    reports = {r.source: r for r in collect(APP_ROOT, seeded)}
    assert set(reports) == set(SOURCE_ORDER)
    for source, report in reports.items():
        assert not report.unavailable, f"{source}: {report.unavailable}"
        assert report.vehicles, source
        assert report.relations, source


def test_the_deliberate_gaps_hold(seeded: Any, fixtures: dict[str, Any]) -> None:
    """`§6.2` — these cohorts exist to be missing from exactly one source."""
    reports = {r.source: r for r in collect(APP_ROOT, seeded)}
    for cohort, source, _why in DELIBERATE_GAPS:
        members = [m for m in fixtures["cohorts"][cohort] if isinstance(m, str)]
        assert members, cohort
        held = reports[source].vehicles
        assert held, f"{source} holds nothing — the gap check would be vacuous"
        leaked = [m for m in members if m in held]
        assert not leaked, f"{cohort} leaked into {source}: {leaked[:3]}"


def test_a_gap_is_reported_as_coverage_not_as_an_error(
    seeded: Any, fixtures: dict[str, Any]
) -> None:
    text = format_coverage(collect(APP_ROOT, seeded), fixtures)
    assert "signal, not an error" in text
    assert "DELIBERATE GAPS" in text
    for cohort, _source, _why in DELIBERATE_GAPS:
        assert cohort in text


def test_an_unreachable_source_does_not_become_an_empty_one(
    seeded: Any, fixtures: dict[str, Any]
) -> None:
    """`§14.2` again, in the report that would most naturally get this wrong."""
    broken = dataclasses.replace(seeded, morth_relpath="var/db/does-not-exist")
    reports = {r.source: r for r in collect(APP_ROOT, broken)}
    assert reports["morth"].unavailable
    assert reports["morth"].vehicles == frozenset()
    text = format_coverage(reports.values(), fixtures)
    assert "did not answer" in text
    # The overlap histogram must not be drawn from four sources and presented as five.
    assert "Overlap not computed" in text
    assert "HOW MANY SOURCES HOLD EACH VEHICLE" not in text


def test_an_empty_source_cannot_pass_a_gap_check(
    seeded: Any, fixtures: dict[str, Any]
) -> None:
    """A source holding nothing proves no gap — that is unconfirmable, not 'ok'."""
    reports = [
        dataclasses.replace(r, vehicles=frozenset()) if r.source == "insurance" else r
        for r in collect(APP_ROOT, seeded)
    ]
    text = format_coverage(reports, fixtures)
    line = next(line for line in text.splitlines() if "never_insured" in line)
    assert "cannot confirm" in line
    assert "ok " not in line


def test_every_section_5_row_resolves_to_a_live_fixture(seeded: Any) -> None:
    """`§5` is an acceptance checklist; an unresolvable row is a failing row."""
    text = format_heterogeneity(APP_ROOT, seeded)
    for row in HETEROGENEITY_ROWS:
        assert f"\n{row:<5}" in f"\n{text}", row
    assert "[!]" not in text, "a §5 row is unresolved or its source went silent"
    # Every row must name a vehicle and say who holds it, not just print a heading.
    for line in text.splitlines():
        if line.startswith("H") and line[1:2].isdigit():
            assert "ZZ" in line, line


def test_the_five_key_attribute_names_appear_under_h1(seeded: Any) -> None:
    text = format_heterogeneity(APP_ROOT, seeded)
    for attribute in (
        "plate_text",
        "vehicle_regn",
        "registration_mark",
        "veh_reg_num",
        "vehicle_id",
    ):
        assert attribute in text


def test_h4_shows_both_name_granularities(seeded: Any) -> None:
    """The `rto` single column and the `morth` nested pair, side by side."""
    text = format_heterogeneity(APP_ROOT, seeded)
    h4 = next(line for line in text.splitlines() if line.startswith("H4 "))
    assert "rto_owner_full_name" in h4
    assert "first_name" in h4
    assert "last_name" in h4


def test_coverage_report_runs_end_to_end(seeded: Any) -> None:
    text = coverage_report(APP_ROOT, seeded)
    assert "COVERAGE" in text
    assert "distinct vehicles" in text

"""Federation trace screen (`SETU-0041`, `§19.3`, `§10`, `UIUX.md` S3).

Rubric items 5 and 6 on one plate: five source-side literals, pruned ≠ failed
≠ empty ≠ blocked, and a mapped value that links to its correspondence.
A timeout is not an empty table.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from gui.app import MediatorUnreachable, create_app
from sources.generator import FIXTURE_CLEAN_INSURED, FIXTURE_OVERLAPPING_POLICIES

GUI = Path(__file__).resolve().parents[2] / "src" / "gui"
STATIC = GUI / "static"
TEMPLATES = GUI / "templates"
HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")

TraceFn = Callable[[str, str], dict[str, Any]]


def _literals(canonical: str = FIXTURE_CLEAN_INSURED) -> list[dict[str, str]]:
    compact = canonical
    spaced = f"{canonical[:2]} {canonical[2:4]} {canonical[4:6]} {canonical[6:]}"
    hyphen = f"{canonical[:2]}-{canonical[2:4]}-{canonical[4:6]}-{canonical[6:]}"
    lower = canonical.lower()
    return [
        {
            "source_id": "anpr",
            "target": "anpr.plate_reads.plate_text",
            "literal": spaced,
            "plate_format": "SPACED_UPPER",
        },
        {
            "source_id": "insurance",
            "target": "insurance.policy.vehicle_regn",
            "literal": compact,
            "plate_format": "COMPACT_UPPER",
        },
        {
            "source_id": "rto",
            "target": "rto.registration.registration_mark",
            "literal": hyphen,
            "plate_format": "HYPHENATED_UPPER",
        },
        {
            "source_id": "theft",
            "target": "theft.theft_report.veh_reg_num",
            "literal": lower,
            "plate_format": "COMPACT_LOWER",
        },
        {
            "source_id": "morth",
            "target": "morth.enforcement_case.vehicle_id",
            "literal": compact,
            "plate_format": "COMPACT_UPPER",
        },
    ]


def _execution(
    *,
    insurance: str = "answered",
    theft: str = "empty",
    morth: str = "no-response",
) -> dict[str, Any]:
    states = {
        "anpr": "answered",
        "insurance": insurance,
        "rto": "answered",
        "theft": theft,
        "morth": morth,
    }
    copy = {
        "answered": "wave 0: independent call for query Q1",
        "empty": "wave 0: independent call for query Q1",
        "pruned": (
            "not asked: query Q3 mentions Adverse, Sighting, which do not unfold "
            "onto insurance (§10.3). This is not a missing required source (§14.4) "
            "and is not a source that failed to answer (§14.2)."
        ),
        "blocked": "waiting for identity — will not be fetched unrestricted",
        "no-response": "morth wrapper SOURCE_ERROR",
    }
    rows = []
    for source_id, chip in states.items():
        error = "TIMEOUT" if chip == "no-response" else None
        if chip == "pruned":
            state = "PRUNED"
            outcome = None
        elif chip == "blocked":
            state = "BLOCKED"
            outcome = None
        elif chip == "no-response":
            state = "CALLED"
            outcome = "NO_RESPONSE"
        elif chip == "empty":
            state = "CALLED"
            outcome = "ANSWERED_EMPTY"
        else:
            state = "CALLED"
            outcome = "ANSWERED"
        rows.append(
            {
                "source_id": source_id,
                "state": state,
                "chip_state": chip,
                "outcome": outcome,
                "reason": copy[chip],
                "error": error,
                "latency_ms": None if chip in {"pruned", "blocked", "no-response"} else 12,
                "row_count": None
                if chip in {"pruned", "blocked", "no-response"}
                else (0 if chip == "empty" else 3),
            }
        )
    return {"wall_ms": 44, "sources": rows}


def _q1_doc(
    canonical: str = FIXTURE_CLEAN_INSURED,
    *,
    degraded: bool = True,
    insurance: str = "answered",
) -> dict[str, Any]:
    return {
        "kind": "trace",
        "canonical": canonical,
        "degraded": degraded,
        "query": {
            "label": "Q1",
            "relations": ["Vehicle", "Owner", "InsuranceCover"],
            "asof": "2026-09-03",
            "predicate": f"Vehicle.vrn = {canonical!r}",
            "joins": [],
        },
        "unfolding": [
            {"kind": "unfold", "detail": "unfold Vehicle → rto.registration"},
            {
                "kind": "invert",
                "detail": "invert Vehicle.vrn → anpr.plate_reads.plate_text",
                "inverted_literal": "ZZ 0A AA 0001",
            },
        ],
        "literals": _literals(canonical),
        "subqueries": [
            {
                "source_id": "anpr",
                "relation": "plate_reads",
                "predicates": [
                    {
                        "attribute": "plate_text",
                        "op": "=",
                        "value": "ZZ 0A AA 0001",
                        "display": "plate_text = 'ZZ 0A AA 0001'",
                    }
                ],
            }
        ],
        "plan": {"sources": [], "calls": []},
        "execution": _execution(insurance=insurance),
        "normalization": {
            "present": True,
            "empty_reason": "",
            "steps": [
                {
                    "stage": "identity",
                    "source_id": "mediator",
                    "relation": "Vehicle",
                    "attribute": "vrn",
                    "op": "canon_vrn",
                    "detail": "§11.1",
                    "input": canonical.lower(),
                    "output": canonical,
                }
            ],
        },
        "resolution": {
            "present": True,
            "empty_reason": "",
            "outcome": "RESOLVED",
            "path": "exact",
            "reason": "exact vrn after normalization (§11, §12.1 primary path)",
            "observed": canonical,
            "resolved_vrn": canonical,
            "candidates": [canonical],
            "corroboration": (
                "exact path after canon_vrn — corroboration is not required (§12.1)"
            ),
            "anchor_outcome": None,
        },
        "fusion": {
            "present": True,
            "empty_reason": "",
            "contested": [],
            "conflicts": [],
            "cover": "ACTIVE",
        },
        "mapped_values": [
            {
                "label": "make",
                "value": "MARUTI",
                "source_id": "rto",
                "source_relation": "registration",
                "source_attribute": "make",
                "mapping_rule_id": "MR-004",
                "correspondence_id": "rto.registration.make → Vehicle.make",
                "accepted_by": "accepted-set",
                "global_relation": "Vehicle",
                "global_attribute": "make",
                "href": (
                    "/review?correspondence=rto.registration.make"
                    "&source=rto&relation=registration&attribute=make"
                    "&global_relation=Vehicle&global_attribute=make&rule=MR-004"
                ),
            }
        ],
    }


def _q3_doc() -> dict[str, Any]:
    return {
        "kind": "trace",
        "canonical": None,
        "degraded": False,
        "query": {
            "label": "Q3",
            "relations": ["Adverse", "Sighting"],
            "asof": "2026-09-03",
            "predicate": "Adverse.resolution = 'OPEN'",
            "joins": ["Adverse.vrn = Sighting.vrn"],
        },
        "unfolding": [{"kind": "unfold", "detail": "unfold Adverse → theft.theft_report"}],
        "literals": [],
        "subqueries": [
            {
                "source_id": "theft",
                "relation": "theft_report",
                "predicates": [{"attribute": "resolution", "display": "resolution = 'OPEN'"}],
            }
        ],
        "plan": {
            "sources": [
                {
                    "source_id": "insurance",
                    "disposition": "PRUNED",
                    "reason": (
                        "not asked: query Q3 mentions Adverse, Sighting, which do not "
                        "unfold onto insurance (§10.3). This is not a missing required "
                        "source (§14.4) and is not a source that failed to answer (§14.2)."
                    ),
                    "wave": None,
                    "budget_ms": 200,
                }
            ],
            "calls": [],
        },
        "execution": _execution(insurance="pruned", theft="answered", morth="pruned"),
        "normalization": {
            "present": False,
            "empty_reason": (
                "This query did not assemble a vehicle envelope, so no §11 chain "
                "ran. That is not a source answering empty."
            ),
            "steps": [],
        },
        "resolution": {
            "present": False,
            "empty_reason": "This query does not resolve a single plate.",
            "candidates": [],
        },
        "fusion": {
            "present": False,
            "empty_reason": (
                "This query does not fuse a 360 record. A pruned source is named "
                "in the plan; it is not a fusion that found nothing."
            ),
            "contested": [],
            "conflicts": [],
            "cover": None,
        },
        "mapped_values": [],
    }


def _client(trace: TraceFn) -> TestClient:
    return TestClient(
        create_app(
            lookup=lambda _c: {"kind": "not_found"},
            trace=trace,
            require_login=False,
        )
    )


def test_idle_trace_is_not_an_empty_plan() -> None:
    html = _client(lambda _q, _v: _q1_doc()).get("/trace").text
    assert "Pick a query" in html
    assert 'data-density="compact"' in html
    assert "Q3" in html


def test_q1_shows_five_inverted_literals() -> None:
    html = _client(lambda _q, _v: _q1_doc()).get(f"/trace/{FIXTURE_CLEAN_INSURED}").text
    assert "ZZ 0A AA 0001" in html
    assert "zz0aaa0001" in html
    assert "ZZ-0A-AA-0001" in html
    assert html.index("anpr") < html.index("theft")
    assert 'data-role="literals"' in html
    assert "SELECT" not in html


def test_pruned_failed_empty_and_blocked_are_visually_distinct() -> None:
    def trace(query: str, vrn: str) -> dict[str, Any]:
        del query, vrn
        doc = _q1_doc()
        doc["execution"] = _execution(
            insurance="blocked", theft="empty", morth="no-response"
        )
        return doc

    html = _client(trace).get(f"/trace/{FIXTURE_CLEAN_INSURED}").text
    assert 'data-source-state="blocked"' in html
    assert 'data-source-state="empty"' in html
    assert 'data-source-state="no-response"' in html
    assert "blocked" in html
    assert "answered, nothing found" in html
    assert "no response" in html
    assert "TIMEOUT" not in html
    assert "Degraded" in html
    assert "timed out" in html.lower()
    assert "MoRTH" in html or "morth" in html.lower()


def test_q3_names_insurance_as_pruned() -> None:
    html = _client(lambda q, _v: _q3_doc() if q == "Q3" else _q1_doc()).get(
        "/trace", params={"query": "Q3"}
    ).text
    assert "Q3" in html
    assert 'data-source-state="pruned"' in html
    assert "insurance" in html
    assert "not asked" in html


def test_stages_and_correspondence_link_are_present() -> None:
    html = _client(lambda _q, _v: _q1_doc()).get(f"/trace/{FIXTURE_CLEAN_INSURED}").text
    assert "Standardization" in html
    assert "canon_vrn" in html
    assert "Vehicle identity" in html
    assert "exact" in html
    assert "Combined result" in html
    assert "MR-004" in html
    assert "rto.registration.make" in html
    assert "/review?" in html
    assert "accepted-set" in html
    assert 'href="#main-content"' in html
    visible = html.split("<template", 1)[0]
    assert "§" not in visible
    assert "SETU-" not in visible


def test_registry_selection_steps_replace_internal_operation_names() -> None:
    html = _client(lambda _q, _v: _q1_doc()).get(
        f"/trace/{FIXTURE_CLEAN_INSURED}"
    ).text.split("<template", 1)[0]
    assert "registry relation" in html
    assert "Vehicle is provided by rto.registration" in html
    assert "formatted value" in html
    assert "Format Vehicle.vrn for anpr.plate_reads.plate_text" in html
    assert "spaced uppercase" in html
    assert "HYPHENATED_UPPER" not in html
    assert ">unfold<" not in html.lower()
    assert ">invert<" not in html.lower()


def test_degraded_trace_is_not_an_empty_page() -> None:
    html = _client(lambda _q, _v: _q1_doc(degraded=True)).get(
        f"/trace/{FIXTURE_CLEAN_INSURED}"
    ).text
    visible = html.split("<template")[0]
    assert "Degraded" in visible
    assert 'data-role="execution"' in visible
    assert "No policies on record" not in visible
    assert "morth" in visible


def test_malformed_trace_path_is_format_not_empty() -> None:
    html = _client(lambda _q, _v: _q1_doc()).get("/trace/NOTAPLATE").text
    assert "well-formed" in html.lower() or "looks like" in html.lower()
    assert 'data-role="literals"' not in html


def test_unavailable_trace_is_not_empty() -> None:
    def boom(_q: str, _v: str) -> dict[str, Any]:
        raise MediatorUnreachable("The mediator did not respond with a trace.")

    html = _client(boom).get(f"/trace/{FIXTURE_CLEAN_INSURED}").text
    visible = html.split("<template")[0]
    assert "did not respond" in visible.lower()
    assert "Retry" in visible
    assert "No policies on record" not in visible


def test_mapping_review_trace_is_a_distinct_409_with_review_action() -> None:
    message = "Mapping review incomplete. Approve Vehicle.make."
    response = _client(
        lambda query, vrn: {
            "kind": "mapping_review",
            "canonical": vrn,
            "query": {"label": query},
            "message": message,
        }
    ).get(f"/trace/{FIXTURE_CLEAN_INSURED}")
    visible = response.text.split("<template", 1)[0]
    assert response.status_code == 409
    assert "Mapping review incomplete" in visible
    assert "Approve Vehicle.make" in visible
    assert 'href="/review">Review mappings</a>' in visible
    assert "did not respond" not in visible.lower()
    assert "Retry" not in visible


def test_unavailable_named_query_retry_preserves_the_query() -> None:
    def boom(_q: str, _v: str) -> dict[str, Any]:
        raise MediatorUnreachable("The mediator did not respond with a trace.")

    html = _client(boom).get("/trace", params={"query": "Q3"}).text
    assert 'href="/trace?query=Q3"' in html


def test_narrow_table_cells_have_visible_header_labels() -> None:
    """Every cell carries the label its stacked rendering prints.

    The stacking rules used to be repeated per view and keyed to the viewport.
    They are now one container query on `.tbl-wrap`, because the width that
    decides whether a table fits is the width the table actually has — the 360's
    evidence tables sit in half-width panels and were still scrolling sideways
    on a 1440px desktop.
    """
    template = (TEMPLATES / "trace.html").read_text(encoding="utf-8")
    table_cells = [line for line in template.splitlines() if "<td" in line]
    assert table_cells
    assert all("data-label=" in line for line in table_cells)
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert "container-name: tblwrap" in css
    assert "@container tblwrap (max-width: 52rem)" in css
    assert ".tbl td::before" in css


def test_technical_trace_steps_offer_plain_language_definitions() -> None:
    html = _client(lambda _q, _v: _q1_doc()).get(
        f"/trace/{FIXTURE_CLEAN_INSURED}"
    ).text
    for label in (
        "Registry selection",
        "Values sent to registries",
        "Standardization",
        "Vehicle identity",
        "Combined result",
    ):
        assert f'aria-label="What does {label} mean?"' in html
    assert "replaces each requested result type with the registry relations" in html
    assert "puts differently formatted registry values into one comparable form" in html


def test_four_data_states_are_designed_in_templates() -> None:
    html = _client(lambda _q, _v: _q1_doc()).get(f"/trace/{FIXTURE_CLEAN_INSURED}").text
    assert "tpl-trace-loading" in html
    assert "tpl-trace-empty" in html
    assert "tpl-trace-unavailable" in html
    assert "tpl-trace-error" in html
    empty = html[html.find("tpl-trace-empty") :]
    unavailable = html[html.find("tpl-trace-unavailable") :]
    assert "holds nothing" in empty.lower() or "answered" in empty.lower()
    assert "did not answer" in unavailable.lower() or "did not respond" in unavailable.lower()


def test_no_raw_hex_and_brand_is_not_on_text() -> None:
    offenders: list[str] = []
    for path in (TEMPLATES / "trace.html", STATIC / "shell.css"):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if HEX.search(line):
                offenders.append(f"{path.name}:{lineno}:{line.strip()}")
    assert not offenders, "raw hex:\n  " + "\n  ".join(offenders)
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert "color: var(--brand)" not in css
    assert "outline: 2px solid var(--brand)" not in css
    assert "overflow-x: clip" in css


def test_360_still_links_to_the_trace() -> None:
    def lookup(canonical: str) -> dict[str, Any]:
        return {
            "canonical": canonical,
            "kind": "found",
            "identity_outcome": "RESOLVED",
            "verdict": "INSURED",
            "sources": [
                {"source_id": "anpr", "state": "answered", "latency_ms": 12},
                {"source_id": "insurance", "state": "answered", "latency_ms": 40},
                {"source_id": "rto", "state": "answered", "latency_ms": 22},
                {"source_id": "theft", "state": "empty", "latency_ms": 9},
                {"source_id": "morth", "state": "no-response", "latency_ms": None},
            ],
        }

    html = TestClient(
        create_app(lookup=lookup, trace=lambda _q, _v: _q1_doc(), require_login=False)
    ).get(f"/vehicle/{FIXTURE_CLEAN_INSURED}").text
    assert f"/trace/{FIXTURE_CLEAN_INSURED}" in html
    assert "federation trace" in html.lower()


def test_overlapping_fixture_can_show_a_conflict() -> None:
    def trace(_q: str, _v: str) -> dict[str, Any]:
        doc = _q1_doc(FIXTURE_OVERLAPPING_POLICIES, degraded=False)
        doc["fusion"] = {
            "present": True,
            "empty_reason": "",
            "cover": "ACTIVE",
            "contested": [
                {
                    "name": "cover_status",
                    "value": "ACTIVE",
                    "candidates": [
                        {"value": "SYNCO", "source_id": "insurance", "relation": "policy"},
                        {"value": "QORIN", "source_id": "insurance", "relation": "policy"},
                    ],
                }
            ],
            "conflicts": [
                {
                    "class": "OVERLAPPING_POLICIES",
                    "severity": "HIGH",
                    "detail": "two policies cover the asof instant",
                    "label": "overlapping policies",
                }
            ],
        }
        return doc

    html = _client(trace).get(f"/trace/{FIXTURE_OVERLAPPING_POLICIES}").text
    assert "OVERLAPPING_POLICIES" in html
    assert "overlapping policies" in html
    assert "SYNCO" in html
    assert "QORIN" in html
    assert "chip--status" in html


def test_trace_of_a_plate_has_a_trail_back_to_its_vehicle_and_a_step_bar() -> None:
    html = _client(lambda _q, _v: _q1_doc()).get(f"/trace/{FIXTURE_CLEAN_INSURED}").text
    assert (
        f'<a class="crumbs__link" href="/vehicle/{FIXTURE_CLEAN_INSURED}">Vehicle 360</a>'
        in html
    )
    assert '<span class="crumbs__current" aria-current="page">Federation trace</span>' in html
    assert "data-jumpbar" in html

"""Vehicle 360 (`SETU-0040`, `§19.2`, `§14.2`, `§13.3`, `§15`).

The primary screen: six verdicts, six panels, keyboard provenance, contested
candidates kept visible, and a source that did not answer never rendered as a
source that answered nothing.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from gui.app import MediatorUnreachable, create_app
from sources.generator import (
    FIXTURE_CANCELLED_ONLY,
    FIXTURE_CLEAN_INSURED,
    FIXTURE_EXPIRED_LT_30,
    FIXTURE_NEVER_INSURED,
    FIXTURE_OVERLAPPING_POLICIES,
    FIXTURE_STOLEN_UNRECOVERED,
)

GUI = Path(__file__).resolve().parents[2] / "src" / "gui"
STATIC = GUI / "static"
TEMPLATES = GUI / "templates"
HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")


def _env(
    value: object,
    *,
    source_id: str = "rto",
    source_relation: str = "registration",
    source_attribute: str = "make",
    mapping_rule_id: str = "MR-004",
    contested: bool = False,
    alternatives: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "value": value,
        "source_id": source_id,
        "source_relation": source_relation,
        "source_attribute": source_attribute,
        "mapping_rule_id": mapping_rule_id,
        "correspondence_id": (
            f"{source_id}.{source_relation}.{source_attribute}->global"
        ),
        "retrieved_at": "2026-09-04T12:00:00",
        "transform_chain": [
            {
                "op": "identity",
                "detail": "",
                "input": "" if value is None else str(value),
                "output": "" if value is None else str(value),
            }
        ],
        "contested": contested,
        "alternatives": alternatives or [],
    }


def _sources(
    *,
    rto: str = "answered",
    insurance: str = "answered",
    theft: str = "empty",
    anpr: str = "answered",
    morth: str = "no-response",
) -> list[dict[str, Any]]:
    return [
        {"source_id": "anpr", "state": anpr, "latency_ms": 12},
        {"source_id": "insurance", "state": insurance, "latency_ms": 40},
        {"source_id": "rto", "state": rto, "latency_ms": 22},
        {"source_id": "theft", "state": theft, "latency_ms": 9},
        {"source_id": "morth", "state": morth, "latency_ms": None},
    ]


def _q1_clean() -> dict[str, Any]:
    return {
        "vrn": FIXTURE_CLEAN_INSURED,
        "vehicle": {
            "make": _env("MARUTI", mapping_rule_id="MR-004"),
            "model": _env("SWIFT", source_attribute="model", mapping_rule_id="MR-006"),
            "fuel": _env("PETROL", source_attribute="fuel", mapping_rule_id="MR-008"),
        },
        "owner": {
            "owner_name": _env(
                "SYNTHETIC OWNER",
                source_relation="owner",
                source_attribute="owner_full_name",
                mapping_rule_id="MR-016",
            ),
        },
        "legal": {
            "fitness_valid_upto": _env(
                "2027-03-01",
                source_relation="fitness",
                source_attribute="fitness_valid_upto",
                mapping_rule_id="MR-022",
            ),
        },
        "cover": _env(
            "ACTIVE",
            source_id="insurance",
            source_relation="policy",
            source_attribute="pol_status",
            mapping_rule_id="MR-011",
        ),
        "policies": [
            {
                "policy_no": _env(
                    "SYNIN20260000001",
                    source_id="insurance",
                    source_relation="policy",
                    source_attribute="policy_no",
                    mapping_rule_id="MR-010",
                ),
                "insurer_name": _env(
                    "Synthetic Insurer",
                    source_id="insurance",
                    source_relation="insurer",
                    source_attribute="insurer_name",
                    mapping_rule_id="MR-014",
                ),
                "cover_type": _env(
                    "COMPREHENSIVE",
                    source_id="insurance",
                    source_relation="policy",
                    source_attribute="cover_type",
                    mapping_rule_id="MR-015",
                ),
                "valid_from": _env(
                    "2026-01-01",
                    source_id="insurance",
                    source_relation="policy",
                    source_attribute="start_dt",
                    mapping_rule_id="MR-013",
                ),
                "valid_to": _env(
                    "2027-01-01",
                    source_id="insurance",
                    source_relation="policy",
                    source_attribute="end_dt",
                    mapping_rule_id="MR-012",
                ),
                "cover_status": _env(
                    "ACTIVE",
                    source_id="insurance",
                    source_relation="policy",
                    source_attribute="pol_status",
                    mapping_rule_id="MR-011",
                ),
            }
        ],
        "adverse": [],
        "sightings": [
            {
                "seen_at": _env(
                    "2026-08-01T10:00:00",
                    source_id="anpr",
                    source_relation="plate_reads",
                    source_attribute="captured_at",
                    mapping_rule_id="MR-002",
                ),
                "location": _env(
                    "Gate A",
                    source_id="anpr",
                    source_relation="cameras",
                    source_attribute="location_name",
                    mapping_rule_id="MR-003",
                ),
                "camera_id": _env(
                    "CAM-01",
                    source_id="anpr",
                    source_relation="plate_reads",
                    source_attribute="camera_id",
                    mapping_rule_id="MR-002",
                ),
                "body_type_seen": _env(
                    "LMV",
                    source_id="anpr",
                    source_relation="observed_vehicle",
                    source_attribute="body_type",
                    mapping_rule_id="MR-002",
                ),
            }
        ],
    }


def _banner(
    verdict: str,
    *,
    confidence: float = 0.94,
    completeness: float = 1.0,
    reason: str = "",
    resolution_hint: str = "",
    days_since_lapse: int | None = None,
    partial: bool = False,
    failed_sources: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "verdict": verdict,
        "confidence": confidence,
        "completeness": completeness,
        "reason": reason,
        "resolution_hint": resolution_hint,
        "days_since_lapse": days_since_lapse,
        "partial": partial,
        "partially_reconstructed": False,
        "action_blocked": False,
        "missing_required": list(failed_sources or []),
        "failed_sources": list(failed_sources or []),
        "asof": "2026-09-04",
    }


def _found(
    canonical: str,
    verdict: str,
    *,
    q1: dict[str, Any] | None = None,
    sources: list[dict[str, Any]] | None = None,
    banner: dict[str, Any] | None = None,
    extra_q1: dict[str, Any] | None = None,
) -> dict[str, Any]:
    held_q1 = dict(q1 if q1 is not None else _q1_clean())
    held_q1["vrn"] = canonical
    if extra_q1:
        held_q1.update(extra_q1)
    return {
        "canonical": canonical,
        "kind": "found",
        "identity_outcome": "RESOLVED",
        "verdict": verdict,
        "sources": sources if sources is not None else _sources(),
        "banner": banner if banner is not None else _banner(verdict),
        "q1": held_q1,
    }


def _client(lookup: Callable[[str], dict[str, Any]]) -> TestClient:
    return TestClient(create_app(lookup=lookup, require_login=False))


def _panel(html: str, name: str) -> str:
    marker = f'data-panel="{name}"'
    start = html.find(marker)
    assert start != -1, f"missing panel {name}"
    section = html.rfind("<section", 0, start)
    end = html.find("</section>", start)
    assert section != -1 and end != -1
    return html[section : end + len("</section>")]


def test_360_is_compact_density() -> None:
    html = _client(lambda c: _found(c, "INSURED")).get(
        f"/vehicle/{FIXTURE_CLEAN_INSURED}"
    ).text
    main = re.search(r"<main\b[^>]*>", html)
    assert main is not None
    assert 'data-density="compact"' in main.group(0)


def test_insured_banner_pairs_icon_with_the_word() -> None:
    html = _client(lambda c: _found(c, "INSURED")).get(
        f"/vehicle/{FIXTURE_CLEAN_INSURED}"
    ).text
    assert f'>{FIXTURE_CLEAN_INSURED}<' in html or FIXTURE_CLEAN_INSURED in html
    assert 'data-status="insured"' in html
    assert "Insured" in html
    assert "<svg" in html
    assert "confidence" in html.lower()
    assert "0.94" in html
    assert "completeness" in html.lower()


def test_six_verdicts_render_distinct_status_and_words() -> None:
    cases = (
        (FIXTURE_CLEAN_INSURED, "INSURED", "insured", "Insured"),
        (FIXTURE_EXPIRED_LT_30, "EXPIRED", "expired", "Expired"),
        (FIXTURE_CANCELLED_ONLY, "NOT_COVERED", "not-covered", "Not covered"),
        (FIXTURE_NEVER_INSURED, "UNINSURED", "uninsured", "Uninsured"),
        (FIXTURE_STOLEN_UNRECOVERED, "STOLEN_OR_SCRAPPED", "stolen", "Stolen or scrapped"),
        (
            FIXTURE_CLEAN_INSURED,
            "INSUFFICIENT_EVIDENCE",
            "insufficient",
            "Insufficient evidence",
        ),
    )
    for plate, verdict, status, label in cases:
        banner = _banner(
            verdict,
            reason="theft did not answer (timeout)" if verdict == "INSUFFICIENT_EVIDENCE" else "",
            resolution_hint=(
                "restore theft and re-query"
                if verdict == "INSUFFICIENT_EVIDENCE"
                else ""
            ),
            days_since_lapse=12 if verdict == "EXPIRED" else None,
        )
        html = _client(lambda c, p=plate, v=verdict, b=banner: _found(p, v, banner=b)).get(
            f"/vehicle/{plate}"
        ).text
        assert f'data-status="{status}"' in html, verdict
        assert label in html, verdict
        assert "<svg" in html


def test_expired_and_not_covered_are_visibly_different_facts() -> None:
    expired = _client(
        lambda c: _found(
            FIXTURE_EXPIRED_LT_30,
            "EXPIRED",
            banner=_banner("EXPIRED", days_since_lapse=12),
        )
    ).get(f"/vehicle/{FIXTURE_EXPIRED_LT_30}").text
    cancelled = _client(
        lambda c: _found(FIXTURE_CANCELLED_ONLY, "NOT_COVERED")
    ).get(f"/vehicle/{FIXTURE_CANCELLED_ONLY}").text
    assert 'data-status="expired"' in expired
    assert "Expired" in expired
    assert "Cover ran out" in expired
    assert "12" in expired
    assert 'data-status="not-covered"' in cancelled
    assert "Not covered" in cancelled
    assert "Cover ran out" not in cancelled
    assert "cancelled" in cancelled.lower() or "not begun" in cancelled.lower()
    assert 'data-status="expired"' not in cancelled
    assert 'data-status="not-covered"' not in expired


def test_insufficient_evidence_names_the_reason_and_the_fix() -> None:
    html = _client(
        lambda c: _found(
            FIXTURE_CLEAN_INSURED,
            "INSUFFICIENT_EVIDENCE",
            sources=_sources(theft="no-response"),
            banner=_banner(
                "INSUFFICIENT_EVIDENCE",
                completeness=0.67,
                reason="theft did not answer (timeout)",
                resolution_hint=(
                "restore theft and re-query — an uninsured verdict without a "
                "theft check may penalise a victim (§14.4)"
            ),
                partial=True,
                failed_sources=["theft"],
            ),
        )
    ).get(f"/vehicle/{FIXTURE_CLEAN_INSURED}").text
    assert "Insufficient evidence" in html
    assert "theft did not answer" in html
    assert "restore theft" in html
    assert "confidence" in html.lower()
    assert "completeness" in html.lower()
    assert "§" not in html.split("<template", 1)[0]


def test_six_panels_are_present() -> None:
    html = _client(lambda c: _found(c, "INSURED")).get(
        f"/vehicle/{FIXTURE_CLEAN_INSURED}"
    ).text
    for name in ("identity", "owner", "insurance", "legal", "adverse", "sightings"):
        chunk = _panel(html, name)
        assert f'data-panel="{name}"' in chunk


def test_vehicle_verdict_has_definition_help_without_becoming_a_button() -> None:
    html = _client(lambda c: _found(c, "INSURED")).get(
        f"/vehicle/{FIXTURE_CLEAN_INSURED}"
    ).text
    banner = html[html.find('class="banner"') : html.find('data-role="source-strip"')]
    assert 'data-status="insured"' in banner
    assert 'aria-label="What does Insured mean?"' in banner
    assert "active policy covers the vehicle" in banner
    assert '<button class="chip chip--status"' not in banner


def test_vehicle_evidence_scores_have_plain_language_help() -> None:
    html = _client(lambda c: _found(c, "INSURED")).get(
        f"/vehicle/{FIXTURE_CLEAN_INSURED}"
    ).text
    banner = html[html.find('class="banner"') : html.find('data-role="source-strip"')]
    assert 'aria-label="What do confidence and completeness mean?"' in banner
    assert "Confidence measures how certain Setu is" in banner
    assert "share of required registries that answered" in banner


def test_unfamiliar_legal_terms_have_definition_help() -> None:
    q1 = _q1_clean()
    q1["legal"]["puc_valid_upto"] = _env(
        "2027-02-01",
        source_relation="fitness",
        source_attribute="puc_valid_upto",
        mapping_rule_id="MR-023",
    )
    q1["legal"]["hp_active"] = _env(
        True,
        source_relation="finance",
        source_attribute="hp_active",
        mapping_rule_id="MR-024",
    )
    html = _client(lambda c: _found(c, "INSURED", q1=q1)).get(
        f"/vehicle/{FIXTURE_CLEAN_INSURED}"
    ).text
    legal = _panel(html, "legal")
    assert 'aria-label="What does Hypothecation mean?"' in legal
    assert "lender&#39;s financial interest" in legal
    assert 'aria-label="What does PUC validity mean?"' in legal
    assert "Pollution Under Control certificate" in legal


def test_make_provenance_is_a_keyboard_target_naming_rto_and_mr004() -> None:
    html = _client(lambda c: _found(c, "INSURED")).get(
        f"/vehicle/{FIXTURE_CLEAN_INSURED}"
    ).text
    identity = _panel(html, "identity")
    assert "Make" in identity
    assert "MARUTI" in identity
    assert "<button" in identity
    assert "rto" in identity
    assert "registration" in identity
    assert "MR-004" in identity
    assert "min-height: var(--target-min)" in (STATIC / "shell.css").read_text(
        encoding="utf-8"
    )


def test_provenance_css_opens_on_focus_not_hover_only() -> None:
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert ":focus-within" in css
    assert ".prov" in css
    hover = css.find(".prov:hover")
    focus = css.find(".prov:focus-within")
    assert focus != -1
    assert hover != -1


def test_overlapping_policies_mark_cover_contested_and_list_both() -> None:
    alt_a = _env(
        "ACTIVE",
        source_id="insurance",
        source_relation="policy",
        source_attribute="pol_status",
        mapping_rule_id="MR-011",
    )
    alt_b = dict(alt_a)
    alt_b["value"] = "ACTIVE"
    q1 = _q1_clean()
    q1["cover"] = _env(
        "ACTIVE",
        source_id="insurance",
        source_relation="policy",
        source_attribute="pol_status",
        mapping_rule_id="MR-011",
        contested=True,
        alternatives=[alt_a, alt_b],
    )
    q1["policies"] = [
        {
            "policy_no": _env(
                "SYNCO20260000346",
                source_id="insurance",
                source_relation="policy",
                source_attribute="policy_no",
                mapping_rule_id="MR-010",
            ),
            "insurer_name": _env(
                "Synthetic Co",
                source_id="insurance",
                source_relation="insurer",
                source_attribute="insurer_name",
                mapping_rule_id="MR-014",
            ),
            "cover_type": _env(
                "COMPREHENSIVE",
                source_id="insurance",
                source_relation="policy",
                source_attribute="cover_type",
                mapping_rule_id="MR-015",
            ),
            "valid_from": _env(
                "2026-01-01",
                source_id="insurance",
                source_relation="policy",
                source_attribute="start_dt",
                mapping_rule_id="MR-013",
            ),
            "valid_to": _env(
                "2027-06-01",
                source_id="insurance",
                source_relation="policy",
                source_attribute="end_dt",
                mapping_rule_id="MR-012",
            ),
            "cover_status": _env(
                "ACTIVE",
                source_id="insurance",
                source_relation="policy",
                source_attribute="pol_status",
                mapping_rule_id="MR-011",
            ),
        },
        {
            "policy_no": _env(
                "QORIN20260000347",
                source_id="insurance",
                source_relation="policy",
                source_attribute="policy_no",
                mapping_rule_id="MR-010",
            ),
            "insurer_name": _env(
                "Qorin",
                source_id="insurance",
                source_relation="insurer",
                source_attribute="insurer_name",
                mapping_rule_id="MR-014",
            ),
            "cover_type": _env(
                "COMPREHENSIVE",
                source_id="insurance",
                source_relation="policy",
                source_attribute="cover_type",
                mapping_rule_id="MR-015",
            ),
            "valid_from": _env(
                "2026-02-01",
                source_id="insurance",
                source_relation="policy",
                source_attribute="start_dt",
                mapping_rule_id="MR-013",
            ),
            "valid_to": _env(
                "2026-12-01",
                source_id="insurance",
                source_relation="policy",
                source_attribute="end_dt",
                mapping_rule_id="MR-012",
            ),
            "cover_status": _env(
                "ACTIVE",
                source_id="insurance",
                source_relation="policy",
                source_attribute="pol_status",
                mapping_rule_id="MR-011",
            ),
        },
    ]
    html = _client(
        lambda c: _found(FIXTURE_OVERLAPPING_POLICIES, "INSURED", q1=q1)
    ).get(f"/vehicle/{FIXTURE_OVERLAPPING_POLICIES}").text
    insurance = _panel(html, "insurance")
    assert "contested" in insurance.lower()
    assert "SYNCO20260000346" in insurance
    assert "QORIN20260000347" in insurance
    assert "<summary" in insurance
    assert "is-contested" in insurance or "contested" in insurance


def test_table_cells_keep_keyboard_provenance_and_mapping_rules() -> None:
    html = _client(lambda c: _found(c, "INSURED")).get(
        f"/vehicle/{FIXTURE_CLEAN_INSURED}"
    ).text
    insurance = _panel(html, "insurance")
    assert "MR-010" in insurance
    assert "policy_no" in insurance
    assert 'role="tooltip"' in insurance
    assert "provenance" in insurance
    assert insurance.count('class="prov__btn"') >= 6
    sightings = _panel(html, "sightings")
    assert 'role="tooltip"' in sightings
    assert "Mapping rule" in sightings


def test_operator_values_are_humane_not_raw_enums_or_iso() -> None:
    html = _client(lambda c: _found(c, "INSURED")).get(
        f"/vehicle/{FIXTURE_CLEAN_INSURED}"
    ).text
    insurance = _panel(html, "insurance")
    assert "Comprehensive" in insurance
    assert "COMPREHENSIVE" not in insurance
    assert "Active" in insurance
    assert "2026-09-04 12:00 UTC" in insurance
    assert "2026-09-04T12:00:00" not in insurance
    sightings = _panel(html, "sightings")
    assert "2026-08-01 10:00 UTC" in sightings
    assert "2026-08-01T10:00:00" not in sightings
    assert "LMV" in sightings


def test_long_sighting_history_is_disclosed_without_dropping_evidence() -> None:
    q1 = _q1_clean()
    q1["sightings"] = [
        {
            "seen_at": _env(
                f"2026-08-{index + 1:02d}T10:00:00",
                source_id="anpr",
                source_relation="plate_reads",
                source_attribute="captured_at",
                mapping_rule_id="MR-002",
            ),
            "location": _env(
                f"Synthetic Gate {index}",
                source_id="anpr",
                source_relation="cameras",
                source_attribute="location_name",
                mapping_rule_id="MR-003",
            ),
            "camera_id": _env(
                f"CAM-{index:02d}",
                source_id="anpr",
                source_relation="plate_reads",
                source_attribute="camera_id",
                mapping_rule_id="MR-002",
            ),
            "body_type_seen": _env(
                "LMV",
                source_id="anpr",
                source_relation="observed_vehicle",
                source_attribute="body_type",
                mapping_rule_id="MR-002",
            ),
        }
        for index in range(9)
    ]
    html = _client(lambda c: _found(c, "INSURED", q1=q1)).get(
        f"/vehicle/{FIXTURE_CLEAN_INSURED}"
    ).text
    sightings = _panel(html, "sightings")
    summary_at = sightings.find("Show 4 more sightings")
    assert summary_at != -1
    initial = sightings[:summary_at]
    disclosed = sightings[summary_at:]
    assert "CAM-00" in initial
    assert "CAM-04" in initial
    assert "CAM-05" not in initial
    assert "CAM-05" in disclosed
    assert "CAM-08" in disclosed
    assert sightings.count("Mapping rule") == 36
    assert '<details class="table-more">' in sightings


def test_stopped_theft_is_unavailable_on_adverse_not_empty() -> None:
    html = _client(
        lambda c: _found(
            FIXTURE_CLEAN_INSURED,
            "INSUFFICIENT_EVIDENCE",
            sources=_sources(theft="no-response"),
            banner=_banner(
                "INSUFFICIENT_EVIDENCE",
                reason="theft did not answer (timeout)",
                resolution_hint="restore theft and re-query",
                partial=True,
                failed_sources=["theft"],
            ),
            extra_q1={"adverse": []},
        )
    ).get(f"/vehicle/{FIXTURE_CLEAN_INSURED}").text
    assert 'data-source-state="no-response"' in html
    assert "no response" in html
    adverse = _panel(html, "adverse")
    assert 'data-panel-state="unavailable"' in adverse
    assert "did not respond" in adverse
    assert "state-unavailable" in adverse
    assert "No theft or scrappage on record" not in adverse
    assert "state-empty" not in adverse
    theft_chip = html[html.find("theft") - 200 : html.find("theft") + 200]
    assert "no-response" in theft_chip or "no response" in html


def test_empty_insurance_is_not_unavailable() -> None:
    q1 = _q1_clean()
    q1["policies"] = []
    q1["cover"] = _env(
        None,
        source_id="insurance",
        source_relation="policy",
        source_attribute="pol_status",
        mapping_rule_id="MR-011",
    )
    html = _client(
        lambda c: _found(
            FIXTURE_NEVER_INSURED,
            "UNINSURED",
            q1=q1,
            sources=_sources(insurance="empty", theft="empty", anpr="empty"),
        )
    ).get(f"/vehicle/{FIXTURE_NEVER_INSURED}").text
    insurance = _panel(html, "insurance")
    assert 'data-panel-state="empty"' in insurance
    assert "No policies on record" in insurance
    assert "did not respond" not in insurance
    assert "state-unavailable" not in insurance


def test_source_strip_is_on_the_primary_screen() -> None:
    html = _client(lambda c: _found(c, "INSURED")).get(
        f"/vehicle/{FIXTURE_CLEAN_INSURED}"
    ).text
    assert 'data-role="source-strip"' in html
    for source_label in ("ANPR", "Insurance registry", "RTO", "Theft registry", "MoRTH"):
        assert source_label in html
    assert "answered, nothing found" in html or 'data-source-state="empty"' in html
    assert "no response" in html
    assert "ms" in html


def test_four_data_states_exist_on_the_360_page() -> None:
    html = _client(lambda c: _found(c, "INSURED")).get(
        f"/vehicle/{FIXTURE_CLEAN_INSURED}"
    ).text
    assert "state-loading" in html
    assert "state-empty" in html
    assert "state-unavailable" in html
    assert "state-error" in html
    page = (TEMPLATES / "vehicle.html").read_text(encoding="utf-8")
    assert "tpl-panel-loading" in page
    assert "tpl-panel-empty" in page
    assert "tpl-panel-unavailable" in page
    assert "tpl-panel-error" in page


def test_tables_scroll_inside_their_container_and_stack_below_768() -> None:
    html = _client(lambda c: _found(c, "INSURED")).get(
        f"/vehicle/{FIXTURE_CLEAN_INSURED}"
    ).text
    assert "tbl-wrap" in html
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert ".tbl-wrap" in css
    assert "overflow-x: auto" in css
    assert "max-width: 768px" in css
    assert "data-label" in html or "td::before" in css


def test_360_has_no_raw_hex_and_brand_is_not_text() -> None:
    offenders: list[str] = []
    for path in (
        TEMPLATES / "vehicle.html",
        TEMPLATES / "macros.html",
        STATIC / "shell.css",
        STATIC / "search.js",
    ):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if HEX.search(line):
                offenders.append(f"{path.name}:{lineno}:{line.strip()}")
    assert not offenders, "raw hex:\n  " + "\n  ".join(offenders)
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert "color: var(--brand)" not in css
    assert "outline: 2px solid var(--brand)" not in css


def test_search_found_links_to_the_360() -> None:
    def lookup(canonical: str) -> dict[str, Any]:
        return {
            "canonical": canonical,
            "kind": "found",
            "identity_outcome": "RESOLVED",
            "verdict": "INSURED",
            "sources": _sources(),
        }

    html = _client(lookup).get("/search", params={"q": "zz 0a aa 0001"}).text
    assert f"/vehicle/{FIXTURE_CLEAN_INSURED}" in html
    js = (STATIC / "search.js").read_text(encoding="utf-8")
    assert "/vehicle/" in js
    assert "location.assign" in js or "location.href" in js


def test_malformed_vehicle_path_is_format_not_not_found() -> None:
    html = _client(lambda _c: _found(FIXTURE_CLEAN_INSURED, "INSURED")).get(
        "/vehicle/NOTAPLATE"
    ).text
    assert "well-formed" in html.lower() or "looks like" in html.lower()
    assert "No registry knows" not in html
    assert "Insured" not in html


def test_mediator_outage_is_a_vehicle_unavailable_state() -> None:
    def boom(_canonical: str) -> dict[str, Any]:
        raise MediatorUnreachable("The mediator did not respond.")

    response = _client(boom).get(f"/vehicle/{FIXTURE_CLEAN_INSURED}")
    assert response.status_code == 502
    visible = response.text.split("<template")[0]
    assert "state-unavailable" in visible
    assert "state-error" not in visible
    assert "Setu" in visible


def test_skip_link_and_live_region_are_on_the_360() -> None:
    html = _client(lambda c: _found(c, "INSURED")).get(
        f"/vehicle/{FIXTURE_CLEAN_INSURED}"
    ).text
    assert "skip-link" in html
    assert "aria-live" in html
    assert 'href="#main-content"' in html


def test_trace_link_is_present() -> None:
    html = _client(lambda c: _found(c, "INSURED")).get(
        f"/vehicle/{FIXTURE_CLEAN_INSURED}"
    ).text
    assert "federation trace" in html.lower()
    assert f"/trace/{FIXTURE_CLEAN_INSURED}" in html


def test_vehicle_shows_a_trail_back_to_search_and_anchors_every_panel() -> None:
    html = _client(lambda c: _found(c, "INSURED")).get(
        f"/vehicle/{FIXTURE_CLEAN_INSURED}"
    ).text
    assert '<a class="crumbs__link" href="/search">Vehicle search</a>' in html
    assert '<span class="crumbs__current" aria-current="page">Vehicle 360</span>' in html
    # The trail replaces the eyebrow rather than repeating it.
    assert '<p class="eyebrow">Federation · Vehicle 360</p>' not in html
    assert "data-jumpbar" in html
    for name in ("identity", "owner", "insurance", "legal", "adverse", "sightings"):
        assert f'id="panel-{name}"' in html, name

"""Schema match review screen (`SETU-0042`, `§19.4`, `§8.3`, `UIUX.md` S4).

F36: source and target side by side with correspondence lines, three sub-scores,
constraint verdict, samples, and accept/reject/edit. The matcher already ran
(`SETU-0025`); this screen shows those recorded decisions. It does not score.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import gui.app as gui_app
from gui.app import MediatorUnreachable, create_app, http_match_action
from sources.generator import FIXTURE_CLEAN_INSURED

GUI = Path(__file__).resolve().parents[2] / "src" / "gui"
STATIC = GUI / "static"
TEMPLATES = GUI / "templates"
HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")

QueueFn = Callable[[], dict[str, Any]]
ActionFn = Callable[[str, dict[str, Any]], dict[str, Any]]
RunFn = Callable[[], dict[str, Any]]


def _pair(
    *,
    source_id: str,
    source_relation: str,
    source_attribute: str,
    global_relation: str = "Vehicle",
    global_attribute: str = "vrn",
    lsim: float = 0.88,
    ssim: float = 0.72,
    isim: float | None = 0.97,
    wsim: float = 0.91,
    state: str = "PROPOSED",
    matcher_verdict: str = "proposed",
    reasons: list[str] | None = None,
    samples: list[object] | None = None,
    actor: str | None = None,
    decided_at: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    return {
        "source_id": source_id,
        "source_relation": source_relation,
        "source_attribute": source_attribute,
        "global_relation": global_relation,
        "global_attribute": global_attribute,
        "lsim": lsim,
        "ssim": ssim,
        "isim": isim,
        "wsim": wsim,
        "matcher_verdict": matcher_verdict,
        "constraint_reasons": reasons or [],
        "source_samples": samples if samples is not None else [FIXTURE_CLEAN_INSURED],
        "state": state,
        "actor": actor,
        "decided_at": decided_at,
        "note": note,
    }


def _queue_doc(
    *,
    proposed: list[dict[str, Any]] | None = None,
    needs_review: list[dict[str, Any]] | None = None,
    rejected: list[dict[str, Any]] | None = None,
    accepted: list[dict[str, Any]] | None = None,
    precision: float | None = 1.0,
    recall: float | None = 0.667,
    probe: dict[str, Any] | None = None,
    include_shared: bool = True,
) -> dict[str, Any]:
    shared = [
        _pair(
            source_id="anpr",
            source_relation="plate_reads",
            source_attribute="plate_text",
            lsim=0.757,
            ssim=0.704,
            isim=0.845,
            wsim=0.777,
            samples=["ZZ 0A AA 0001"],
        ),
        _pair(
            source_id="insurance",
            source_relation="policy",
            source_attribute="vehicle_regn",
            lsim=1.0,
            ssim=0.815,
            isim=0.949,
            wsim=0.945,
            samples=["ZZ0AAA0001"],
        ),
        _pair(
            source_id="rto",
            source_relation="registration",
            source_attribute="registration_mark",
            lsim=0.861,
            ssim=0.768,
            isim=1.0,
            wsim=0.891,
            samples=["ZZ-0A-AA-0001"],
        ),
        _pair(
            source_id="theft",
            source_relation="theft_report",
            source_attribute="veh_reg_num",
            lsim=1.0,
            ssim=0.778,
            isim=1.0,
            wsim=0.956,
            samples=["zz0aaa0001"],
        ),
        _pair(
            source_id="morth",
            source_relation="enforcement_case",
            source_attribute="vehicle_id",
            lsim=0.694,
            ssim=0.682,
            isim=1.0,
            wsim=0.799,
            samples=["ZZ0AAA0001"],
        ),
    ]
    h13 = _pair(
        source_id="theft",
        source_relation="theft_report",
        source_attribute="recovery_status",
        global_relation="InsuranceCover",
        global_attribute="cover_status",
        lsim=0.80,
        ssim=0.55,
        isim=0.10,
        wsim=0.50,
        state="REJECTED",
        matcher_verdict="rejected",
        reasons=[
            "H13 false-friend blocklist: theft.recovery_status is not "
            "InsuranceCover.cover_status — three columns called status, "
            "none equivalent (C§9)"
        ],
        samples=["OPEN", "RECOVERED"],
    )
    review_row = _pair(
        source_id="rto",
        source_relation="registration",
        source_attribute="make",
        global_relation="Vehicle",
        global_attribute="make",
        lsim=1.0,
        ssim=0.70,
        isim=None,
        wsim=0.62,
        state="NEEDS_REVIEW",
        matcher_verdict="needs_review",
        samples=["MARUTI"],
    )
    if probe is None:
        probe = {
            "raw": 0.0,
            "normalized": 0.96,
            "gain": 0.96,
            "pairs": [],
        }
    return {
        "precision": precision,
        "recall": recall,
        "labelled": 60,
        "probe_set_delta": probe,
        "completeness": {
            "complete": False,
            "unmapped_count": 2,
            "relations": [],
        },
        "accepted_version": "abc",
        "diff": None,
        "weights": {
            "w_L": 0.45,
            "w_S": 0.20,
            "w_I": 0.35,
            "propose": 0.75,
            "reject": 0.45,
        },
        "h13_source_pairs": [
            {
                "left": "theft.theft_report.recovery_status",
                "right": "insurance.policy.pol_status",
                "left_short": "theft.recovery_status",
                "right_short": "insurance.pol_status",
                "reason": (
                    "H13 false-friend rule: three columns called status, "
                    "none equivalent (C§9)"
                ),
            }
        ],
        "proposed": shared if include_shared and proposed is None else (proposed or []),
        "needs_review": [review_row] if needs_review is None else needs_review,
        "rejected": [h13] if rejected is None else rejected,
        "accepted": accepted or [],
    }


def _client(
    queue: QueueFn | None = None,
    action: ActionFn | None = None,
    run: RunFn | None = None,
) -> TestClient:
    kwargs: dict[str, Any] = {}
    if queue is not None:
        kwargs["queue"] = queue
    if action is not None:
        kwargs["match_action"] = action
    if run is not None:
        kwargs["match_run"] = run
    kwargs["require_login"] = False
    return TestClient(create_app(**kwargs))


def test_review_renders_three_subscores_and_wsim() -> None:
    html = _client(lambda: _queue_doc()).get("/review").text
    assert "Lsim" in html
    assert "Ssim" in html
    assert "Isim" in html
    assert "Wsim" in html
    assert "0.777" in html or "0.78" in html
    assert "plate_text" in html
    assert "Vehicle.vrn" in html
    assert "data-density=\"compact\"" in html
    trust = html[html.find('id="review-metrics-h"') : html.find('class="review-run"')]
    assert "θ" not in trust
    assert "propose at" in trust
    assert "reject below" in trust


def test_review_explains_why_an_uncertain_pair_is_prioritized() -> None:
    document = _queue_doc()
    document["needs_review"][0]["review_priority"] = 0.812
    document["needs_review"][0]["priority_reasons"] = [
        "Can unblock Q1, Q2 through InsuranceCover.",
        "Signals disagree by 0.420; expert judgement is useful.",
    ]
    html = _client(lambda: document).get(
        "/review", params={"band": "needs-review"}
    ).text
    assert "Why review this next" in html
    assert "0.812" in html
    assert "Can unblock Q1, Q2" in html
    assert "expert judgement is useful" in html


def test_shared_key_group_has_lines_and_a_text_equivalent() -> None:
    html = _client(lambda: _queue_doc()).get("/review").text
    assert "anpr.plate_reads.plate_text" in html
    assert "insurance.policy.vehicle_regn" in html
    assert "rto.registration.registration_mark" in html
    assert "theft.theft_report.veh_reg_num" in html
    assert "morth.enforcement_case.vehicle_id" in html
    assert 'aria-hidden="true"' in html
    assert "correspond" in html.lower() or "pairing" in html.lower()
    assert "<svg" in html


def test_look_alike_fields_appear_in_rejected_with_plain_reasons() -> None:
    html = _client(lambda: _queue_doc()).get("/review", params={"band": "rejected"}).text
    assert "theft.recovery_status" in html
    assert "insurance.pol_status" in html
    assert "↔" in html
    assert "H13" not in html
    assert "§" not in html
    assert "similar names but represent different things" in html
    rejected_at = html.find('id="rejected"')
    assert rejected_at != -1
    rejected = html[rejected_at:]
    assert "theft.recovery_status" in rejected
    assert "blocked look-alike" in rejected.lower()


def test_precision_recall_and_standardization_gain_are_above_the_queue() -> None:
    html = _client(lambda: _queue_doc()).get("/review").text
    head = html.split('id="proposed"')[0]
    assert "precision" in head.lower()
    assert "recall" in head.lower()
    assert "1.000" in head or "1.00" in head or "1.0" in head
    assert "0.667" in head or "0.67" in head
    assert "0.96" in head
    assert "standardization gain" in head.lower()


def test_matcher_jargon_has_one_plain_language_definition_card() -> None:
    html = _client(lambda: _queue_doc()).get("/review").text
    trust = html[html.find('id="review-metrics-h"') : html.find('class="review-run"')]
    assert 'aria-label="What do Matcher scores mean?"' in trust
    assert "Precision is the share of proposed pairings that are correct" in trust
    assert "Lsim compares names" in trust
    assert "Wsim combines them" in trust


def test_unmeasured_metrics_are_omitted_not_zero() -> None:
    """`§14.2`: a matcher that has not run is not precision 0.0."""
    doc = _queue_doc(precision=None, recall=None, probe=None, include_shared=False)
    doc["probe_set_delta"] = None
    doc["proposed"] = []
    doc["needs_review"] = []
    doc["rejected"] = []
    html = _client(lambda: doc).get("/review").text
    assert "not measured" in html.lower() or "omitted" in html.lower()
    assert "precision 0.000" not in html
    assert "precision 0.00" not in html


def test_isim_none_is_omitted_not_zero() -> None:
    html = _client(lambda: _queue_doc()).get(
        "/review", params={"band": "needs-review"}
    ).text
    assert "make" in html
    row_at = html.find("rto.registration.make")
    assert row_at != -1
    chunk = html[row_at : row_at + 1200]
    assert "omitted" in chunk.lower() or "—" in chunk or "&mdash;" in chunk
    assert "Isim 0.000" not in chunk
    assert "isim\">0.000" not in chunk.lower()


def test_review_bands_are_separate_bounded_views() -> None:
    client = _client(lambda: _queue_doc())
    html = client.get("/review").text
    assert 'id="proposed"' in html
    assert 'id="needs-review"' not in html
    assert 'id="rejected"' not in html
    assert 'href="/review?band=proposed#proposed"' in html
    assert 'href="/review?band=needs-review#needs-review"' in html
    assert 'href="/review?band=rejected#rejected"' in html
    assert 'aria-current="page"' in html

    needs_review = client.get("/review", params={"band": "needs-review"}).text
    assert 'id="needs-review"' in needs_review
    assert 'id="proposed"' not in needs_review

    rejected = client.get("/review", params={"band": "rejected"}).text
    assert 'id="rejected"' in rejected
    assert 'id="proposed"' not in rejected


def test_section_nav_is_homogeneous_and_never_a_bare_fragment() -> None:
    """Every member of the band selector changes the URL the same way.

    The queue nav used to hold a fragment-only "Shared key" anchor beside four
    band links, so the address bar changed differently depending on which
    control was pressed and the anchor could never take the selected state the
    others took.
    """
    html = _client(lambda: _queue_doc()).get("/review").text
    start = html.find('<nav class="tabset"')
    assert start != -1
    nav = html[start : html.index("</nav>", start)]
    hrefs = re.findall(r'href="([^"]+)"', nav)
    assert len(hrefs) == 4
    assert all(href.startswith("/review?band=") for href in hrefs)
    assert nav.count('aria-current="page"') == 1
    # The shared-key figure is context for every band, so it sits above the
    # selector rather than pretending to be a fifth band.
    assert html.index('id="shared-key"') < start


def test_accept_and_reject_are_labelled_actions_not_colour_alone() -> None:
    html = _client(lambda: _queue_doc()).get("/review").text
    assert ">Accept<" in html or ">Accept</" in html or "Accept" in html
    assert "Reject" in html
    assert "Edit" in html
    assert "btn--danger" in html
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert "background: var(--accent)" in css
    review_css = css[css.find(".review") :] if ".review" in css else ""
    assert "background: var(--success)" not in review_css


def test_recorded_review_state_does_not_offer_the_same_transition_again() -> None:
    document = _queue_doc()
    accepted = {**document["proposed"].pop(0), "state": "ACCEPTED"}
    document["accepted"] = [accepted]
    client = _client(lambda: document)
    accepted = client.get("/review", params={"band": "accepted"}).text
    rejected = client.get("/review", params={"band": "rejected"}).text
    assert 'id="accepted"' in accepted
    assert 'id="rejected"' in rejected
    assert "Accept pairing" not in accepted
    assert "Reject pairing" in accepted
    assert "Reject pairing" not in rejected
    assert "Accept pairing" in rejected
    assert "Edit and accept" in accepted
    assert "Edit and accept" in rejected


def test_accept_persists_and_survives_a_matcher_re_run() -> None:
    held = _queue_doc()
    calls: list[tuple[str, dict[str, Any]]] = []

    def queue() -> dict[str, Any]:
        return held

    def action(verb: str, body: dict[str, Any]) -> dict[str, Any]:
        calls.append((verb, body))
        attr = str(body["source_attribute"])
        moved = next(
            item
            for item in list(held["proposed"])
            if item["source_attribute"] == attr
        )
        held["proposed"] = [item for item in held["proposed"] if item["source_attribute"] != attr]
        moved = {
            **moved,
            "state": "ACCEPTED" if verb == "accept" else "REJECTED",
            "actor": "operator",
        }
        bucket = "accepted" if verb == "accept" else "rejected"
        held[bucket] = [moved, *held[bucket]]
        return moved

    def run() -> dict[str, Any]:
        calls.append(("run", {}))
        return {"diff": {"preserved": ["kept"]}, "queue": held}

    client = _client(queue, action, run)
    response = client.post(
        "/review/accept",
        data={
            "source_id": "anpr",
            "source_relation": "plate_reads",
            "source_attribute": "plate_text",
            "global_relation": "Vehicle",
            "global_attribute": "vrn",
            "actor": "operator",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert calls and calls[0][0] == "accept"
    html = response.text
    assert "plate_text" in html
    accepted_at = html.find('id="accepted"')
    assert accepted_at != -1
    assert "plate_text" in html[accepted_at:]

    rerun = client.post("/review/run", follow_redirects=True)
    assert rerun.status_code == 200
    assert any(verb == "run" for verb, _ in calls)
    again = client.get("/review", params={"band": "accepted"}).text
    acc = again.find('id="accepted"')
    assert acc != -1
    assert "plate_text" in again[acc:]
    assert "operator" in again[acc:]


def test_stale_review_action_404_is_not_reported_as_an_outage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_client = httpx.Client

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "correspondence no longer exists"})

    monkeypatch.setattr(
        gui_app.httpx,
        "Client",
        lambda *args, **kwargs: real_client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(KeyError, match="no longer exists"):
        http_match_action("accept", {}, base_url="http://mediator.test")


def test_queue_is_keyboard_operable() -> None:
    html = _client(lambda: _queue_doc()).get("/review").text
    assert 'href="#main-content"' in html
    assert 'type="submit"' in html
    assert "onclick=" not in html.lower()
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert "outline: 2px solid var(--accent)" in css
    assert "var(--target-min)" in css
    # Band links keep the default Tab sequence bounded instead of crossing every row.
    assert 'href="/review?band=proposed#proposed"' in html
    assert 'href="/review?band=rejected#rejected"' in html


def test_large_review_bands_are_paginated_and_focus_opens_the_right_page() -> None:
    rows = [
        _pair(
            source_id="anpr",
            source_relation="plate_reads",
            source_attribute=f"field_{index:02d}",
        )
        for index in range(61)
    ]
    client = _client(lambda: _queue_doc(proposed=rows, include_shared=False))
    first = client.get("/review").text.split("<template")[0]
    assert "Showing 1-10 of 61" in first
    assert "field_00" in first
    assert "field_09" in first
    assert "field_10" not in first
    assert 'href="/review?band=proposed&amp;proposed_page=2#proposed"' in first

    second = client.get("/review", params={"proposed_page": "2"}).text.split(
        "<template"
    )[0]
    assert "Showing 11-20 of 61" in second
    assert "field_10" in second
    assert "field_00" not in second

    focused = client.get(
        "/review",
        params={"source": "anpr", "relation": "plate_reads", "attribute": "field_60"},
    ).text.split("<template")[0]
    assert "Showing 61-61 of 61" in focused
    assert "field_60" in focused
    assert 'data-focus="true"' in focused


def test_f36_grid_selector_is_balanced_and_declares_three_columns() -> None:
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert css.count("{") == css.count("}")
    start = css.index(".review-f36__grid {")
    rule = css[start : css.index("}", start)]
    assert "display: grid" in rule
    assert "grid-template-columns:" in rule


def test_focus_query_from_the_trace_highlights_the_correspondence() -> None:
    html = _client(lambda: _queue_doc()).get(
        "/review",
        params={
            "source": "rto",
            "relation": "registration",
            "attribute": "make",
            "global_relation": "Vehicle",
            "global_attribute": "make",
            "rule": "MR-004",
        },
    ).text
    assert "is-focus" in html or 'data-focus="true"' in html
    assert "MR-004" in html or "make" in html
    assert "getElementById" in html
    assert "scrollIntoView" in html
    assert 'tabindex="-1"' in html
    assert "el.focus({ preventScroll: true })" in html


def test_missing_shared_key_source_is_unavailable_not_empty() -> None:
    """A source that did not join the group is not a source with no samples."""
    doc = _queue_doc()
    doc["proposed"] = [
        item for item in doc["proposed"] if item["source_id"] != "morth"
    ]
    html = _client(lambda: doc).get("/review").text
    group = html[html.find("Vehicle.vrn") : html.find("Vehicle.vrn") + 4000]
    assert "morth" in group.lower()
    lowered = group.lower()
    assert "did not" in lowered or "no response" in lowered or "unavailable" in lowered
    assert "answered, nothing found" not in group


def test_empty_and_unavailable_are_different() -> None:
    empty = _queue_doc(include_shared=False, proposed=[], needs_review=[], rejected=[], accepted=[])
    empty["h13_source_pairs"] = []
    empty_html = _client(lambda: empty).get("/review").text.split("<template")[0]

    def boom() -> dict[str, Any]:
        raise MediatorUnreachable("The mediator did not respond with a match queue.")

    unavail = _client(boom).get("/review").text.split("<template")[0]
    assert (
        "state-empty" in empty_html
        or "No correspondence" in empty_html
        or "no pair" in empty_html.lower()
    )
    assert "did not respond" in unavail.lower()
    assert "Retry" in unavail
    assert "did not respond" not in empty_html.lower()
    assert "No policies on record" not in unavail


def test_error_and_loading_states_are_designed() -> None:
    html = _client(lambda: _queue_doc()).get("/review").text
    assert "tpl-review-loading" in html
    assert "tpl-review-empty" in html
    assert "tpl-review-unavailable" in html
    assert "tpl-review-error" in html


def test_the_queue_is_cards_that_reflow_rather_than_a_table_that_scrolls() -> None:
    """Ten columns fit no real screen.

    The queue used to be a ten-column table inside an `overflow-x` container, so
    the row scrolled sideways on every window narrower than about 1500px. Cards
    reflow instead, and the grid track is capped at the viewport so the grid
    cannot become the thing that scrolls.
    """
    html = _client(lambda: _queue_doc()).get("/review").text
    body = html.split("<template")[0]
    assert "<table" not in body
    assert "tbl-wrap" not in body
    assert 'class="rcards"' in body
    assert 'class="rcard' in body
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert ".rcards {" in css
    assert "minmax(min(var(--rcards-min), 100%), 1fr)" in css


def test_no_raw_hex_and_brand_is_not_on_text() -> None:
    offenders: list[str] = []
    for path in (TEMPLATES / "review.html", STATIC / "shell.css", STATIC / "review.js"):
        if not path.exists():
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if HEX.search(line):
                offenders.append(f"{path.name}:{lineno}:{line.strip()}")
    assert not offenders, "raw hex:\n  " + "\n  ".join(offenders)
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert "color: var(--brand)" not in css
    assert "outline: 2px solid var(--brand)" not in css


def test_review_is_in_the_primary_nav() -> None:
    html = _client(lambda: _queue_doc()).get("/review").text
    assert 'href="/review"' in html
    assert "aria-current=\"page\"" in html
    home = _client(lambda: _queue_doc()).get("/search").text
    assert 'href="/review"' in home

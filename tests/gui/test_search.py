"""Search screen (`SETU-0039`, `§19.1`, `§11.1`, `C§4.3`).

One field, five `§4.6` spellings, canonical form before dispatch. Not-found is
`H10` (the sources answered; none hold the plate). Malformed names the format.
A silent source is never rendered as an empty answer (`§14.2`).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from gui.app import MediatorUnreachable, _response_object, create_app
from gui.plate import canon_vrn, parse_plate
from sources.generator import FIXTURE_CLEAN_INSURED, Plate

APP_GUI = Path(__file__).resolve().parents[2] / "src" / "gui"
STATIC = APP_GUI / "static"
TEMPLATES = APP_GUI / "templates"

HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")

FIVE_SPELLINGS = (
    "dl 8c ab 1234",
    "DL 8C AB 1234",
    "DL8CAB1234",
    "DL-8C-AB-1234",
    "dl8cab1234",
)


def _found_payload(canonical: str = FIXTURE_CLEAN_INSURED) -> dict[str, Any]:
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


def _not_found_payload(canonical: str) -> dict[str, Any]:
    return {
        "canonical": canonical,
        "kind": "not_found",
        "identity_outcome": "UNRESOLVED",
        "verdict": None,
        "sources": [
            {"source_id": "anpr", "state": "empty", "latency_ms": 11},
            {"source_id": "insurance", "state": "empty", "latency_ms": 18},
            {"source_id": "rto", "state": "empty", "latency_ms": 15},
            {"source_id": "theft", "state": "empty", "latency_ms": 8},
            {"source_id": "morth", "state": "empty", "latency_ms": 7},
        ],
    }


def _unavailable_payload(canonical: str) -> dict[str, Any]:
    return {
        "canonical": canonical,
        "kind": "unavailable",
        "identity_outcome": "UNRESOLVED",
        "verdict": None,
        "sources": [
            {"source_id": "anpr", "state": "empty", "latency_ms": 10},
            {"source_id": "insurance", "state": "no-response", "latency_ms": None},
            {"source_id": "rto", "state": "empty", "latency_ms": 14},
            {"source_id": "theft", "state": "empty", "latency_ms": 8},
            {"source_id": "morth", "state": "pruned", "latency_ms": None},
        ],
    }


def _results(html: str) -> str:
    start = html.find('id="search-results"')
    assert start != -1
    chunk = html[start:]
    end = chunk.find("<template")
    return chunk if end == -1 else chunk[:end]


def _client(
    lookup: Callable[[str], dict[str, Any]] | None = None,
) -> TestClient:
    return TestClient(create_app(lookup=lookup, require_login=False))


def test_five_design_spellings_share_one_canonical() -> None:
    """`§4.6` / `§11.1`: five names, five spellings, one `canon_vrn`."""
    canons = {canon_vrn(item) for item in FIVE_SPELLINGS}
    assert canons == {"DL8CAB1234"}
    for item in FIVE_SPELLINGS:
        parsed = parse_plate(item)
        assert parsed.well_formed
        assert parsed.canonical == "DL8CAB1234"


def test_gui_canon_vrn_matches_the_mediator_copy() -> None:
    """The GUI cannot import the mediator; the algorithm still has to be `D-005`."""
    from mediator.normalize import canon_vrn as mediator_canon

    samples = (*FIVE_SPELLINGS, "zz 0a aa 0001", FIXTURE_CLEAN_INSURED, "NOTAPLATE")
    for sample in samples:
        assert canon_vrn(sample) == mediator_canon(sample)


def test_notaplate_is_malformed_not_well_formed() -> None:
    parsed = parse_plate("NOTAPLATE")
    assert parsed.canonical == "NOTAPLATE"
    assert not parsed.well_formed


@pytest.mark.parametrize("spelling", ["RJ14CV0002", "rj 14 cv 0002", "RJ-14-CV-0002"])
def test_numeric_rto_code_reaches_search_and_vehicle_lookup(spelling: str) -> None:
    seen: list[str] = []

    def lookup(canonical: str) -> dict[str, Any]:
        seen.append(canonical)
        return _found_payload(canonical)

    assert parse_plate(spelling).well_formed
    client = _client(lookup)
    for path, params in [
        ("/search", {"q": spelling}),
        ("/api/search", {"q": spelling}),
        (f"/vehicle/{spelling}", {}),
    ]:
        response = client.get(path, params=params)
        assert response.status_code == 200
        assert "RJ14CV0002" in response.text
    assert seen == ["RJ14CV0002"] * 3


@pytest.mark.parametrize("canonical", [
    "MH12A1234", "UP16ABC1234", "DL8CAB1234", "RJ14CV0002", "22BH1234AB",
    "22BH1234A", FIXTURE_CLEAN_INSURED,
])
def test_common_plate_shapes_reach_search_and_vehicle_lookup(canonical: str) -> None:
    seen: list[str] = []

    def lookup(plate: str) -> dict[str, Any]:
        seen.append(plate)
        return _found_payload(plate)

    assert parse_plate(canonical).well_formed
    client = _client(lookup)
    for path, params in [
        ("/search", {"q": canonical.lower()}),
        ("/api/search", {"q": canonical.lower()}),
        (f"/vehicle/{canonical}", {}),
    ]:
        response = client.get(path, params=params)
        assert response.status_code == 200
        assert canonical in response.text
    assert seen == [canonical] * 3


@pytest.mark.parametrize("district", ["1", "12"])
@pytest.mark.parametrize("series", ["A", "AB", "ABC"])
def test_all_state_district_and_series_lengths(district: str, series: str) -> None:
    assert parse_plate(f"MH{district}{series}1234").well_formed


@pytest.mark.parametrize("plate", [
    "NOTAPLATE", "MH123A1234", "MH12ABCD1234", "MH12A123", "MH12A12345",
    "22BH1234", "22BH1234ABC", "2BH1234AB", "222BH1234AB",
])
def test_plate_shapes_refuse_invalid_group_lengths(plate: str) -> None:
    assert not parse_plate(plate).well_formed


def test_five_fixture_spellings_resolve_to_the_same_vehicle() -> None:
    plate = Plate(FIXTURE_CLEAN_INSURED)
    seen: list[str] = []

    def lookup(canonical: str) -> dict[str, Any]:
        seen.append(canonical)
        return _found_payload(canonical)

    client = _client(lookup)
    spellings = (
        plate.spaced.lower(),
        plate.spaced,
        plate.hyphenated,
        plate.compact,
        plate.lower,
    )
    for spelling in spellings:
        html = client.get("/search", params={"q": spelling}).text
        shown = _results(html)
        assert FIXTURE_CLEAN_INSURED in html
        assert "state-found" in shown
        assert "Insured" in shown
        assert "state-not-found" not in shown
    assert seen == [FIXTURE_CLEAN_INSURED] * len(spellings)


def test_lowercase_spaced_design_example_shows_standard_plate_in_the_header() -> None:
    def lookup(canonical: str) -> dict[str, Any]:
        return _found_payload(canonical)

    html = _client(lookup).get("/search", params={"q": "dl 8c ab 1234"}).text
    header = html[html.find('id="search-canonical"') : html.find('id="search-canonical"') + 600]
    assert "DL8CAB1234" in header
    assert "Standard plate" in header
    assert "state-found" in _results(html)


def test_idle_search_offers_a_runnable_synthetic_fixture_without_internal_repetition() -> None:
    html = _client().get("/search").text
    visible = html.split("<template", 1)[0]
    assert 'placeholder="ZZ 0A AA 0001"' in visible
    assert "Try" in visible and "ZZ0AAA0001" in visible
    assert "Ready to search" in visible
    assert "No vehicle loaded" not in visible
    assert "Idle is not a failed registry" not in visible


def test_hyphenated_design_example_is_the_same_vehicle() -> None:
    def lookup(canonical: str) -> dict[str, Any]:
        return _found_payload(canonical)

    html = _client(lookup).get("/search", params={"q": "DL-8C-AB-1234"}).text
    shown = _results(html)
    assert "DL8CAB1234" in html
    assert "state-found" in shown
    assert "Insured" in shown


def test_malformed_names_the_format_and_does_not_say_not_found() -> None:
    html = _client(lambda _c: _found_payload()).get("/search", params={"q": "NOTAPLATE"}).text
    shown = _results(html)
    assert "state-error" in shown
    assert "not found" not in shown.lower()
    assert "No registry knows" not in shown
    assert "DL8CAB1234" in shown
    assert "MH12A1234" in shown and "UP16ABC1234" in shown
    assert "22BH1234AB" in shown
    assert "one or two digits" in shown and "one to three letters" in shown
    assert "state-found" not in shown
    assert "state-not-found" not in shown


def test_malformed_does_not_dispatch_to_the_mediator() -> None:
    def lookup(_canonical: str) -> dict[str, Any]:
        raise AssertionError("malformed plates must not be dispatched")

    response = _client(lookup).get("/search", params={"q": "NOTAPLATE"})
    assert response.status_code == 200
    api = _client(lookup).get("/api/search", params={"q": "NOTAPLATE"})
    assert api.status_code == 400
    body = api.json()
    assert body["kind"] == "malformed"
    assert "not found" not in body["message"].lower()


def test_not_found_is_h10_not_an_error() -> None:
    unknown = "ZZ9ZZZ9999"
    html = _client(lambda c: _not_found_payload(c)).get("/search", params={"q": unknown}).text
    shown = _results(html)
    assert "state-not-found" in shown
    assert "state-error" not in shown
    assert "No registry knows" in shown
    assert unknown in shown
    assert "expected format" not in shown.lower()
    assert "looks like" not in shown.lower()


def test_unavailable_is_not_not_found_and_not_empty_policies() -> None:
    html = _client(lambda c: _unavailable_payload(c)).get(
        "/search", params={"q": FIXTURE_CLEAN_INSURED}
    ).text
    shown = _results(html)
    assert "state-unavailable" in shown
    assert "did not respond" in shown
    assert "No registry knows" not in shown
    assert "No policies on record" not in shown
    assert 'data-source-state="no-response"' in html
    assert "no response" in html


def test_found_still_shows_a_silent_source_as_no_response_not_empty() -> None:
    """morth silence on a resolved vehicle is a chip, not 'no policies'."""
    html = _client(lambda c: _found_payload(c)).get(
        "/search", params={"q": FIXTURE_CLEAN_INSURED}
    ).text
    shown = _results(html)
    assert "state-found" in shown
    assert 'data-source-state="no-response"' in html
    assert 'data-source-state="empty"' in html
    assert "answered, nothing found" in html
    assert "no response" in html
    assert "No policies on record" not in shown


def test_idle_search_is_comfortable_density() -> None:
    html = _client().get("/search").text
    main = re.search(r"<main\b[^>]*>", html)
    assert main is not None
    assert "compact" not in main.group(0)
    assert 'id="plate"' in html
    assert 'class="btn"' in html
    assert "Search" in html


def test_search_button_is_accent_action_not_success_green() -> None:
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert ".btn {" in css
    assert "background: var(--accent)" in css
    assert "background: var(--success)" not in css
    home = (TEMPLATES / "home.html").read_text(encoding="utf-8")
    assert 'class="btn"' in home
    assert "btn--success" not in home
    assert "var(--success)" not in home


def test_loading_state_is_in_the_page_and_announced() -> None:
    html = _client().get("/search").text
    assert "tpl-loading" in html
    assert "aria-live" in html
    assert "Querying five registries" in html
    js = (STATIC / "search.js").read_text(encoding="utf-8")
    assert "aria-busy" in js or "aria-live" in html
    assert "Querying five registries" in js or "Querying five registries" in html


def test_ajax_search_replaces_stale_state_and_keeps_retry_query() -> None:
    html = _client().get("/search").text
    js = (STATIC / "search.js").read_text(encoding="utf-8")
    assert 'id="tpl-idle"' in html
    assert "stripExisting();\n    root.replaceChildren();" in js
    assert 'retry.href = "/search?q=" + encodeURIComponent(attemptedQuery || canon)' in js
    assert 'sourceTitle + " did not respond"' in js
    assert "clearCanonical();" in js


def test_search_js_well_formed_matches_the_server_pattern() -> None:
    """The browser checks first and never calls the server for a plate it rejects."""
    from gui.plate import WELL_FORMED

    js = (STATIC / "search.js").read_text(encoding="utf-8")
    match = re.search(r"var WELL_FORMED = /(.+?)/;", js)
    assert match is not None
    assert match.group(1) == WELL_FORMED.pattern
    for plate in (
        "MH12A1234", "UP16ABC1234", "DL8CAB1234", "RJ14CV0002", "22BH1234AB",
        "22BH1234A", FIXTURE_CLEAN_INSURED,
    ):
        assert re.fullmatch(match.group(1), plate), plate
    assert not re.fullmatch(match.group(1), "NOTAPLATE")


def test_search_js_paints_canonical_before_fetch() -> None:
    js = (STATIC / "search.js").read_text(encoding="utf-8")
    paint = js.find("search-canonical")
    fetch = js.find("fetch(")
    assert paint != -1
    assert fetch != -1
    assert paint < fetch
    assert "[^0-9a-z]" in js


def test_api_search_returns_the_injected_document() -> None:
    response = _client(lambda c: _found_payload(c)).get(
        "/api/search", params={"q": "zz 0a aa 0001"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["canonical"] == FIXTURE_CLEAN_INSURED
    assert body["kind"] == "found"
    assert body["verdict"] == "INSURED"


def test_mediator_outage_is_unavailable_not_an_invalid_request() -> None:
    def boom(_canonical: str) -> dict[str, Any]:
        raise MediatorUnreachable("The mediator did not respond.")

    client = _client(boom)
    html = _results(client.get("/search", params={"q": FIXTURE_CLEAN_INSURED}).text)
    assert "state-unavailable" in html
    assert "state-error" not in html
    api = client.get("/api/search", params={"q": FIXTURE_CLEAN_INSURED})
    assert api.status_code == 502
    assert api.json()["kind"] == "unavailable"


@pytest.mark.parametrize("content", [b"not-json", b"[]", b"null"])
def test_invalid_mediator_payload_is_a_guarded_boundary_error(content: bytes) -> None:
    response = httpx.Response(
        200,
        content=content,
        request=httpx.Request("GET", "http://mediator.test/lookup"),
    )
    with pytest.raises(MediatorUnreachable):
        _response_object(response, "The mediator lookup")


def test_search_page_has_no_raw_hex() -> None:
    offenders: list[str] = []
    for path in (TEMPLATES / "home.html", STATIC / "search.js", STATIC / "shell.css"):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if HEX.search(line):
                offenders.append(f"{path.name}:{lineno}:{line.strip()}")
    assert not offenders, "raw hex in search files:\n  " + "\n  ".join(offenders)


def test_search_targets_are_at_least_44px() -> None:
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert "min-height: var(--target-min)" in css
    tokens = (STATIC / "tokens.css").read_text(encoding="utf-8")
    assert "--target-min: 44px" in tokens


def test_mapping_review_is_visible_in_search_vehicle_and_api() -> None:
    message = "Mapping review incomplete. Approve Vehicle.make."
    client = _client(lambda canon: {
        "kind": "mapping_review", "canonical": canon, "message": message,
    })
    for url in ("/search?q=ZZ0AAA0001", "/vehicle/ZZ0AAA0001"):
        page = client.get(url)
        assert page.status_code == 409
        html = page.text
        assert message in html
        assert 'href="/review">Review mappings</a>' in html
        assert "Setu did not respond" not in html
    response = client.get("/api/search?q=ZZ0AAA0001")
    assert response.status_code == 409
    assert response.json()["kind"] == "mapping_review"
    assert response.json()["message"] == message

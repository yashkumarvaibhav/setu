"""SETU-0072: one operator console, organised around the evaluator's workflow.

These tests pin the rules that keep every screen honest after the overhaul: every
state pairs an SVG icon with a text label (never a bare glyph or colour alone), no
gradients, both input routes into Find vehicles stay visible, and the difference
between frozen benchmark evidence and today's live registry data is labelled on
the surface itself.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from gui.app import create_app
from gui.part_b import RegistryError

ROOT = Path(__file__).resolve().parents[2]
GUI = ROOT / "src" / "gui"
STATIC = GUI / "static"
TEMPLATES = GUI / "templates"

# A glyph pretending to be an icon: screen readers announce it as punctuation,
# it cannot take the state's tone, and it drifts from the SVG icon set.
GLYPHS = re.compile("[✓✕⚠ⓘ○]")


def _offline(_method: str, _path: str, _body: dict[str, Any] | None) -> dict[str, Any]:
    raise RegistryError("Registry service unavailable; reload to try again")


@pytest.fixture
def offline() -> TestClient:
    return TestClient(create_app(require_login=False, part_b_exchange=_offline))


def test_states_use_svg_icons_with_labels_never_bare_glyphs() -> None:
    offenders: list[str] = []
    for path in [*TEMPLATES.glob("*.html"), *STATIC.glob("*.js")]:
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if GLYPHS.search(line):
                offenders.append(f"{path.name}:{lineno}:{line.strip()[:80]}")
    assert not offenders, "glyph used as a status icon:\n  " + "\n  ".join(offenders)


def test_no_gradients_on_any_surface() -> None:
    for name in ("shell.css", "landing.css"):
        css = (STATIC / name).read_text(encoding="utf-8")
        assert "gradient(" not in css, name


def test_component_css_uses_tokens_for_radius_and_shadow() -> None:
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    for value in re.findall(r"border-radius:\s*([^;]+);", css):
        assert "var(--radius" in value or value.strip() in {"999px", "0", "50%"}, value
    for value in re.findall(r"box-shadow:\s*([^;]+);", css):
        assert "var(--" in value or value.strip() == "none", value
    for value in re.findall(r"font-family:\s*([^;]+);", css):
        assert value.strip().startswith("var(--font-"), value


def test_operator_notices_pair_an_svg_icon_with_text(offline: TestClient) -> None:
    """A registry that did not answer is 'unavailable' (warning), not a request error."""
    html = offline.get("/sources").text
    notice = re.search(
        r'<div class="notice" data-tone="warning" role="alert">(.*?)</div>', html, re.S
    )
    assert notice is not None, "registry outage is announced as an unavailable notice"
    assert '<svg class="notice__icon" aria-hidden="true"' in notice.group(1)
    assert "Registry service unavailable" in notice.group(1)
    assert "Unavailable" in notice.group(1)


def test_a_refused_request_is_an_error_not_an_outage() -> None:
    def refuse(_method: str, _path: str, _body: dict[str, Any] | None) -> dict[str, Any]:
        raise RegistryError("Select ANPR, RTO, insurance, theft or MoRTH", 400)

    html = TestClient(create_app(require_login=False, part_b_exchange=refuse)).get(
        "/sources"
    ).text
    assert '<div class="notice" data-tone="danger" role="alert">' in html
    assert "Request refused" in html


def test_find_vehicles_offers_four_inputs_and_labels_live_data(offline: TestClient) -> None:
    html = offline.get("/match").text
    tabs = re.findall(r'<button\b[^>]*role="tab"[^>]*>(.*?)</button>', html, re.S)
    labels = [re.sub(r"<[^>]+>", "", tab).strip() for tab in tabs]
    assert labels == ["Type plate", "Upload photo", "Camera", "Use ANPR image"]
    assert 'role="tablist"' in html and html.count('role="tabpanel"') == 4
    # Live capture and the device camera-app fallback both feed the same transient OCR.
    assert 'id="camera-start"' in html and 'id="camera-capture"' in html
    assert 'capture="environment"' in html
    assert "Current live data" in html
    # The shared context fields and the OCR workspace stay outside the tab panels so
    # switching input never hides evidence the operator already supplied.
    assert html.index('data-query-context') > html.rindex('role="tabpanel"')


def test_reserved_state_copies_match_the_generator() -> None:
    """The GUI cannot import the generator, so its copies are pinned here (§6.4, D-049)."""
    from gui.plate import RESERVED_STATE
    from sources.generator.catalog import RESERVED_STATE as GENERATED

    assert RESERVED_STATE == GENERATED
    js = (STATIC / "ocr.js").read_text(encoding="utf-8")
    match = re.search(r"var RESERVED_STATE = '([A-Z]+)';", js)
    assert match is not None and match.group(1) == RESERVED_STATE


# Drives ocr.js with one transient-photo OCR result and lists the links it offers.
OCR_LINK_PROBE = r"""
const fs = require('fs');
const nodes = new Map(), created = [];
function make(tag) {
  return {tag, dataset:{}, style:{}, value:'', hidden:false, children:[], events:{}, files:[],
    addEventListener(n, f) {this.events[n] = f}, appendChild(c) {this.children.push(c); return c},
    querySelectorAll() {return []}, querySelector() {return null}, replaceChildren() {},
    removeAttribute() {}, remove() {}};
}
function element(id) { if (!nodes.has(id)) nodes.set(id, make('div')); return nodes.get(id); }
global.window = {addEventListener() {}, dispatchEvent() {}, SetuState:{set() {}}};
global.document = {getElementById:element, querySelectorAll() {return []},
  querySelector(s) {return s === '[data-ocr]' ? element('root') : null},
  createElement(tag) {const e = make(tag); created.push(e); return e;}};
URL.createObjectURL = function () {return 'blob:probe'}; URL.revokeObjectURL = function () {};
const result = {state:'ok', elapsed_ms:1, calls:3, version:'plate-ocr-v1', truncations:[],
  width:100, height:50, manual_crop:false,
  origin:{kind:'transient upload', sha256:'ab'.repeat(32)},
  regions:[{id:'r1', method:'edges', box:[0, 0, 10, 5]}],
  hypotheses:JSON.parse(process.argv[2]).map(function (text, i) {
    return {id:'h' + i, region_id:'r1', text:text, confidence:80, variant_id:'lines-otsu-7'};
  })};
global.fetch = async function () {return {ok:true, json:async function () {return result}}};
eval(fs.readFileSync(process.argv[1], 'utf8'));
element('ocr-file').files = [{size:100}];
element('ocr-upload').events.click();
setTimeout(function () {
  console.log(JSON.stringify(created.filter(function (e) {return e.tag === 'a'})
    .map(function (a) {return {text:a.textContent, href:a.href}})));
}, 50);
"""


def test_only_reserved_block_readings_offer_a_new_anpr_read() -> None:
    """B§2.2: a reading of a real plate never becomes a link that carries it to a write."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node unavailable")
    readings = ["DL8CAB1234", "RJ14CV0002", "22BH1234AB", "ZZBH1234AB",
                "ZZBH1234A", "ZZBH", "ZZOABA006O"]
    out = subprocess.run(
        [node, "-e", OCR_LINK_PROBE, str(STATIC / "ocr.js"), json.dumps(readings)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    links = json.loads(out)
    assert [link["text"] for link in links] == ["Create ANPR read from ZZOABA006O"]
    query = parse_qs(urlsplit(links[0]["href"]).query)
    assert query["ocr_text"] == ["ZZOABA006O"]
    # The photo is never kept, so its hash is not carried towards the audited reason.
    assert not any("sha" in name for name in query) and "abab" not in links[0]["href"]


def test_anpr_deep_link_opens_the_anpr_input() -> None:
    def exchange(_method: str, path: str, _body: dict[str, Any] | None) -> dict[str, Any]:
        if path.startswith("/registry/anpr/images/"):
            return {"read_id": 7, "state": "legacy-unavailable", "reason": "No image recorded"}
        if path.startswith("/registry/anpr/records/plate_reads/"):
            return {"key": {"read_id": 7}, "values": {"plate_text": "ZZ0AAA0007"}}
        raise RegistryError("unexpected", 500)

    html = TestClient(create_app(require_login=False, part_b_exchange=exchange)).get(
        "/match", params={"read_id": "7"}
    ).text
    selected = re.search(r'<button\b[^>]*aria-selected="true"[^>]*>(.*?)</button>', html, re.S)
    assert selected is not None and "Use ANPR image" in selected.group(1)
    assert "Image unavailable" in html and "No image recorded" in html


def test_evidence_page_says_it_is_a_historical_benchmark() -> None:
    html = TestClient(create_app(require_login=False)).get("/match/evidence").text
    assert "Historical benchmark" in html
    assert "not current live data" in html


def test_noisy_records_page_keeps_the_workflow_position_visible(offline: TestClient) -> None:
    html = offline.get("/match/records").text
    assert "Step 2 of 5" in html
    assert "Current live data" in html

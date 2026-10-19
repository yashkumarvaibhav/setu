"""SETU-0069 `/cleanse` page: preview, add exception, check, publish — over mediator HTTP."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SHELL = ROOT / "src/gui/static/shell.css"
TEMPLATE = ROOT / "src/gui/templates/cleanse.html"


def token(page: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', page)[1]


def set_colour(api: Any, value: str) -> None:
    for row in api.state["rows"]["anpr"]["observed_vehicle"]:
        if row["read_id"] == 900060:
            row["colour_seen"] = value


def preview(gui: Any, **form: str) -> Any:
    page = gui.gui.get("/cleanse")
    data = {"csrf": token(page.text), "scope": "read", "read_id": "900060", **form}
    return gui.gui.post("/cleanse", data=data)


def exception_form(page: str, **override: str) -> dict[str, str]:
    data = {
        "csrf": token(page),
        "source": "anpr",
        "field": "colour",
        "read_id": "900060",
        "inputs_json": "[]",
        "label": "Partial colour confirmed by the RTO colour",
        "feature_0": "lookup.state",
        "op_0": "equals",
        "value_0": "partial",
        "feature_1": "witness.source",
        "op_1": "equals",
        "value_1": "rto",
        "feature_2": "witness.value",
        "op_2": "same_as",
        "other_2": "lookup.candidate",
        "feature_3": "",
        "action": "propose_witness",
        "rationale": "The RTO colour names the colour the recorded prefix names.",
    }
    data.update(override)
    return data


def test_page_renders_states_and_navigation(gui: Any) -> None:
    page = gui.gui.get("/cleanse")
    assert page.status_code == 200
    assert 'aria-label="Find vehicles" class="is-active" aria-current="page"' in page.text
    assert "Knowledge version 1" in page.text and "No preview yet" in page.text
    assert "Preview and rule publication leave source rows unchanged" in page.text
    assert "Preview corrections" in page.text and "state-loading" in page.text
    assert gui.gui.post("/cleanse", data={"scope": "all"}).status_code == 403
    gui.gui.cookies.clear()
    assert gui.gui.get("/cleanse", follow_redirects=False).status_code == 303


def test_blu_eval_flow_preview_add_check_publish_then_blue(gui: Any) -> None:
    set_colour(gui, "BLU_EVAL")
    first = preview(gui)
    assert first.status_code == 200
    assert "Unresolved anomaly" in first.text and "BLU_EVAL" in first.text
    assert "colour-R1" in first.text and "RTO registration" in first.text
    rule = gui.gui.post(
        "/cleanse/rule",
        data={"csrf": token(first.text), "source": "anpr", "field": "colour", "read_id": "900060"},
    )
    assert rule.status_code == 200, rule.text
    assert "Inference stopped at <strong>colour-R10</strong>" in rule.text
    assert "<strong>else</strong> child" in rule.text
    assert 'value="partial"' in rule.text  # the current lookup state is offered first
    added = gui.gui.post(
        "/cleanse/rule/draft", data=exception_form(rule.text), follow_redirects=False
    )
    assert added.status_code == 303, added.text
    draft_url = added.headers["location"]
    draft = gui.gui.get(draft_url)
    assert (
        "Not checked yet" in draft.text
        and "unresolved → <strong>proposed BLUE</strong>" in draft.text
    )
    assert re.search(
        r"<button type=\"submit\" class=\"btn\" disabled[^>]*>Publish rule", draft.text
    )
    checked = gui.gui.post(draft_url + "/check", data={"csrf": token(draft.text)})
    assert (
        checked.status_code == 200
        and "All 11 cornerstone cases keep their outcomes" in checked.text
    )
    published = gui.gui.post(draft_url + "/publish", data={"csrf": token(checked.text)})
    assert published.status_code == 200 and "Published knowledge version 2" in published.text
    after = preview(gui)
    assert (
        "Proposed correction" in after.text and "proposed <strong><code>BLUE</code>" in after.text
    )
    assert "Recorded <code>BLU_EVAL</code>" in after.text and "colour-R11" in after.text
    assert {m for m, _, _ in gui.state["methods"]} == {"GET"}


def test_regressing_rule_is_refused_on_check_and_publish(gui: Any) -> None:
    set_colour(gui, "BLU_EVAL")
    page = gui.gui.get("/cleanse")
    form = exception_form(
        page.text,
        label="Always trust RTO",
        feature_0="witness.value",
        op_0="is_present",
        feature_1="",
        feature_2="",
    )
    draft_url = gui.gui.post("/cleanse/rule/draft", data=form, follow_redirects=False).headers[
        "location"
    ]
    checked = gui.gui.post(draft_url + "/check", data={"csrf": token(page.text)})
    assert "Refused: 1 cornerstone case(s) regress" in checked.text and "regresses" in checked.text
    assert re.search(r"disabled[^>]*>Publish rule", checked.text)
    forced = gui.gui.post(draft_url + "/publish", data={"csrf": token(page.text)})
    assert forced.status_code == 409 and "did not pass" in forced.text
    assert "Knowledge version 1" in gui.gui.get("/cleanse").text


def test_menu_violations_and_unknown_records_are_shown_as_errors(gui: Any) -> None:
    set_colour(gui, "BLU_EVAL")
    page = gui.gui.get("/cleanse")
    bad = gui.gui.post(
        "/cleanse/rule/draft", data=exception_form(page.text, feature_0="truth.colour")
    )
    assert bad.status_code == 422 and "Exception refused: Not a menu rule" in bad.text
    missing = preview(gui, read_id="123")
    assert missing.status_code == 404 and "state-error" in missing.text


def test_source_unavailable_states(gui: Any) -> None:
    gui.state["down"].add("rto")
    page = preview(gui)
    assert page.status_code == 200 and "state-unavailable" in page.text
    assert "RTO no response" in page.text and "RTO no response" in page.text
    gui.state["down"] = {"anpr"}
    gone = preview(gui)
    assert gone.status_code == 404 and "ANPR no response" in gone.text


def test_whole_corpus_preview_lists_anomalies(gui: Any) -> None:
    page = preview(gui, scope="all")
    assert page.status_code == 200
    assert "Field-level outcome counts" in page.text and "Proposed correction" in page.text
    assert "GRAN TOURISMO" in page.text  # the nested GT exception on the cornerstone vehicle


def test_cleanse_styles_use_tokens_only() -> None:
    css = SHELL.read_text()
    block = css[css.index("/* SETU-0069 cleansing preview") :]
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", block)
    for value in re.findall(r"(?:color|background|border[a-z-]*):\s*([^;]+);", block):
        assert "var(--" in value or value.strip() in {"collapse", "none"}, value
    template = TEMPLATE.read_text()
    assert not re.search(r"#[0-9a-fA-F]{6}\b|style=", template)
    # Focus rings come from the shared token rule, which covers every control used here.
    tokens = (ROOT / "src/gui/static/tokens.css").read_text()
    assert ':where(a, button, [role="button"], input, select, textarea, summary' in tokens


def test_unavailable_audit_is_not_presented_as_answered_empty(gui: Any) -> None:
    page = gui.gui.get("/cleanse")
    gui.state["down"].add("anpr")
    from common.source_access import set_access

    set_access(gui.root, "anpr", "http://127.0.0.1:7101", "A" * 43)
    result = gui.gui.post(
        "/audit/anpr/1/undo",
        data={
            "csrf": token(page.text),
            "confirmed": "yes",
            "reason": "Synthetic source outage",
        },
    )
    assert result.status_code == 502
    assert "Write outcome unknown" in result.text
    assert "History not loaded" in result.text
    assert "No audit entries yet" not in result.text

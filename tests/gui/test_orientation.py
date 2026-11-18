"""Orientation: where am I, what is this for, where can I go next.

The overview page, the quick plate check in the rail, breadcrumbs on drill-down
pages and the "On this page" bar on long ones. None of it changes what a screen
reports; it changes how fast an operator can tell what the screen is and reach
the next one. The contract worth pinning: the overview works with every registry
down, every destination is reachable from it, a trail never links to itself, and
a jump bar never becomes the only way to a section.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from jinja2 import Environment, FileSystemLoader

from gui.app import create_app
from gui.part_b import RegistryError

GUI = Path(__file__).resolve().parents[2] / "src" / "gui"
STATIC = GUI / "static"
TEMPLATES = GUI / "templates"

# Every screen in the primary rail except the two that are about the system itself
# (matching evidence, demo controls). The overview lists the rest by the job they do.
OVERVIEW_DESTINATIONS = (
    "/search",
    "/context",
    "/trace",
    "/match",
    "/match/records",
    "/cleanse",
    "/data",
    "/audit",
    "/dashboard",
    "/review",
    "/sources",
    "/shell",
)


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(require_login=False))


@pytest.fixture
def macros() -> Environment:
    return Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=True)


def _offline(_method: str, _path: str, _body: dict | None) -> dict:
    raise RegistryError("Registry service unavailable; reload to try again")


# ── overview ────────────────────────────────────────────────────────────────


def test_overview_names_every_task_and_needs_no_registry(client: TestClient) -> None:
    """No mediator is running in this test: the page is static on purpose."""
    response = client.get("/home")
    assert response.status_code == 200
    html = response.text
    assert "<title>Overview — Setu</title>" in html
    assert "What would you like to do?" in html
    for href in OVERVIEW_DESTINATIONS:
        assert f'class="task-card" href="{href}"' in html, href


def test_overview_repair_workflow_is_an_ordered_list_of_five_steps(client: TestClient) -> None:
    html = client.get("/home").text
    group = html[html.index('id="tasks-repair"') : html.index('id="tasks-monitor"')]
    assert '<ol class="task-grid">' in group
    assert group.count("task-card__mark--step") == 5
    # The other task groups are not ordered.
    check = html[html.index('id="tasks-check"') : html.index('id="tasks-repair"')]
    assert '<ul class="task-grid">' in check


def test_overview_checks_a_plate_with_a_plain_get_to_search(client: TestClient) -> None:
    html = client.get("/home").text
    form = re.search(r'<form class="overview-check"[^>]*>', html)
    assert form is not None
    assert 'action="/search"' in form.group(0)
    assert 'method="get"' in form.group(0)
    assert 'aria-label="Check a vehicle"' in form.group(0)
    assert 'for="overview-plate"' in html
    assert 'name="q"' in html


def test_overview_explains_the_verdict_rule_in_plain_words(client: TestClient) -> None:
    """The one rule an operator must not get wrong: silence is not emptiness."""
    html = client.get("/home").text
    assert "Insufficient evidence" in html
    assert "never <em>Uninsured</em>" in html
    assert 'href="/shell"' in html


def test_overview_is_the_current_page_in_the_rail(client: TestClient) -> None:
    html = client.get("/home").text
    nav = html[html.index('<nav id="app-nav"') :]
    nav = nav[: nav.index("</nav>")]
    assert nav.count('aria-current="page"') == 1
    assert 'href="/home" class="rail__link is-active" aria-current="page"' in nav


def test_brand_in_the_operator_chrome_leads_to_the_overview(client: TestClient) -> None:
    assert re.search(r'<a class="nav-brand" href="/home">', client.get("/search").text)


def test_sign_in_with_no_destination_lands_on_the_overview(client: TestClient) -> None:
    html = client.get("/login").text
    assert '<input type="hidden" name="next" value="/home">' in html


# ── quick plate check ───────────────────────────────────────────────────────


@pytest.mark.parametrize("path", ["/home", "/search", "/trace", "/context", "/shell"])
def test_quick_plate_check_is_in_the_rail_of_every_operator_screen(
    client: TestClient, path: str
) -> None:
    html = client.get(path).text
    form = re.search(r'<form class="rail__lookup"[^>]*>', html)
    assert form is not None, path
    assert 'action="/search"' in form.group(0)
    assert 'method="get"' in form.group(0)
    assert 'role="search"' in form.group(0)
    # Two search landmarks on a page must be told apart.
    assert 'aria-label="Quick plate check"' in form.group(0)
    assert re.search(r'<label class="visually-hidden" for="rail-plate">', html)
    assert re.search(r'<input id="rail-plate" name="q" type="search"', html)


def test_quick_plate_check_sits_outside_the_primary_nav_list(client: TestClient) -> None:
    html = client.get("/home").text
    nav_at = html.index('<nav id="app-nav"')
    assert html.index('class="rail__lookup"') < nav_at


@pytest.mark.parametrize("path", ["/", "/login"])
def test_public_pages_have_no_quick_check(client: TestClient, path: str) -> None:
    assert "rail__lookup" not in client.get(path).text


def test_slash_shortcut_never_steals_typing() -> None:
    js = (STATIC / "navigation.js").read_text(encoding="utf-8")
    assert 'getElementById("rail-plate")' in js
    assert 'event.key !== "/"' in js
    # Typing a "/" into any field, or using a modifier, must not move focus.
    assert '"input, textarea, select, [contenteditable]"' in js
    assert "event.metaKey || event.ctrlKey || event.altKey" in js


# ── breadcrumbs and page head ───────────────────────────────────────────────


def test_trail_links_every_step_but_the_current_one(macros: Environment) -> None:
    html = macros.from_string(
        '{% from "macros.html" import breadcrumbs %}'
        '{{ breadcrumbs([("Vehicle search", "/search"), ("Vehicle 360", "")]) }}'
    ).render()
    assert 'aria-label="Breadcrumb"' in html
    assert '<a class="crumbs__link" href="/search">Vehicle search</a>' in html
    assert '<span class="crumbs__current" aria-current="page">Vehicle 360</span>' in html
    assert html.count("<a ") == 1


def test_trail_replaces_the_eyebrow_instead_of_repeating_it(macros: Environment) -> None:
    head = macros.from_string(
        '{% from "macros.html" import page_head %}'
        '{{ page_head("Federation · Vehicle 360", "ZZ0AAA0001",'
        ' crumbs=[("Up", "/up"), ("Here", "")]) }}'
    ).render()
    assert "crumbs__list" in head
    assert 'class="eyebrow"' not in head
    plain = macros.from_string(
        '{% from "macros.html" import page_head %}'
        '{{ page_head("Federation · Context", "Context") }}'
    ).render()
    assert '<p class="eyebrow">Federation · Context</p>' in plain
    assert "crumbs" not in plain


def test_trail_text_is_escaped(macros: Environment) -> None:
    html = macros.from_string(
        '{% from "macros.html" import breadcrumbs %}'
        '{{ breadcrumbs([("Up", "/up"), (label, "")]) }}'
    ).render(label="<script>alert(1)</script>")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


# ── "On this page" ──────────────────────────────────────────────────────────


def test_jump_bar_is_an_empty_hidden_slot_until_script_fills_it(macros: Environment) -> None:
    html = macros.from_string(
        '{% from "macros.html" import jumpbar_slot %}{{ jumpbar_slot("Jump to step") }}'
    ).render()
    assert "data-jumpbar" in html
    assert 'data-label="Jump to step"' in html
    assert " hidden>" in html
    assert 'aria-label="Sections on this page"' in html
    assert "<a " not in html


@pytest.mark.parametrize(
    "template",
    ["overview", "vehicle", "trace", "context", "review", "match_evidence"],
)
def test_long_screens_carry_a_jump_bar_slot(template: str) -> None:
    source = (TEMPLATES / f"{template}.html").read_text(encoding="utf-8")
    assert "jumpbar_slot(" in source, template


def test_jump_script_is_loaded_on_every_operator_screen(client: TestClient) -> None:
    assert re.search(r'src="/static/toc\.js\?v=[0-9a-f]{10}"', client.get("/home").text)


def test_jump_script_lists_only_real_sections() -> None:
    js = (STATIC / "toc.js").read_text(encoding="utf-8")
    # A state box (empty, unavailable, error, loading) is not a section.
    assert "[class^='state-']" in js
    assert 'closest("template")' in js
    # Hidden or collapsed headings are skipped, and a short page gets no bar.
    assert "getClientRects().length > 0" in js
    assert "MIN_SECTIONS = 3" in js
    # Headings without an id get a stable one, never an existing id.
    assert "document.getElementById(candidate)" in js


# ── titles ──────────────────────────────────────────────────────────────────


def test_audit_page_is_titled_for_what_it_is() -> None:
    client = TestClient(create_app(require_login=False, part_b_exchange=_offline))
    assert "<title>Audit &amp; Undo — Setu</title>" in client.get("/audit").text
    assert "<title>Cleanse — Setu</title>" in client.get("/cleanse").text


# ── workflow pager ──────────────────────────────────────────────────────────


def _pager(html: str) -> str:
    start = html.index('<nav class="step-pager"')
    return html[start : html.index("</nav>", start)]


@pytest.mark.parametrize(
    ("key", "previous", "following"),
    [
        ("match", None, "/match/records"),
        ("records", "/match", "/cleanse"),
        ("cleanse", "/match/records", "/data"),
        ("data", "/cleanse", "/audit"),
        ("audit", "/data", None),
    ],
)
def test_step_pager_points_at_the_neighbouring_steps(
    macros: Environment, key: str, previous: str | None, following: str | None
) -> None:
    html = macros.from_string(
        '{% from "macros.html" import step_pager %}{{ step_pager(key) }}'
    ).render(key=key)
    links = re.findall(r'<a class="[^"]*" href="([^"]+)" rel="(prev|next)"', html)
    assert {rel: href for href, rel in links} == {
        **({"prev": previous} if previous else {}),
        **({"next": following} if following else {}),
    }
    assert 'aria-label="Workflow steps"' in html
    # A pager is not a selected state: the rail already holds aria-current.
    assert "aria-current" not in html


@pytest.mark.parametrize(
    ("path", "previous", "following"),
    [
        ("/match", None, "/match/records"),
        ("/match/records", "/match", "/cleanse"),
        ("/cleanse", "/match/records", "/data"),
        ("/data", "/cleanse", "/audit"),
        ("/audit", "/data", None),
    ],
)
def test_every_workflow_screen_ends_with_its_pager(
    path: str, previous: str | None, following: str | None
) -> None:
    client = TestClient(create_app(require_login=False, part_b_exchange=_offline))
    pager = _pager(client.get(path).text)
    assert (f'href="{previous}" rel="prev"' in pager) == bool(previous), path
    assert (f'href="{following}" rel="next"' in pager) == bool(following), path


def test_sources_screen_is_not_a_workflow_step() -> None:
    client = TestClient(create_app(require_login=False, part_b_exchange=_offline))
    assert "step-pager" not in client.get("/sources").text


# ── sources ─────────────────────────────────────────────────────────────────


def _sources_exchange(method: str, path: str, _body: dict | None) -> dict:
    assert (method, path) == ("GET", "/registry/sources")
    return {
        "sources": [
            {"source_id": "anpr", "address": "10.0.0.5", "write_configured": True},
            {"source_id": "rto", "address": "", "write_configured": False},
        ]
    }


def test_sources_lead_with_what_each_registry_is_then_how_to_attach_one() -> None:
    client = TestClient(create_app(require_login=False, part_b_exchange=_sources_exchange))
    html = client.get("/sources").text
    assert html.index('id="registries-h"') < html.index('id="attach-h"')
    table = html[html.index('<table class="tbl" aria-label="Registries">') :]
    table = table[: table.index("</table>")]
    assert "State Traffic Police" in table
    assert "Camera plate reads and sightings" in table
    assert "SQLite · JSON" in table
    assert "10.0.0.5" in table
    assert "Unattached" in table
    # The wording other screens and tests rely on is unchanged.
    assert "Write access configured" in table
    assert "Read-only: no write key" in table
    # The attach form is still there, after the table.
    assert '<form method="post" action="/sources"' in html

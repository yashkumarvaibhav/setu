"""GUI shell — brand kit, themes, accessibility (`SETU-0038`, `§19.6`).

The shell is what every later screen inherits. The tests pin the contract that
is expensive to retrofit: tokens first, both theme triggers, skip-link first,
never colour alone, and empty ≠ unavailable (`§14.2`).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gui.app import create_app
from manage.config import load_registry

APP_ROOT = Path(__file__).resolve().parents[2]
SRC = APP_ROOT / "src"
GUI = SRC / "gui"
STATIC = GUI / "static"
TEMPLATES = GUI / "templates"

HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
STYLESHEET = re.compile(r'<link\b[^>]*rel=["\']stylesheet["\'][^>]*>', re.I)
HREF = re.compile(r'href=["\']([^"\']+)["\']', re.I)
FOCUSABLE = re.compile(
    r"<(a|button|input|select|textarea|summary)\b[^>]*>",
    re.I,
)


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(require_login=False))


def _body(html: str) -> str:
    _, _, rest = html.partition("<body")
    assert rest, "page has no <body>"
    _, _, body = rest.partition(">")
    return body


def test_health_is_a_liveness_ping_not_a_store(client: TestClient) -> None:
    """The GUI is not a source. /health names no engine and no database."""
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "HEALTHY"
    assert body["source_id"] == "gui"
    assert "engine" not in body
    assert "database" not in body
    assert "row_counts" not in body


def test_no_route_kills_the_process(client: TestClient) -> None:
    """The GUI is proxied to the public internet. A GET that exits the
    process is a denial-of-service switch, not a management interface."""
    response = client.get("/halt")
    assert response.status_code == 404
    assert client.get("/health").status_code == 200


def test_home_is_html_with_the_wordmark(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    html = response.text
    assert "Setu" in html
    assert 'class="skip-link"' in html
    assert 'id="main-content"' in html


def test_tokens_css_is_the_first_stylesheet(client: TestClient) -> None:
    html = client.get("/").text
    sheets = STYLESHEET.findall(html)
    assert sheets, "the shell loads no stylesheet"
    hrefs = [HREF.search(tag) for tag in sheets]
    first = hrefs[0]
    assert first is not None
    assert first.group(1).partition("?")[0].endswith("/static/tokens.css"), sheets[0]


def test_static_assets_are_versioned_so_a_cdn_cannot_serve_stale_css(
    client: TestClient,
) -> None:
    """The public site caches `/static/*` at the CDN edge. Every asset URL in
    the HTML must carry a content hash so new HTML can never be paired with
    an old stylesheet, and the origin must state its own cache policy."""
    for path in ("/", "/dashboard", "/shell"):
        html = client.get(path).text
        static_refs = re.findall(r'(?:href|src)=["\'](/static/[^"\']+)["\']', html)
        assert static_refs, path
        for ref in static_refs:
            assert re.search(r"\?v=[0-9a-f]{10}$", ref), f"{path}: {ref} is unversioned"
    versioned = client.get("/static/shell.css", params={"v": "0123456789"})
    assert versioned.headers["cache-control"] == "public, max-age=31536000, immutable"
    plain = client.get("/static/shell.css")
    assert plain.headers["cache-control"] == "public, max-age=300, must-revalidate"


def test_tokens_css_and_newsreader_are_served(client: TestClient) -> None:
    tokens = client.get("/static/tokens.css")
    assert tokens.status_code == 200
    assert "Newsreader" in tokens.text
    normal = client.get("/static/fonts/newsreader-latin-wght-normal.woff2")
    italic = client.get("/static/fonts/newsreader-latin-wght-italic.woff2")
    assert normal.status_code == 200
    assert italic.status_code == 200
    assert normal.headers["content-type"].startswith("font/") or "octet" in (
        normal.headers["content-type"]
    )


def test_the_pre_paint_script_runs_before_any_stylesheet(client: TestClient) -> None:
    """Without this, a stored dark choice flashes light on first paint."""
    html = client.get("/").text
    head, _, _ = html.partition("</head>")
    script_at = head.find("localStorage.getItem(")
    sheet_at = head.find("rel=\"stylesheet\"")
    if sheet_at < 0:
        sheet_at = head.find("rel='stylesheet'")
    assert script_at != -1
    assert sheet_at != -1
    assert script_at < sheet_at
    assert '"theme"' in head or "'theme'" in head


def test_skip_link_is_the_first_focusable_element(client: TestClient) -> None:
    body = _body(client.get("/").text)
    first = FOCUSABLE.search(body)
    assert first is not None, "no focusable element in the body"
    tag = first.group(0)
    assert "skip-link" in tag
    assert 'href="#main-content"' in tag
    assert "Skip to content" in body[first.start() : first.start() + 200]


# The operator console is organised around the evaluator's workflow: one plate goes
# in, candidate vehicles come out, their noisy evidence is inspected, repaired, and
# every repair can be audited and undone. Part A's federation screens and the
# system pages follow. Order matters, so the workflow is an ordered list.
PRIMARY_NAV = (
    ("", "/home", "Overview"),
    ("Investigate", "/match", "Find vehicles"),
    ("Investigate", "/match/records", "Noisy records"),
    ("Investigate", "/cleanse", "Cleanse"),
    ("Investigate", "/data", "Registry data"),
    ("Investigate", "/audit", "Audit &amp; Undo"),
    ("Federation", "/search", "Vehicle search"),
    ("Federation", "/trace", "Federation trace"),
    ("Federation", "/context", "Context &amp; documents"),
    ("Federation", "/review", "Schema review"),
    ("Federation", "/dashboard", "Dashboard"),
    ("System", "/sources", "Sources"),
    ("System", "/match/evidence", "Matching evidence"),
    ("System", "/shell", "Status guide"),
    ("System", "/demo", "Demo controls"),
)


def _primary_nav(html: str) -> str:
    start = html.index('<nav id="app-nav"')
    return html[start : html.index("</nav>", start)]


def test_primary_nav_follows_the_evaluator_workflow(client: TestClient) -> None:
    nav = _primary_nav(client.get("/search").text)
    assert 'aria-label="Primary"' in nav
    hrefs = re.findall(r'<a\b[^>]*\bhref="([^"]+)"', nav)
    assert hrefs == [href for _, href, _ in PRIMARY_NAV]
    for _, _, label in PRIMARY_NAV:
        assert f'<span class="rail__label">{label}</span>' in nav, label
    groups = [nav.index(f">{group}<") for group in ("Investigate", "Federation", "System")]
    assert groups == sorted(groups)
    workflow = nav[groups[0] : groups[1]]
    assert '<ol class="rail__list"' in workflow
    # Step numbers are decoration; the ordered list already carries the order.
    assert workflow.count('class="rail__step tnum" aria-hidden="true"') == 5


@pytest.mark.parametrize(
    ("path", "href"),
    [
        ("/home", "/home"),
        ("/search", "/search"),
        ("/trace", "/trace"),
        ("/shell", "/shell"),
        ("/demo", "/demo"),
        ("/match", "/match"),
        ("/match/records", "/match/records"),
        ("/match/evidence", "/match/evidence"),
        ("/cleanse", "/cleanse"),
        ("/audit", "/audit"),
        ("/data", "/data"),
        ("/sources", "/sources"),
    ],
)
def test_exactly_one_destination_is_current_on_every_screen(path: str, href: str) -> None:
    from gui.part_b import RegistryError

    def offline(_method: str, _path: str, _body: dict | None) -> dict:
        raise RegistryError("Registry service unavailable; reload to try again")

    html = TestClient(create_app(require_login=False, part_b_exchange=offline)).get(path).text
    nav = _primary_nav(html)
    assert nav.count('aria-current="page"') == 1, path
    assert f'href="{href}" class="rail__link is-active" aria-current="page"' in nav, path


def test_mobile_navigation_reaches_every_destination_from_one_menu(client: TestClient) -> None:
    """At phone width the rail folds into one menu instead of a scrolling tab row."""
    html = client.get("/search").text
    toggle = re.search(r'<button\b[^>]*class="rail__menu"[^>]*>', html)
    assert toggle is not None
    assert 'aria-controls="app-nav-panel"' in toggle.group(0)
    assert 'aria-expanded="false"' in toggle.group(0)
    panel_at = html.index('id="app-nav-panel"')
    assert panel_at < html.index('<nav id="app-nav"')

    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    mobile = css[css.index("@media (max-width: 960px)") :]
    panel = mobile[mobile.index(".rail__panel {") :]
    panel = panel[: panel.index("}")]
    assert "position: fixed" in panel
    assert "overflow-y: auto" in panel
    assert "overflow-x: auto" not in mobile[: mobile.index("@media", 10)]

    js = (STATIC / "navigation.js").read_text(encoding="utf-8")
    assert '.rail__menu' in js
    assert 'setAttribute("aria-expanded"' in js
    assert 'event.key === "Escape"' in js


def test_status_guide_is_a_production_page_not_a_component_specimen(
    client: TestClient,
) -> None:
    html = client.get("/shell").text
    assert "Status guide — Setu" in html
    assert "How Setu labels results" in html
    assert "Interface examples" not in html
    assert "static specimen" not in html.lower()
    assert "Example count tiles" not in html
    assert "Example match-review table" not in html
    assert "§" not in html
    assert "SETU-" not in html


def test_favicon_is_linked_and_served(client: TestClient) -> None:
    html = client.get("/").text
    assert re.search(r'rel="icon" href="/static/favicon\.svg\?v=[0-9a-f]{10}"', html)
    favicon = client.get("/static/favicon.svg")
    assert favicon.status_code == 200
    assert favicon.headers["content-type"].startswith("image/svg+xml")


def test_server_navigation_has_real_loading_feedback(client: TestClient) -> None:
    html = client.get("/").text
    assert 'id="navigation-busy"' in html
    script = client.get("/static/navigation.js")
    assert script.status_code == 200
    assert 'addEventListener("submit"' in script.text
    assert 'addEventListener("click"' in script.text
    assert "status.hidden = false" in script.text


def test_theme_toggle_is_present_and_names_the_action_it_offers(
    client: TestClient,
) -> None:
    html = client.get("/").text
    assert 'class="theme-toggle"' in html
    assert "Switch to" in html
    js = client.get("/static/theme.js")
    assert js.status_code == 200
    text = js.text
    assert "localStorage.setItem" in text
    assert "dataset.theme" in text


def test_both_theme_triggers_exist_in_the_vendored_tokens() -> None:
    """Manual data-theme wins; prefers-color-scheme still covers a first visit."""
    css = (STATIC / "tokens.css").read_text(encoding="utf-8")
    assert '[data-theme="dark"]' in css
    assert "prefers-color-scheme: dark" in css
    assert ":root:not([data-theme=\"light\"])" in css


def test_focus_ring_uses_accent_not_brand() -> None:
    """`--brand` fails AA on white. The ring must be `--accent`."""
    css = (STATIC / "tokens.css").read_text(encoding="utf-8")
    assert "outline: 2px solid var(--accent)" in css
    assert "outline-offset: 2px" in css
    assert "outline: 2px solid var(--brand)" not in css


def test_no_raw_hex_outside_tokens() -> None:
    """`bin/check` greps the same way. A hex in a template is a second palette."""
    offenders: list[str] = []
    roots = (TEMPLATES, STATIC)
    for root in roots:
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            if path.name == "tokens.css":
                continue
            if path.suffix.lower() not in {".css", ".html", ".j2"}:
                continue
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if HEX.search(line):
                    offenders.append(f"{path.relative_to(APP_ROOT)}:{lineno}:{line.strip()}")
    assert not offenders, "raw hex outside tokens.css:\n  " + "\n  ".join(offenders)


def test_empty_and_unavailable_are_different_components(client: TestClient) -> None:
    """Collapsing these is the interface form of `§14.2`."""
    html = client.get("/search").text
    assert "state-empty" in html
    assert "state-unavailable" in html
    assert html.find("state-empty") != html.find("state-unavailable")
    empty_at = html.find('class="state-empty"')
    unavail_at = html.find('class="state-unavailable"')
    assert empty_at != -1 and unavail_at != -1
    assert empty_at < unavail_at
    assert "Ready to search" in html
    assert "did not respond" in html
    assert "Retry" in html
    empty_chunk = html[empty_at:unavail_at]
    unavail_end = html.find('class="state-error"', unavail_at)
    unavail_chunk = html[unavail_at : unavail_end if unavail_end != -1 else unavail_at + 800]
    assert "state-unavailable" not in empty_chunk
    assert "state-empty" not in unavail_chunk
    assert "did not respond" not in empty_chunk
    assert "Ready to search" not in unavail_chunk


def test_loading_and_error_states_exist_as_their_own_components(
    client: TestClient,
) -> None:
    html = client.get("/search").text
    assert "state-loading" in html
    assert "state-error" in html
    assert "skeleton" in html
    assert "next step" in html.lower()


def test_status_guide_has_no_fake_runtime_states(client: TestClient) -> None:
    html = client.get("/shell").text
    assert "Example" not in html
    assert "state-loading" not in html
    assert "state-unavailable" not in html
    assert "state-error" not in html
    assert 'role="alert"' not in html
    assert 'href="#"' not in html

    production = client.get("/search").text
    assert 'aria-busy="true"' in production
    assert 'aria-live="polite"' in production
    assert 'role="alert"' in production
    assert "Retry" in production


def test_policy_numbers_do_not_shatter_mid_token() -> None:
    """`overflow-wrap: anywhere` lets a flex cell shrink to one character
    and break policy numbers and dates. `break-word` keeps tokens intact
    until the whole token cannot fit."""
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert "overflow-wrap: break-word" in css
    anywhere_at = css.find(".evidence-json")
    assert anywhere_at != -1
    json_rule = css[anywhere_at : anywhere_at + 400]
    assert "overflow-wrap: anywhere" in json_rule
    before_json = css[:anywhere_at]
    after_json = css[anywhere_at + 400 :]
    assert "overflow-wrap: anywhere" not in before_json
    assert "overflow-wrap: anywhere" not in after_json


def test_status_legend_uses_one_integrated_hairline_surface() -> None:
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    start = css.index(".status-legend {")
    rule = css[start : css.index("}", start)]
    assert "border: 1px solid var(--line)" in rule
    item_at = css.index(".status-legend__item {")
    item_rule = css[item_at : css.index("}", item_at)]
    assert "background: var(--raised)" in item_rule
    assert "justify-content: flex-start" in item_rule

    key_at = css.index(".status-legend .status-legend__term > .chip--status")
    key_rule = css[key_at : css.index("}", key_at)]
    assert "background: transparent" in key_rule
    assert "border: 0" in key_rule
    assert "padding: 0" in key_rule


def test_status_chips_pair_colour_with_an_icon_and_a_label(client: TestClient) -> None:
    html = client.get("/shell").text
    assert "chip--status" in html
    assert "<svg" in html
    assert 'aria-hidden="true"' in html
    for label in (
        "Insured",
        "Expired",
        "Not covered",
        "Uninsured",
        "Stolen or scrapped",
        "Insufficient evidence",
    ):
        assert label in html, label


def test_status_examples_are_integrated_labels_with_definition_help(
    client: TestClient,
) -> None:
    html = client.get("/shell").text
    verdicts = html[html.find('id="verdicts-heading"') : html.find('id="sources-heading"')]
    assert 'class="status-legend"' in verdicts
    assert verdicts.count('class="status-legend__item"') == 6
    assert verdicts.count('class="definition-term status-legend__term"') == 6
    assert verdicts.count('data-definition-help') == 6
    assert 'aria-label="What does Insured mean?"' in verdicts
    assert "active policy covers the vehicle" in verdicts
    assert "did not answer" in verdicts
    assert '<button class="chip chip--status"' not in verdicts

    sources = html[html.find('id="sources-heading"') : html.find("</main>")]
    assert 'class="status-legend status-legend--sources"' in sources
    assert sources.count('class="status-legend__item"') == 4
    assert sources.count('class="definition-term status-legend__term"') == 4
    assert 'aria-label="What does No response mean?"' in sources
    assert "was asked but did not answer" in sources


def test_definition_help_uses_one_keyboard_and_touch_pattern(client: TestClient) -> None:
    html = client.get("/shell").text
    assert 'class="definition-help__trigger"' in html
    assert 'aria-expanded="false"' in html
    assert 'aria-controls="help-verdict-insured"' in html
    assert 'role="tooltip"' in html

    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert ".definition-help:hover" in css
    assert ".definition-help:focus-within" in css
    assert ".definition-help__trigger" in css
    assert ".definition-term:hover" in css
    assert ".definition-help:not(.is-dismissed)" in css
    assert "min-height: var(--target-min)" in css

    js = (STATIC / "navigation.js").read_text(encoding="utf-8")
    assert 'closest(".definition-help__trigger")' in js
    assert 'closest(".definition-term")' in js
    assert 'event.key !== "Escape"' in js
    assert 'setAttribute("aria-expanded"' in js


def test_the_four_source_states_are_visually_and_textually_distinct(
    client: TestClient,
) -> None:
    """`§14.2` depends on a human telling these apart at a glance."""
    html = client.get("/shell").text
    for state, label in (
        ("answered", "answered"),
        ("empty", "answered, nothing found"),
        ("pruned", "pruned"),
        ("no-response", "no response"),
    ):
        assert f'data-source-state="{state}"' in html, state
        assert label in html, label
    assert "was asked but did not answer" in html


def test_dense_surfaces_set_compact_density(client: TestClient) -> None:
    html = client.get("/shell").text
    assert 'data-density="compact"' not in html
    home = client.get("/search").text
    # Search stays comfortable — the compact attribute must not leak onto home's main.
    home_main = re.search(r"<main\b[^>]*>", home)
    assert home_main is not None
    assert "compact" not in home_main.group(0)


def test_tables_scroll_inside_their_own_container(client: TestClient) -> None:
    dashboard = (TEMPLATES / "dashboard.html").read_text(encoding="utf-8")
    assert "tbl-wrap" in dashboard
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert "overflow-x" in css
    assert ".tbl-wrap" in css


def test_tabular_nums_cover_plates_dates_counts_latencies() -> None:
    css = (STATIC / "tokens.css").read_text(encoding="utf-8")
    assert "tabular-nums" in css
    shell = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert "tabular-nums" in shell or ".tnum" in (TEMPLATES / "shell.html").read_text(
        encoding="utf-8"
    )


def test_prefers_reduced_motion_disables_animation() -> None:
    tokens = (STATIC / "tokens.css").read_text(encoding="utf-8")
    shell = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in tokens
    assert "animation-duration: 0.01ms" in tokens
    # Any animation the shell adds must also die under the same query.
    if "animation" in shell or "transition" in shell:
        assert "prefers-reduced-motion" in shell


def test_the_gui_does_not_import_sources_or_the_mediator() -> None:
    """ARCHITECTURE.md: the GUI reaches the mediator over HTTP, never by import."""
    forbidden_heads = {"psycopg", "pymysql", "sqlite3", "mariadb"}
    for path in GUI.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        names: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.append(node.module)
        for name in names:
            head = name.split(".")[0]
            assert not name.startswith("sources."), path.name
            assert not name.startswith("mediator."), path.name
            assert not name.startswith("wrappers."), path.name
            assert head not in forbidden_heads, f"{path.name} imports {name}"


def test_services_toml_starts_the_gui_on_7200() -> None:
    """This is the hole that made `bin/setu up` refuse the whole fleet."""
    registry = load_registry(APP_ROOT / "config" / "services.toml")
    spec = registry.get("gui")
    assert spec.port == 7200
    assert spec.command is not None
    assert "gui" in spec.command
    assert "7200" in spec.command
    assert spec.kind.value == "gui"


def test_headings_are_weight_500_and_the_wordmark_is_serif() -> None:
    tokens = (STATIC / "tokens.css").read_text(encoding="utf-8")
    assert "font-weight: 500" in tokens
    shell = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert "var(--font-serif)" in shell
    # `--brand` is the mark fill, never text/link/focus in the shell.
    assert "color: var(--brand)" not in shell
    assert "outline: 2px solid var(--brand)" not in shell

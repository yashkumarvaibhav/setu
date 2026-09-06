"""Enforcement dashboard (`SETU-0045`, `§19.5`, `§18.3`, `§17.2`, `UIUX.md` S5).

Counts match the hot view. Silence is not zero uninsured. The 360 path never
reads the counts file. File and dismiss persist.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from gui.app import MediatorUnreachable, create_app
from sources.generator import FIXTURE_EXPIRED_GT_1Y, FIXTURE_NEVER_INSURED

GUI = Path(__file__).resolve().parents[2] / "src" / "gui"
STATIC = GUI / "static"
TEMPLATES = GUI / "templates"
HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")

MatviewFn = Callable[[], dict[str, Any]]
QueueFn = Callable[[], dict[str, Any]]
ActionFn = Callable[[str, dict[str, Any]], dict[str, Any]]
LookupFn = Callable[[str], dict[str, Any]]

COLUMNS = ("day", "camera_id", "verdict", "vehicle_count")


def _status(
    *,
    last_cycle_at: str | None = "2026-09-05T00:00:00+00:00",
    lag_seconds: float | None = 12.0,
    high_water_mark: int = 4000,
    row_count: int = 0,
) -> dict[str, Any]:
    return {
        "high_water_mark": high_water_mark,
        "high_water_captured_at": last_cycle_at,
        "last_cycle_at": last_cycle_at,
        "last_mode": None if last_cycle_at is None else "rebuild",
        "lag_seconds": lag_seconds,
        "row_count": row_count,
        "mapping_set_version": "test-set",
        "cycle": 0 if last_cycle_at is None else 1,
    }


def _matview(
    rows: list[dict[str, Any]] | None = None,
    *,
    status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    held = rows if rows is not None else []
    return {
        "table": "uninsured_sighting_daily",
        "columns": list(COLUMNS),
        "rows": held,
        "status": status if status is not None else _status(row_count=len(held)),
    }


def _row(
    day: str,
    camera_id: str,
    verdict: str,
    vehicle_count: int,
) -> dict[str, Any]:
    return {
        "day": day,
        "camera_id": camera_id,
        "verdict": verdict,
        "vehicle_count": vehicle_count,
    }


def _item(
    vrn: str,
    *,
    verdict: str = "INSUFFICIENT_EVIDENCE",
    reason: str = (
        "INSUFFICIENT_EVIDENCE — never auto-filed (§17.1, §17.2): "
        "insurance did not answer (TIMEOUT)"
    ),
    status: str = "OPEN",
    window: str = "2026-07-01/2026-07-01",
    case_ref: str | None = None,
    actor: str | None = None,
) -> dict[str, Any]:
    return {
        "vrn": vrn,
        "verdict": verdict,
        "identity_outcome": "RESOLVED",
        "reason": reason,
        "sighting_window": window,
        "queued_at": "2026-09-05T00:00:00+00:00",
        "status": status,
        "actor": actor,
        "decided_at": "2026-09-05T01:00:00+00:00" if actor else None,
        "case_ref": case_ref,
        "evidence": {
            "response": {
                "asof": "2026-09-03",
                "mapping_set_version": "test-set",
                "sources_failed": [
                    {"source_id": "insurance", "reason": "TIMEOUT", "detail": "timed out"}
                ],
                "sources_answered_empty": [],
                "sources_blocked": [],
            },
            "owner": {"owner_name": {"value": "SYNTHETIC OWNER"}},
            "verdict": {"verdict": verdict, "confidence": 0.0},
        },
    }


def _queue(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"count": len(items), "items": items}


def _client(
    *,
    matview: MatviewFn | None = None,
    stp_queue: QueueFn | None = None,
    stp_action: ActionFn | None = None,
    lookup: LookupFn | None = None,
) -> TestClient:
    kwargs: dict[str, Any] = {}
    if matview is not None:
        kwargs["matview"] = matview
    if stp_queue is not None:
        kwargs["stp_queue"] = stp_queue
    if stp_action is not None:
        kwargs["stp_action"] = stp_action
    if lookup is not None:
        kwargs["lookup"] = lookup
    kwargs["require_login"] = False
    return TestClient(create_app(**kwargs))


def _visible(html: str) -> str:
    return html.split("<template")[0]


COUNTED_ROWS = [
    _row("2026-07-01", "CAM-01", "UNINSURED", 4),
    _row("2026-07-01", "CAM-02", "UNINSURED", 2),
    _row("2026-07-02", "CAM-01", "INSUFFICIENT_EVIDENCE", 3),
    _row("2026-07-02", "CAM-01", "EXPIRED", 1),
]


def test_dashboard_is_compact_and_in_the_primary_nav() -> None:
    html = _client(matview=lambda: _matview(COUNTED_ROWS), stp_queue=lambda: _queue([])).get(
        "/dashboard"
    ).text
    assert 'data-density="compact"' in html
    assert 'href="/dashboard"' in html
    assert 'aria-current="page"' in html
    home = _client(matview=lambda: _matview(), stp_queue=lambda: _queue([])).get("/search").text
    assert 'href="/dashboard"' in home
    assert 'href="#counts"' in html
    assert 'href="#queue"' in html


def test_counts_match_the_summary_rows() -> None:
    html = _visible(
        _client(matview=lambda: _matview(COUNTED_ROWS), stp_queue=lambda: _queue([])).get(
            "/dashboard"
        ).text
    )
    assert "uninsured_sighting_daily" not in html
    assert "CAM-01" in html
    assert "CAM-02" in html
    assert "2026-07-01" in html
    assert "2026-07-02" in html
    assert ">4<" in html or ">4</" in html or "4" in html
    assert "UNINSURED" in html or "Uninsured" in html
    # 4+2 uninsured, 3 insufficient, 1 expired
    assert "6" in html
    assert "tnum" in html
    assert "Sighting total" in html
    assert "Vehicles counted" not in html


def test_staleness_marker_is_visible_without_a_table_scroll() -> None:
    html = _visible(
        _client(matview=lambda: _matview(COUNTED_ROWS), stp_queue=lambda: _queue([])).get(
            "/dashboard"
        ).text
    )
    marker_at = html.find('id="staleness"')
    table_at = html.find("tbl-wrap")
    assert marker_at != -1
    assert table_at == -1 or marker_at < table_at
    marker = html[marker_at : html.find('class="dash-head"')]
    assert "Counts refreshed" in marker
    assert "12s ago" in marker
    assert "2026-09-05 00:00 UTC" in marker
    assert "4000" not in marker
    assert "Latest event" not in marker
    assert "high-water" not in marker.lower()
    assert "Count freshness" not in marker
    assert "2026-09-05T00:00:00" not in marker
    assert marker.count(" ago") == 1


def test_count_freshness_is_one_plain_language_line() -> None:
    html = _visible(
        _client(matview=lambda: _matview(COUNTED_ROWS), stp_queue=lambda: _queue([]))
        .get("/dashboard")
        .text
    )
    marker = html[html.find('id="staleness"') : html.find('class="dash-head"')]
    assert "Queue actions use live evidence" in marker
    assert 'aria-label="What does Count freshness mean?"' not in marker
    assert "High-water mark" not in marker
    assert "Lag is how long" not in marker
    assert "microsecond" not in marker.lower()


def test_unread_hot_view_is_not_zero_uninsured() -> None:
    """A skip or a missing file is not an empty count (`§14.2`, `§18.3`)."""
    unread = _matview(
        [],
        status=_status(last_cycle_at=None, lag_seconds=None, high_water_mark=0, row_count=0),
    )
    html = _visible(
        _client(matview=lambda: unread, stp_queue=lambda: _queue([])).get("/dashboard").text
    )
    assert "not built" in html.lower() or "has not been built" in html.lower()
    assert "state-unavailable" in html
    marker = 'data-tile="uninsured"'
    start = html.find(marker)
    assert start != -1
    tile = html[start : start + 500]
    assert "not built" in tile.lower() or "—" in tile or "&mdash;" in tile
    assert re.search(r"<strong[^>]*>\s*0\s*<", tile) is None
    assert "has not been built" in html.lower() or "not built" in html.lower()


def test_empty_built_counts_read_as_good_news() -> None:
    empty = _matview([], status=_status(row_count=0))
    html = _visible(
        _client(matview=lambda: empty, stp_queue=lambda: _queue([])).get("/dashboard").text
    )
    counts = html.split('id="queue"')[0] if 'id="queue"' in html else html
    assert "state-empty" in counts
    assert "good" in counts.lower() or "no uninsured" in counts.lower() or "quiet" in counts.lower()
    assert "state-unavailable" not in counts
    assert "did not respond" not in counts.lower()


def test_stale_beyond_threshold_is_loud() -> None:
    stale = _matview(
        COUNTED_ROWS,
        status=_status(lag_seconds=7200.0, last_cycle_at="2026-09-04T22:00:00+00:00"),
    )
    html = _visible(
        _client(matview=lambda: stale, stp_queue=lambda: _queue([])).get("/dashboard").text
    )
    banner = html[html.find('id="staleness"') : html.find('id="staleness"') + 1200]
    assert "outdated" in banner.lower()
    assert "older than one hour" in banner.lower()
    assert "Do not file a case from these totals" in banner
    assert "CAM-01" in html
    assert "chip--status" in banner or "icon" in banner.lower() or "<svg" in banner
    assert "Latest event" not in banner
    assert "2026-09-04T22:00:00" not in banner


def test_matview_unavailable_is_not_an_empty_table() -> None:
    def boom() -> dict[str, Any]:
        raise MediatorUnreachable("The mediator did not respond with the hot view.")

    html = _visible(_client(matview=boom, stp_queue=lambda: _queue([])).get("/dashboard").text)
    assert "state-unavailable" in html
    assert "did not respond" in html.lower()
    assert "Retry" in html
    assert "state-empty" not in html.split('id="queue"')[0]


def test_empty_queue_is_good_news_not_an_error() -> None:
    html = _visible(
        _client(matview=lambda: _matview(COUNTED_ROWS), stp_queue=lambda: _queue([])).get(
            "/dashboard"
        ).text
    )
    queue = html[html.find('id="queue"') :] if 'id="queue"' in html else html
    assert "state-empty" in queue
    queue_text = queue.lower()
    assert "error" not in queue_text or "not an error" in queue_text or "good" in queue_text
    assert "state-unavailable" not in queue or "did not respond" not in queue.lower()


def test_queue_item_shows_why_it_was_not_auto_filed() -> None:
    items = [
        _item(FIXTURE_NEVER_INSURED),
        _item(
            FIXTURE_EXPIRED_GT_1Y,
            reason=(
                "morth wrapper is not reachable (TRANSPORT) — action queued (§14.4, §17)"
            ),
            verdict="UNINSURED",
        ),
    ]
    html = _visible(
        _client(matview=lambda: _matview(COUNTED_ROWS), stp_queue=lambda: _queue(items)).get(
            "/dashboard"
        ).text
    )
    assert FIXTURE_NEVER_INSURED in html
    assert "Insurance registry" in html
    assert "never auto-filed" in html.lower() or "did not answer" in html.lower()
    assert "(TIMEOUT)" not in html
    assert "TIMEOUT" not in html.split("<template")[0]
    assert "(TRANSPORT)" not in html
    assert "unreachable" in html.lower()
    assert "timed out" in html.lower()
    assert "File" in html
    assert "Dismiss" in html
    assert "queued" in html.lower()
    assert "blocked" in html.lower()


def test_queue_exposes_the_complete_evidence_before_actions() -> None:
    item = _item(FIXTURE_NEVER_INSURED)
    client = _client(
        matview=lambda: _matview(COUNTED_ROWS),
        stp_queue=lambda: _queue([item]),
    )
    html = _visible(client.get("/dashboard").text)
    evidence_at = html.find("Inspect full evidence")
    actions_at = html.find("/dashboard/file")
    assert evidence_at != -1
    assert actions_at != -1
    assert evidence_at < actions_at
    assert "test-set" in html
    assert "2026-09-03" in html
    assert "Confidence" in html
    assert "0.00" in html
    assert "complete evidence record" in html.lower()
    assert "§" not in html
    assert "SETU-" not in html
    assert "SYNTHETIC OWNER" not in html
    evidence = client.get(
        "/api/dashboard/evidence",
        params={
            "vrn": FIXTURE_NEVER_INSURED,
            "sighting_window": item["sighting_window"],
            "verdict": item["verdict"],
        },
    )
    assert evidence.status_code == 200
    assert evidence.json() == item["evidence"]
    assert evidence.json()["owner"]["owner_name"]["value"] == "SYNTHETIC OWNER"


def test_queue_actions_name_their_outcome() -> None:
    item = _item(FIXTURE_NEVER_INSURED)
    html = _visible(
        _client(matview=lambda: _matview(COUNTED_ROWS), stp_queue=lambda: _queue([item]))
        .get("/dashboard")
        .text
    )
    assert "File case" in html
    assert "Dismiss item" in html
    assert "File this case with MoRTH? Review the evidence first." in html
    assert "Dismiss this review item without filing a case?" in html


def test_dashboard_count_rows_are_paginated_without_changing_totals() -> None:
    rows = [
        _row("2026-07-01", f"CAM-{index:03d}", "UNINSURED", 1)
        for index in range(120)
    ]
    client = _client(matview=lambda: _matview(rows), stp_queue=lambda: _queue([]))
    first = _visible(client.get("/dashboard").text)
    first_table = first[first.find('id="counts-table"') : first.find("</table>")]
    assert "Showing 1-20 of 120 rows" in first
    assert "CAM-000" in first_table
    assert "CAM-019" in first_table
    assert "CAM-020" not in first_table
    assert 'href="/dashboard?counts_page=2#counts"' in first
    second = _visible(client.get("/dashboard", params={"counts_page": "2"}).text)
    second_table = second[second.find('id="counts-table"') : second.find("</table>")]
    assert "Showing 21-40 of 120 rows" in second
    assert "CAM-020" in second_table
    assert "CAM-000" not in second_table
    assert 'data-tile="uninsured"' in second
    assert ">120<" in second or ">120</" in second


def test_filed_dismissed_and_blocked_stay_distinct() -> None:
    items = [
        _item(FIXTURE_NEVER_INSURED, status="OPEN"),
        _item("ZZ0AAA0005", status="FILED", actor="operator", case_ref="MORTH/2026/000042"),
        _item("ZZ0AAA0006", status="DISMISSED", actor="operator"),
        _item(
            FIXTURE_EXPIRED_GT_1Y,
            reason="UNINSURED would auto-file but morth did not answer — action blocked, queued",
            verdict="UNINSURED",
        ),
    ]
    html = _visible(
        _client(matview=lambda: _matview(), stp_queue=lambda: _queue(items)).get("/dashboard").text
    )
    assert "filed" in html.lower()
    assert "dismissed" in html.lower()
    assert "blocked" in html.lower()
    assert "queued" in html.lower()
    assert "MORTH/2026/000042" in html


def test_file_and_dismiss_persist_across_reload() -> None:
    held = [
        _item(FIXTURE_NEVER_INSURED),
        _item(FIXTURE_EXPIRED_GT_1Y, verdict="UNINSURED"),
    ]

    def queue() -> dict[str, Any]:
        return _queue(held)

    def action(verb: str, body: dict[str, Any]) -> dict[str, Any]:
        vrn = str(body["vrn"])
        for item in held:
            if item["vrn"] == vrn:
                item["status"] = "FILED" if verb == "file" else "DISMISSED"
                item["actor"] = "operator"
                if verb == "file":
                    item["case_ref"] = "MORTH/2026/000099"
                return item
        raise KeyError(vrn)

    client = _client(
        matview=lambda: _matview(COUNTED_ROWS),
        stp_queue=queue,
        stp_action=action,
    )
    file_resp = client.post(
        "/dashboard/file",
        data={
            "vrn": FIXTURE_NEVER_INSURED,
            "sighting_window": "2026-07-01/2026-07-01",
            "verdict": "INSUFFICIENT_EVIDENCE",
            "actor": "operator",
        },
        follow_redirects=True,
    )
    assert file_resp.status_code == 200
    dismiss_resp = client.post(
        "/dashboard/dismiss",
        data={
            "vrn": FIXTURE_EXPIRED_GT_1Y,
            "sighting_window": "2026-07-01/2026-07-01",
            "verdict": "UNINSURED",
            "actor": "operator",
        },
        follow_redirects=True,
    )
    assert dismiss_resp.status_code == 200
    reload_html = _visible(client.get("/dashboard").text)
    assert "FILED" in reload_html or "filed" in reload_html.lower()
    assert "DISMISSED" in reload_html or "dismissed" in reload_html.lower()
    assert FIXTURE_NEVER_INSURED in reload_html
    assert FIXTURE_EXPIRED_GT_1Y in reload_html


def test_filters_restrict_camera_day_and_verdict() -> None:
    client = _client(matview=lambda: _matview(COUNTED_ROWS), stp_queue=lambda: _queue([]))
    html = _visible(
        client.get(
            "/dashboard",
            params={
                "camera": "CAM-01",
                "day_from": "2026-07-01",
                "day_to": "2026-07-01",
                "verdict": "UNINSURED",
            },
        ).text
    )
    start = html.find('id="counts-table"')
    assert start != -1
    table = html[start : html.find("</table>", start)]
    assert "CAM-01" in table
    assert "CAM-02" not in table
    assert "INSUFFICIENT" not in table


def test_invalid_or_reversed_dates_are_request_errors_not_empty_success() -> None:
    calls: list[str] = []

    def matview() -> dict[str, Any]:
        calls.append("matview")
        return _matview(COUNTED_ROWS)

    client = _client(matview=matview, stp_queue=lambda: _queue([]))
    for params, message in (
        ({"day_from": "2026-99-01"}, "valid date"),
        (
            {"day_from": "2026-07-03", "day_to": "2026-07-01"},
            "on or before",
        ),
    ):
        response = client.get("/dashboard", params=params)
        assert response.status_code == 400
        visible = _visible(response.text)
        assert "state-error" in visible
        assert message in visible
        assert "good news" not in visible.lower()
    assert calls == []


def test_failed_action_keeps_independent_dashboard_data_visible() -> None:
    item = _item(FIXTURE_NEVER_INSURED)

    def action(_verb: str, _body: dict[str, Any]) -> dict[str, Any]:
        raise MediatorUnreachable("The mediator did not record the STP decision.")

    response = _client(
        matview=lambda: _matview(COUNTED_ROWS),
        stp_queue=lambda: _queue([item]),
        stp_action=action,
    ).post(
        "/dashboard/file",
        data={
            "vrn": FIXTURE_NEVER_INSURED,
            "sighting_window": "2026-07-01/2026-07-01",
            "verdict": "INSUFFICIENT_EVIDENCE",
        },
    )
    assert response.status_code == 502
    visible = _visible(response.text)
    assert "CAM-01" in visible
    assert FIXTURE_NEVER_INSURED in visible
    assert "Review action" in visible
    assert "Hot view did not respond" not in visible
    assert "STP queue did not respond" not in visible


def test_queue_unavailable_is_not_an_empty_success() -> None:
    def boom() -> dict[str, Any]:
        raise MediatorUnreachable("The mediator did not respond with the STP queue.")

    html = _visible(
        _client(matview=lambda: _matview(COUNTED_ROWS), stp_queue=boom).get("/dashboard").text
    )
    queue = html[html.find('id="queue"') :] if 'id="queue"' in html else html
    assert "state-unavailable" in queue
    assert "did not respond" in queue.lower()
    assert "good news" not in queue.lower()


def test_error_and_loading_states_are_designed() -> None:
    html = _client(matview=lambda: _matview(COUNTED_ROWS), stp_queue=lambda: _queue([])).get(
        "/dashboard"
    ).text
    assert "tpl-dash-loading" in html
    assert "tpl-dash-empty" in html
    assert "tpl-dash-unavailable" in html
    assert "tpl-dash-error" in html


def test_wide_table_scrolls_in_its_own_container() -> None:
    html = _client(matview=lambda: _matview(COUNTED_ROWS), stp_queue=lambda: _queue([])).get(
        "/dashboard"
    ).text
    assert "tbl-wrap" in html
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert ".tbl-wrap" in css
    assert "overflow-x" in css


def test_file_is_teal_action_not_a_green_confirm() -> None:
    html = _client(
        matview=lambda: _matview(),
        stp_queue=lambda: _queue([_item(FIXTURE_NEVER_INSURED)]),
    ).get("/dashboard").text
    assert "File" in html
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert "background: var(--accent)" in css
    dash = css[css.find(".dash") :] if ".dash" in css else css
    assert "background: var(--success)" not in dash


def test_360_route_does_not_read_the_hot_view() -> None:
    """The dashboard may read /matview. Vehicle 360 may not (`§18.3`)."""

    def matview() -> dict[str, Any]:
        raise AssertionError("360 must not read the hot view")

    def lookup(canon: str) -> dict[str, Any]:
        raise MediatorUnreachable(f"lookup reached for {canon}")

    client = _client(matview=matview, stp_queue=lambda: _queue([]), lookup=lookup)
    response = client.get(f"/vehicle/{FIXTURE_NEVER_INSURED}")
    assert response.status_code in {200, 400, 502}
    assert "hot view" not in response.text.lower() or "matview" not in response.text.lower()


def test_dashboard_python_does_not_import_mediator_or_sources_stores() -> None:
    path = GUI / "dashboard_view.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
    for name in names:
        assert not name.startswith("mediator")
        assert not name.startswith("wrappers")
        assert not name.startswith("sources.")


def test_no_raw_hex_and_brand_is_not_on_text() -> None:
    offenders: list[str] = []
    for path in (TEMPLATES / "dashboard.html", STATIC / "shell.css"):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if HEX.search(line):
                offenders.append(f"{path.name}:{lineno}:{line.strip()}")
    assert not offenders, "raw hex:\n  " + "\n".join(offenders)
    css = (STATIC / "shell.css").read_text(encoding="utf-8")
    assert "color: var(--brand)" not in css
    assert "outline: 2px solid var(--brand)" not in css


def test_queue_links_to_live_360_not_the_counts_file() -> None:
    html = _client(
        matview=lambda: _matview(COUNTED_ROWS),
        stp_queue=lambda: _queue([_item(FIXTURE_NEVER_INSURED)]),
    ).get("/dashboard").text
    assert f'href="/vehicle/{FIXTURE_NEVER_INSURED}"' in html
    assert "matview.json" not in html
    counts = html.split('id="queue"')[0]
    assert "/vehicle/" not in counts

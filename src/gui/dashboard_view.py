"""Enforcement dashboard context (`SETU-0045`, `§19.5`, `UIUX.md` S5).

The hot view is counts only. An unread file is not zero uninsured (`§14.2`).
The 360 view never reads this document (`§18.3`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlencode

from gui.search_view import VERDICT_CHIP

STALE_AFTER_SECONDS = 3600
COUNT_PAGE_SIZE = 20

QUEUE_STATUS_CHIP: dict[str, tuple[str, str]] = {
    "OPEN": ("advisory", "queued"),
    "BLOCKED": ("degraded", "blocked"),
    "FILED": ("healthy", "filed"),
    "DISMISSED": ("expired", "dismissed"),
}


def idle_dashboard_context() -> dict[str, Any]:
    return {
        "page": "dashboard",
        "title": "Enforcement dashboard — Setu",
        "notice": "",
        "action_kind": "",
        "action_message": "",
        "filters": {
            "camera": "",
            "day_from": "",
            "day_to": "",
            "verdict": "",
        },
        "cameras": [],
        "verdicts": [],
        "counts_kind": "idle",
        "queue_kind": "idle",
        "counts_message": "",
        "queue_message": "",
        "counts_unavailable_source": "Count summary",
        "queue_unavailable_source": "Review queue",
        "staleness": None,
        "tiles": [],
        "rows": [],
        "counts_pagination": _count_pagination({}, 1, 0),
        "open_items": [],
        "resolved_items": [],
        "row_total": 0,
        "uninsured_total": 0,
    }


def error_dashboard_context(message: str) -> dict[str, Any]:
    ctx = idle_dashboard_context()
    ctx.update({"counts_kind": "error", "counts_message": message})
    return ctx


def context_from_documents(
    matview: Mapping[str, Any] | None,
    queue: Mapping[str, Any] | None,
    *,
    filters: Mapping[str, str] | None = None,
    notice: str = "",
    matview_error: str | None = None,
    queue_error: str | None = None,
    action_kind: str = "",
    action_message: str = "",
    counts_page: object = 1,
) -> dict[str, Any]:
    ctx = idle_dashboard_context()
    held_filters = {
        "camera": (filters or {}).get("camera", "").strip(),
        "day_from": (filters or {}).get("day_from", "").strip(),
        "day_to": (filters or {}).get("day_to", "").strip(),
        "verdict": (filters or {}).get("verdict", "").strip(),
    }
    ctx["filters"] = held_filters
    ctx["notice"] = notice
    ctx["action_kind"] = action_kind
    ctx["action_message"] = _public_text(action_message)

    if matview_error:
        ctx["counts_kind"] = "unavailable"
        ctx["counts_message"] = _public_text(matview_error)
        ctx["counts_unavailable_source"] = "Count summary"
        ctx["staleness"] = _staleness(None)
        ctx["tiles"] = _tiles(built=False, uninsured=0, vehicles=0, days=0, open_count=0)
    elif matview is None:
        ctx["counts_kind"] = "error"
        ctx["counts_message"] = "The count summary returned an unreadable response."
        ctx["staleness"] = _staleness(None)
        ctx["tiles"] = _tiles(built=False, uninsured=0, vehicles=0, days=0, open_count=0)
    else:
        _apply_matview(ctx, matview, held_filters, counts_page)

    open_count = 0
    if queue_error:
        ctx["queue_kind"] = "unavailable"
        ctx["queue_message"] = _public_text(queue_error)
        ctx["queue_unavailable_source"] = "Review queue"
    elif queue is None:
        ctx["queue_kind"] = "error"
        ctx["queue_message"] = "The review queue response was not an object."
    else:
        open_count = _apply_queue(ctx, queue)

    if ctx["tiles"]:
        ctx["tiles"] = _retile(ctx["tiles"], open_count)
    else:
        ctx["tiles"] = _tiles(
            built=ctx["counts_kind"] in {"ready", "empty", "stale"},
            uninsured=int(ctx["uninsured_total"]),
            vehicles=int(ctx["row_total"]),
            days=0,
            open_count=open_count,
        )
    return ctx


def pair_id(body: Mapping[str, Any]) -> str:
    vrn = str(body.get("vrn") or "")
    window = str(body.get("sighting_window") or "")
    verdict = str(body.get("verdict") or "")
    return _item_dom_id(vrn, window, verdict)


def _apply_matview(
    ctx: dict[str, Any],
    document: Mapping[str, Any],
    filters: Mapping[str, str],
    counts_page: object,
) -> None:
    status_raw = document.get("status")
    status = status_raw if isinstance(status_raw, Mapping) else {}
    staleness = _staleness(status)
    ctx["staleness"] = staleness
    raw_rows = document.get("rows")
    if isinstance(raw_rows, list):
        rows = [row for row in raw_rows if isinstance(row, Mapping)]
    else:
        rows = []
    cameras = sorted({str(row.get("camera_id") or "") for row in rows if row.get("camera_id")})
    verdicts = sorted({str(row.get("verdict") or "") for row in rows if row.get("verdict")})
    ctx["cameras"] = cameras
    ctx["verdicts"] = verdicts
    if staleness["kind"] == "unread":
        ctx["counts_kind"] = "unread"
        ctx["counts_message"] = (
            "The count summary has not been built. This does not mean there are zero "
            "uninsured sightings."
        )
        ctx["counts_unavailable_source"] = "Count summary"
        ctx["tiles"] = _tiles(built=False, uninsured=0, vehicles=0, days=0, open_count=0)
        ctx["rows"] = []
        return
    filtered = _filter_rows(rows, filters)
    counted = [_count_row(row) for row in filtered]
    pagination = _count_pagination(filters, counts_page, len(counted))
    ctx["counts_pagination"] = pagination
    ctx["rows"] = counted[pagination["offset"] : pagination["end"]]
    uninsured = sum(
        int(row["vehicle_count"])
        for row in counted
        if row["verdict"] == "UNINSURED"
    )
    vehicles = sum(int(row["vehicle_count"]) for row in counted)
    days = len({row["day"] for row in counted})
    ctx["uninsured_total"] = uninsured
    ctx["row_total"] = vehicles
    ctx["tiles"] = _tiles(
        built=True,
        uninsured=uninsured,
        vehicles=vehicles,
        days=days,
        open_count=0,
    )
    if not counted:
        ctx["counts_kind"] = "empty"
        ctx["counts_message"] = (
            "No uninsured sightings in this window. That is good news, not a failed refresh."
        )
    elif staleness["kind"] == "stale":
        ctx["counts_kind"] = "stale"
        ctx["counts_message"] = ""
    else:
        ctx["counts_kind"] = "ready"
        ctx["counts_message"] = ""


def _count_pagination(
    filters: Mapping[str, str], page_value: object, total: int
) -> dict[str, Any]:
    page_count = max(1, (total + COUNT_PAGE_SIZE - 1) // COUNT_PAGE_SIZE)
    try:
        page = max(1, int(str(page_value)))
    except (TypeError, ValueError):
        page = 1
    page = min(page, page_count)
    offset = (page - 1) * COUNT_PAGE_SIZE
    end = min(offset + COUNT_PAGE_SIZE, total)

    def href(target: int) -> str:
        params = {key: value for key, value in filters.items() if value}
        params["counts_page"] = str(target)
        return f"/dashboard?{urlencode(params)}#counts"

    return {
        "page": page,
        "page_count": page_count,
        "total": total,
        "start": offset + 1 if total else 0,
        "end": end,
        "offset": offset,
        "previous_href": href(page - 1) if page > 1 else "",
        "next_href": href(page + 1) if page < page_count else "",
    }


def _apply_queue(ctx: dict[str, Any], document: Mapping[str, Any]) -> int:
    raw_items = document.get("items")
    if isinstance(raw_items, list):
        items = [item for item in raw_items if isinstance(item, Mapping)]
    else:
        items = []
    open_items: list[dict[str, Any]] = []
    resolved: list[dict[str, Any]] = []
    for item in items:
        rendered = _queue_item(item)
        if rendered["status"] in {"FILED", "DISMISSED"}:
            resolved.append(rendered)
        else:
            open_items.append(rendered)
    ctx["open_items"] = open_items
    ctx["resolved_items"] = resolved
    if not items:
        ctx["queue_kind"] = "empty"
        ctx["queue_message"] = (
            "No vehicles waiting for a human. The common path filed or left them "
            "alone — that is good news, not a missing queue."
        )
    else:
        ctx["queue_kind"] = "queue"
        ctx["queue_message"] = ""
    return len(open_items)


def _filter_rows(
    rows: Sequence[Mapping[str, Any]],
    filters: Mapping[str, str],
) -> list[Mapping[str, Any]]:
    camera = filters.get("camera") or ""
    day_from = filters.get("day_from") or ""
    day_to = filters.get("day_to") or ""
    verdict = filters.get("verdict") or ""
    out: list[Mapping[str, Any]] = []
    for row in rows:
        day = str(row.get("day") or "")
        if camera and str(row.get("camera_id") or "") != camera:
            continue
        if verdict and str(row.get("verdict") or "") != verdict:
            continue
        if day_from and day < day_from:
            continue
        if day_to and day > day_to:
            continue
        out.append(row)
    return out


def _count_row(row: Mapping[str, Any]) -> dict[str, Any]:
    verdict = str(row.get("verdict") or "")
    chip = VERDICT_CHIP.get(verdict, ("advisory", verdict.replace("_", " ").title()))
    return {
        "day": str(row.get("day") or ""),
        "camera_id": str(row.get("camera_id") or ""),
        "verdict": verdict,
        "verdict_status": chip[0],
        "verdict_label": chip[1],
        "vehicle_count": int(row.get("vehicle_count") or 0),
    }


def _queue_item(item: Mapping[str, Any]) -> dict[str, Any]:
    vrn = str(item.get("vrn") or "")
    window = str(item.get("sighting_window") or "")
    verdict = str(item.get("verdict") or "")
    reason = str(item.get("reason") or "")
    public_reason = _public_text(reason)
    stored_status = str(item.get("status") or "OPEN").upper()
    display_status = stored_status
    if stored_status == "OPEN" and _is_blocked(reason):
        display_status = "BLOCKED"
    chip = QUEUE_STATUS_CHIP.get(display_status, QUEUE_STATUS_CHIP["OPEN"])
    verdict_chip = VERDICT_CHIP.get(verdict, ("advisory", verdict.replace("_", " ").title()))
    evidence = item.get("evidence")
    evidence_doc = evidence if isinstance(evidence, Mapping) else {}
    response = _response(evidence_doc)
    verdict_evidence = evidence_doc.get("verdict")
    verdict_doc = verdict_evidence if isinstance(verdict_evidence, Mapping) else {}
    return {
        "id": _item_dom_id(vrn, window, verdict),
        "vrn": vrn,
        "verdict": verdict,
        "verdict_status": verdict_chip[0],
        "verdict_label": verdict_chip[1],
        "identity_outcome": str(item.get("identity_outcome") or ""),
        "reason": public_reason,
        "sighting_window": window,
        "queued_at": str(item.get("queued_at") or ""),
        "status": stored_status,
        "display_status": display_status,
        "status_chip": chip[0],
        "status_label": chip[1],
        "actor": item.get("actor") or "",
        "decided_at": item.get("decided_at") or "",
        "case_ref": item.get("case_ref") or "",
        "open": stored_status == "OPEN",
        "failed_sources": _failed_sources(evidence),
        "empty_sources": _empty_sources(evidence),
        "blocked_sources": _blocked_sources(evidence),
        "envelope_present": isinstance(evidence, Mapping),
        "evidence_summary": {
            "confidence": _number(verdict_doc.get("confidence")),
            "completeness": _number(verdict_doc.get("completeness")),
            "asof": str(response.get("asof") or verdict_doc.get("asof") or "—"),
            "mapping_set_version": str(response.get("mapping_set_version") or "—"),
        },
        "evidence_href": "/api/dashboard/evidence?"
        + urlencode({"vrn": vrn, "sighting_window": window, "verdict": verdict}),
    }


def _number(value: object) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{float(value):.2f}"
    return "—"


def _is_blocked(reason: str) -> bool:
    lowered = reason.lower()
    return "morth did not answer" in lowered or "action blocked" in lowered or (
        "morth wrapper is not reachable" in lowered
    )


def _public_text(value: str) -> str:
    text = re.sub(
        r"\s*\([^)]*(?:C?§\d|F\d|SETU-\d)[^)]*\)",
        "",
        value,
    )
    text = re.sub(r"(?:C?§\d+(?:\.\d+)?|\bF\d+\b|\bSETU-\d+\b)", "", text)
    text = re.sub(r"\bmediator\b", "Setu", text, flags=re.IGNORECASE)
    text = re.sub(r"\bSTP\b", "review", text)
    text = re.sub(r"\bhot view\b", "count summary", text, flags=re.IGNORECASE)
    text = text.replace("morth wrapper", "MoRTH registry")
    text = text.replace("INSUFFICIENT_EVIDENCE", "Insufficient evidence")
    return re.sub(r"\s{2,}", " ", text).strip(" ·—")


def _failed_sources(evidence: object) -> list[str]:
    response = _response(evidence)
    failed = response.get("sources_failed")
    names: list[str] = []
    if isinstance(failed, list):
        for item in failed:
            if isinstance(item, Mapping) and item.get("source_id"):
                names.append(str(item["source_id"]))
            elif isinstance(item, str):
                names.append(item)
    return names


def _empty_sources(evidence: object) -> list[str]:
    response = _response(evidence)
    empty = response.get("sources_answered_empty")
    if isinstance(empty, list):
        return [str(item) for item in empty]
    return []


def _blocked_sources(evidence: object) -> list[str]:
    response = _response(evidence)
    blocked = response.get("sources_blocked")
    names: list[str] = []
    if isinstance(blocked, list):
        for item in blocked:
            if isinstance(item, Mapping) and item.get("source_id"):
                names.append(str(item["source_id"]))
            elif isinstance(item, str):
                names.append(item)
    return names


def _response(evidence: object) -> Mapping[str, Any]:
    if not isinstance(evidence, Mapping):
        return {}
    response = evidence.get("response")
    return response if isinstance(response, Mapping) else {}


def _staleness(status: Mapping[str, Any] | None) -> dict[str, Any]:
    if status is None:
        return {
            "kind": "unread",
            "chip": "offline",
            "label": "not built",
            "high_water_mark": "—",
            "last_cycle_at": "—",
            "lag": "—",
            "summary": (
                "The count summary has not been built. This does not mean there are zero "
                "uninsured vehicles."
            ),
        }
    last = status.get("last_cycle_at")
    lag = status.get("lag_seconds")
    water = status.get("high_water_mark")
    if last is None or str(last) == "":
        return {
            "kind": "unread",
            "chip": "offline",
            "label": "not built",
            "high_water_mark": "—" if water in (None, 0) else str(water),
            "last_cycle_at": "—",
            "lag": "—",
            "summary": (
                "The count summary has not been built. This does not mean there are zero "
                "uninsured vehicles."
            ),
        }
    lag_value = float(lag) if isinstance(lag, (int, float)) else None
    stale = lag_value is not None and lag_value > STALE_AFTER_SECONDS
    if stale:
        kind = "stale"
        chip = "degraded"
        label = "stale"
        summary = (
            f"Counts are { _lag_label(lag_value) } old — older than one hour. "
            "Do not use these counts to file a case. Review queue actions below use "
            "retained live evidence."
        )
    else:
        kind = "fresh"
        chip = "healthy"
        label = "fresh"
        summary = (
            "Summary counts are current. Vehicle 360 and case decisions use live "
            "federated evidence."
        )
    return {
        "kind": kind,
        "chip": chip,
        "label": label,
        "high_water_mark": str(water) if water is not None else "—",
        "last_cycle_at": str(last),
        "lag": _lag_label(lag_value),
        "summary": summary,
    }


def _lag_label(seconds: float | None) -> str:
    if seconds is None:
        return "unknown"
    whole = int(seconds)
    if whole < 60:
        return f"{whole}s"
    minutes = whole // 60
    if minutes < 60:
        return f"{minutes}m"
    hours = minutes // 60
    rest = minutes % 60
    return f"{hours}h {rest}m" if rest else f"{hours}h"


def _tiles(
    *,
    built: bool,
    uninsured: int,
    vehicles: int,
    days: int,
    open_count: int,
) -> list[dict[str, str]]:
    def figure(value: int) -> str:
        return str(value) if built else "not built"

    return [
        {
            "key": "uninsured",
            "eyebrow": "Uninsured",
            "figure": figure(uninsured),
            "hint": "vehicles marked Uninsured in this window" if built else "not a count of zero",
        },
        {
            "key": "vehicles",
            "eyebrow": "Vehicles counted",
            "figure": figure(vehicles),
            "hint": "all verdicts in the filtered window" if built else "count summary unread",
        },
        {
            "key": "days",
            "eyebrow": "Days in view",
            "figure": figure(days),
            "hint": "days after filters" if built else "count summary unread",
        },
        {
            "key": "queue",
            "eyebrow": "Open queue",
            "figure": str(open_count),
            "hint": "items waiting for a person",
        },
    ]


def _retile(tiles: Sequence[Mapping[str, str]], open_count: int) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for tile in tiles:
        item = dict(tile)
        if item.get("key") == "queue":
            item["figure"] = str(open_count)
        out.append(item)
    return out


def _item_dom_id(vrn: str, window: str, verdict: str) -> str:
    raw = f"{vrn}-{window}-{verdict}"
    return "stp-" + "".join(char if char.isalnum() else "-" for char in raw)

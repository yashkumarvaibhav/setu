"""Schema-match review page context (`SETU-0042`, `§19.4`, `UIUX.md` S4).

Maps the mediator `/match/queue` document onto F36's two-column view. The
matcher already ran; this module does not score, propose, or invent a pair.
A missing metric is omitted, never zero-filled (`§14.2`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlencode

from gui.format import human_utc
from gui.search_view import SOURCE_TITLE

REVIEW_PAGE_SIZE = 10

REVIEW_BANDS: tuple[tuple[str, str, str], ...] = (
    ("proposed", "Proposed", "PROPOSED"),
    ("needs-review", "Needs review", "NEEDS_REVIEW"),
    ("rejected", "Rejected", "REJECTED"),
    ("accepted", "Accepted", "ACCEPTED"),
)

SHARED_KEY: tuple[tuple[str, str, str], ...] = (
    ("anpr", "plate_reads", "plate_text"),
    ("insurance", "policy", "vehicle_regn"),
    ("rto", "registration", "registration_mark"),
    ("theft", "theft_report", "veh_reg_num"),
    ("morth", "enforcement_case", "vehicle_id"),
)

SHARED_TARGET = ("Vehicle", "vrn")

STATE_CHIP: dict[str, tuple[str, str]] = {
    # "proposed" is where the matcher left it, not a claim about the evidence,
    # so it takes the neutral tone rather than the advisory blue that
    # INSUFFICIENT_EVIDENCE owns.
    "PROPOSED": ("neutral", "proposed"),
    "NEEDS_REVIEW": ("degraded", "needs review"),
    "REJECTED": ("offline", "rejected"),
    "ACCEPTED": ("healthy", "accepted"),
}


def idle_review_context() -> dict[str, Any]:
    return {
        "page": "review",
        "title": "Schema match review — Setu",
        "kind": "idle",
        "message": "",
        "notice": "",
        "rule": "",
        "unavailable_source": "Setu",
        "precision": "not measured",
        "recall": "not measured",
        "labelled": None,
        "delta_raw": "not measured",
        "delta_normalized": "not measured",
        "delta_gain": "not measured",
        "weights": None,
        "completeness": None,
        "shared_key": None,
        "h13_source_pairs": [],
        "sections": [],
        "focus_id": "",
    }


def error_review_context(message: str) -> dict[str, Any]:
    ctx = idle_review_context()
    ctx.update({"kind": "error", "message": message, "title": "Match review — Setu"})
    return ctx


def unavailable_review_context(message: str) -> dict[str, Any]:
    ctx = idle_review_context()
    ctx.update(
        {
            "kind": "unavailable",
            "message": message,
            "unavailable_source": "Setu",
            "title": "Match review — Setu",
        }
    )
    return ctx


def empty_review_context() -> dict[str, Any]:
    ctx = idle_review_context()
    ctx.update(
        {
            "kind": "empty",
            "message": (
                "The matcher has not published any field pairings yet."
            ),
        }
    )
    return ctx


def context_from_document(
    doc: Mapping[str, Any],
    *,
    focus: Mapping[str, str] | None = None,
    pages: Mapping[str, object] | None = None,
    notice: str = "",
) -> dict[str, Any]:
    held = focus or {}
    items = _all_items(doc)
    if _is_empty(doc, items):
        ctx = empty_review_context()
        ctx["notice"] = notice
        ctx.update(_metrics(doc))
        return ctx
    rows = [_row(item, held) for item in items]
    focus_id = next((row["id"] for row in rows if row["focus"]), "")
    selected_band = _selected_band(rows, pages or {})
    ctx = idle_review_context()
    ctx.update(
        {
            "kind": "queue",
            "notice": notice,
            "rule": str(held.get("rule") or ""),
            "focus_id": focus_id,
            "shared_key": _shared_key_group(items, held),
            "h13_source_pairs": _h13_pairs(doc),
            "sections": _sections(rows, pages or {}, selected_band),
        }
    )
    ctx.update(_metrics(doc))
    return ctx


def _is_empty(doc: Mapping[str, Any], items: Sequence[Mapping[str, Any]]) -> bool:
    if items:
        return False
    return not _h13_pairs(doc)


def _all_items(doc: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key in ("proposed", "needs_review", "rejected", "accepted"):
        for item in _list(doc.get(key)):
            if isinstance(item, dict):
                rows.append(item)
    return rows


def _h13_pairs(doc: Mapping[str, Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for item in _list(doc.get("h13_source_pairs")):
        if not isinstance(item, dict):
            continue
        left_short = str(item.get("left_short") or item.get("left") or "")
        right_short = str(item.get("right_short") or item.get("right") or "")
        out.append(
            {
                "left": str(item.get("left") or left_short),
                "right": str(item.get("right") or right_short),
                "left_short": left_short,
                "right_short": right_short,
                "pairing": f"{left_short} ↔ {right_short}",
                "reason": _public_reason(str(item.get("reason") or "")),
            }
        )
    return out


def _metrics(doc: Mapping[str, Any]) -> dict[str, Any]:
    probe = doc.get("probe_set_delta")
    probe_map = probe if isinstance(probe, dict) else {}
    weights_raw = doc.get("weights")
    weights = weights_raw if isinstance(weights_raw, dict) else None
    completeness = doc.get("completeness")
    return {
        "precision": _metric(doc.get("precision")),
        "recall": _metric(doc.get("recall")),
        "labelled": doc.get("labelled"),
        "delta_raw": _metric(probe_map.get("raw") if probe_map else None),
        "delta_normalized": _metric(probe_map.get("normalized") if probe_map else None),
        "delta_gain": _metric(probe_map.get("gain") if probe_map else None),
        "weights": weights,
        "completeness": completeness if isinstance(completeness, dict) else None,
    }


def _metric(value: object) -> str:
    if value is None:
        return "not measured"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "not measured"
    return f"{float(value):.3f}"


def _score(value: object) -> tuple[str, bool]:
    if value is None:
        return "omitted", True
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "omitted", True
    return f"{float(value):.3f}", False


def _row(item: Mapping[str, Any], focus: Mapping[str, str]) -> dict[str, Any]:
    lsim, _ = _score(item.get("lsim"))
    ssim, _ = _score(item.get("ssim"))
    isim, isim_omitted = _score(item.get("isim"))
    wsim, _ = _score(item.get("wsim"))
    state = str(item.get("state") or "PROPOSED")
    chip_status, chip_label = STATE_CHIP.get(state, ("insufficient", state.lower()))
    reasons = [
        _public_reason(str(part))
        for part in _list(item.get("constraint_reasons"))
        if part
    ]
    constraint_status, constraint_label = _constraint(reasons)
    source_label = (
        f"{item.get('source_id')}.{item.get('source_relation')}."
        f"{item.get('source_attribute')}"
    )
    target_label = f"{item.get('global_relation')}.{item.get('global_attribute')}"
    samples = [_sample(value) for value in _list(item.get("source_samples"))]
    priority_raw = item.get("review_priority")
    numeric_priority = (
        float(priority_raw)
        if isinstance(priority_raw, (int, float)) and not isinstance(priority_raw, bool)
        else None
    )
    priority_reasons = [
        _public_reason(str(part))
        for part in _list(item.get("priority_reasons"))
        if part
    ]
    return {
        "id": pair_id(item),
        "source_id": str(item.get("source_id") or ""),
        "source_relation": str(item.get("source_relation") or ""),
        "source_attribute": str(item.get("source_attribute") or ""),
        "global_relation": str(item.get("global_relation") or ""),
        "global_attribute": str(item.get("global_attribute") or ""),
        "source_label": source_label,
        "target_label": target_label,
        "lsim": lsim,
        "ssim": ssim,
        "isim": isim,
        "isim_omitted": isim_omitted,
        "wsim": wsim,
        "samples": samples,
        "target_note": "shared result field; Setu stores no duplicate record",
        "state": state,
        "state_status": chip_status,
        "state_label": chip_label,
        "constraint_status": constraint_status,
        "constraint_label": constraint_label,
        "constraint_reasons": reasons,
        "has_priority": numeric_priority is not None,
        "review_priority": f"{numeric_priority:.3f}" if numeric_priority is not None else "",
        "priority_reasons": priority_reasons,
        "actor": item.get("actor"),
        "decided_at": human_utc(item.get("decided_at"), fallback=""),
        "note": str(item.get("note") or ""),
        "focus": _matches_focus(item, focus),
        "store_row": True,
    }


def _constraint(reasons: Sequence[str]) -> tuple[str, str]:
    if not reasons:
        return "healthy", "gate passed"
    joined = " ".join(reasons)
    if (
        "H13" in joined
        or "false-friend" in joined.lower()
        or "similar names" in joined.lower()
    ):
        return "offline", "blocked look-alike"
    # The chip says which way the gate went; the reasons are printed beside it.
    # Using reasons[0] as the label printed the same sentence twice.
    return "degraded", "gate flagged"


def _public_reason(reason: str) -> str:
    if "H13" in reason or "false-friend" in reason.lower():
        return "These fields have similar names but represent different things."
    without_refs = re.sub(r"\s*\((?:C?§|F\d|SETU-)[^)]*\)", "", reason)
    return without_refs.replace("false-friend", "look-alike").strip()


def _shared_key_group(
    items: Sequence[Mapping[str, Any]], focus: Mapping[str, str]
) -> dict[str, Any]:
    by_slot: dict[tuple[str, str, str], Mapping[str, Any]] = {}
    for item in items:
        key = (
            str(item.get("source_id") or ""),
            str(item.get("source_relation") or ""),
            str(item.get("source_attribute") or ""),
        )
        if key not in SHARED_KEY:
            continue
        if (
            str(item.get("global_relation")) != SHARED_TARGET[0]
            or str(item.get("global_attribute")) != SHARED_TARGET[1]
        ):
            continue
        by_slot[key] = item
    members: list[dict[str, Any]] = []
    present: list[str] = []
    missing: list[str] = []
    count = len(SHARED_KEY)
    hub = 50.0
    for index, slot in enumerate(SHARED_KEY):
        y = 100.0 * (index + 0.5) / count
        label = f"{slot[0]}.{slot[1]}.{slot[2]}"
        held = by_slot.get(slot)
        if held is None:
            missing.append(label)
            members.append(
                {
                    "kind": "unavailable",
                    "label": label,
                    "source_id": slot[0],
                    "source_label": SOURCE_TITLE.get(slot[0], slot[0].upper()),
                    "y": y,
                    "reason": (
                        "This source did not answer the matcher. "
                        "That is not an empty correspondence."
                    ),
                    "row": None,
                }
            )
            continue
        present.append(label)
        members.append(
            {
                "kind": "member",
                "label": label,
                "source_id": slot[0],
                "source_label": SOURCE_TITLE.get(slot[0], slot[0].upper()),
                "y": y,
                "reason": "",
                "row": _row(held, focus),
            }
        )
    pairing = (
        f"{', '.join(present)} correspond to Vehicle.vrn"
        if present
        else "No shared-key source answered for Vehicle.vrn"
    )
    if missing:
        pairing += ". " + ", ".join(missing) + " did not answer."
    return {
        "target": "Vehicle.vrn",
        "members": members,
        "pairing_text": pairing,
        "height": 100,
        "hub": hub,
        "width": 80,
    }


def _sections(
    rows: Sequence[dict[str, Any]],
    pages: Mapping[str, object],
    selected_band: str,
) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    for section_id, title, state in REVIEW_BANDS:
        held = [row for row in rows if row["state"] == state]
        page_key = f"{section_id.replace('-', '_')}_page"
        page_count = max(1, (len(held) + REVIEW_PAGE_SIZE - 1) // REVIEW_PAGE_SIZE)
        page = min(_positive_int(pages.get(page_key)), page_count)
        focused_at = next((index for index, row in enumerate(held) if row["focus"]), None)
        if focused_at is not None:
            page = focused_at // REVIEW_PAGE_SIZE + 1
        start = (page - 1) * REVIEW_PAGE_SIZE
        end = min(start + REVIEW_PAGE_SIZE, len(held))

        sections.append(
            {
                "id": section_id,
                "title": title,
                "state": state,
                "count": len(held),
                "selected": section_id == selected_band,
                "href": f"/review?{urlencode({'band': section_id})}#{section_id}",
                "rows": held[start:end],
                "page": page,
                "page_count": page_count,
                "start": start + 1 if held else 0,
                "end": end,
                "previous_href": (
                    _review_page_href(page_key, section_id, page - 1) if page > 1 else ""
                ),
                "next_href": (
                    _review_page_href(page_key, section_id, page + 1)
                    if page < page_count
                    else ""
                ),
            }
        )
    return sections


def _selected_band(
    rows: Sequence[dict[str, Any]], pages: Mapping[str, object]
) -> str:
    focused_state = next((str(row["state"]) for row in rows if row["focus"]), "")
    for section_id, _title, state in REVIEW_BANDS:
        if state == focused_state:
            return section_id

    requested = str(pages.get("band") or "").strip().lower()
    valid = {section_id for section_id, _title, _state in REVIEW_BANDS}
    if requested in valid:
        return requested

    for section_id, _title, state in REVIEW_BANDS:
        if any(row["state"] == state for row in rows):
            return section_id
    return "proposed"


def _positive_int(value: object) -> int:
    try:
        held = int(str(value))
    except (TypeError, ValueError):
        return 1
    return max(1, held)


def _review_page_href(page_key: str, section_id: str, target: int) -> str:
    return f"/review?{urlencode({'band': section_id, page_key: target})}#{section_id}"


def _matches_focus(item: Mapping[str, Any], focus: Mapping[str, str]) -> bool:
    source = str(focus.get("source") or "")
    relation = str(focus.get("relation") or "")
    attribute = str(focus.get("attribute") or "")
    glob_rel = str(focus.get("global_relation") or "")
    glob_attr = str(focus.get("global_attribute") or "")
    correspondence = str(focus.get("correspondence") or "")
    if not any((source, relation, attribute, glob_rel, glob_attr, correspondence)):
        return False
    if source and str(item.get("source_id") or "") != source:
        return False
    if relation and str(item.get("source_relation") or "") != relation:
        return False
    if attribute and str(item.get("source_attribute") or "") != attribute:
        return False
    if glob_rel and str(item.get("global_relation") or "") != glob_rel:
        return False
    if glob_attr and str(item.get("global_attribute") or "") != glob_attr:
        return False
    if correspondence and not any((source, attribute)):
        label = (
            f"{item.get('source_id')}.{item.get('source_relation')}."
            f"{item.get('source_attribute')}"
        )
        return (
            label in correspondence
            or str(item.get("source_attribute") or "") in correspondence
        )
    return True


def pair_id(item: Mapping[str, Any]) -> str:
    raw = "-".join(
        str(item.get(key) or "x")
        for key in (
            "source_id",
            "source_relation",
            "source_attribute",
            "global_relation",
            "global_attribute",
        )
    )
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", raw)


def _sample(value: object) -> str:
    if value is None:
        return ""
    return str(value)


def _list(value: object) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return []

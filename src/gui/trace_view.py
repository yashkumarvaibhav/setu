"""Federation-trace page context (`SETU-0041`, `§19.3`, `UIUX.md` S3).

Maps the mediator trace document onto compact-density sections. Pruned,
blocked, empty and no-response stay four chip states. A timeout is not an
empty table.
"""

from __future__ import annotations

import re
from typing import Any

from gui.format import human_vocab, operator_text
from gui.plate import MALFORMED_MESSAGE, ParsedPlate
from gui.search_view import SOURCE_TITLE

QUERY_LINKS: tuple[tuple[str, str, str], ...] = (
    ("Q1", "Q1 — Vehicle 360", "Vehicle 360 by plate"),
    ("Q2", "Q2 — Uninsured sighted", "Sighting ⋈ InsuranceCover"),
    ("Q3", "Q3 — Adverse on the road", "Prunes insurance"),
    ("Q4", "Q4 — Owner fleet", "Anchor-first at RTO"),
)

CONFLICT_STATUS: dict[str, str] = {
    "HIGH": "offline",
    "MEDIUM": "degraded",
    "LOW": "advisory",
}


def idle_trace_context() -> dict[str, Any]:
    return {
        "page": "trace",
        "title": "Federation trace — Setu",
        "kind": "idle",
        "canonical": "",
        "query_label": "",
        "message": "",
        "degraded": False,
        "query": {},
        "unfolding": [],
        "literals": [],
        "subqueries": [],
        "plan_sources": [],
        "plan_calls": [],
        "execution": {"wall_ms": None, "sources": []},
        "normalization": {"present": False, "empty_reason": "", "steps": []},
        "resolution": {"present": False, "empty_reason": "", "candidates": []},
        "fusion": {
            "present": False,
            "empty_reason": "",
            "contested": [],
            "conflicts": [],
            "cover": None,
        },
        "mapped_values": [],
        "query_links": _query_links("", ""),
        "unavailable_source": "A registry",
        "retry_href": "/trace",
        "banner": {"status": "", "label": ""},
    }


def malformed_trace_context(parsed: ParsedPlate) -> dict[str, Any]:
    ctx = idle_trace_context()
    ctx.update(
        {
            "kind": "malformed",
            "canonical": parsed.canonical,
            "message": MALFORMED_MESSAGE,
            "title": "Plate not well-formed — Setu",
        }
    )
    return ctx


def error_trace_context(canonical: str, message: str, query_label: str = "Q1") -> dict[str, Any]:
    ctx = idle_trace_context()
    ctx.update(
        {
            "kind": "error",
            "canonical": canonical,
            "query_label": query_label,
            "message": message,
            "title": "Federation trace — Setu",
            "query_links": _query_links(query_label, canonical),
        }
    )
    return ctx


def unavailable_trace_context(
    canonical: str, message: str, query_label: str = "Q1"
) -> dict[str, Any]:
    ctx = idle_trace_context()
    ctx.update(
        {
            "kind": "unavailable",
            "canonical": canonical,
            "query_label": query_label,
            "message": message,
            "title": "Federation trace — Setu",
            "unavailable_source": "Setu",
            "query_links": _query_links(query_label, canonical),
            "retry_href": _retry_href(query_label, canonical),
        }
    )
    return ctx


def _retry_href(query_label: str, canonical: str) -> str:
    if query_label == "Q1" and canonical:
        return f"/trace/{canonical}?query=Q1"
    return f"/trace?query={query_label}"


def context_from_document(
    doc: dict[str, Any],
    *,
    query_label: str,
    canonical: str,
) -> dict[str, Any]:
    ctx = idle_trace_context()
    kind = str(doc.get("kind") or "error")
    held_canon = str(doc.get("canonical") or canonical)
    label = str((doc.get("query") or {}).get("label") or query_label or "Q1")
    if kind != "trace":
        ctx.update(
            {
                "kind": (
                    kind
                    if kind in {"malformed", "error", "unavailable", "mapping_review"}
                    else "error"
                ),
                "canonical": held_canon,
                "query_label": label,
                "message": _public_text(
                    str(doc.get("message") or "Setu could not load this trace.")
                ),
                "query_links": _query_links(label, held_canon),
                "retry_href": _retry_href(label, held_canon),
                "title": f"Trace {label} — Setu",
            }
        )
        return ctx
    query = _as_dict(doc.get("query"))
    plan = _as_dict(doc.get("plan"))
    execution = _as_dict(doc.get("execution"))
    normalization = _as_dict(doc.get("normalization"))
    resolution = _as_dict(doc.get("resolution"))
    fusion = _as_dict(doc.get("fusion"))
    conflicts_raw = fusion.get("conflicts")
    conflicts: list[dict[str, Any]] = []
    for item in _list(conflicts_raw):
        if not isinstance(item, dict):
            continue
        severity = str(item.get("severity") or "MEDIUM")
        conflicts.append(
            {
                **item,
                "status": CONFLICT_STATUS.get(severity, "degraded"),
                "chip_label": str(item.get("label") or item.get("class") or severity),
            }
        )
    ctx.update(
        {
            "kind": "trace",
            "canonical": held_canon,
            "query_label": label,
            "degraded": bool(doc.get("degraded")),
            "query": query,
            "unfolding": _registry_selection_steps(_list(doc.get("unfolding"))),
            "literals": _literal_rows(_list(doc.get("literals"))),
            "subqueries": _list(doc.get("subqueries")),
            "plan_sources": _list(plan.get("sources")),
            "plan_calls": _list(plan.get("calls")),
            "execution": {
                "wall_ms": execution.get("wall_ms"),
                "sources": _execution_sources(_list(execution.get("sources"))),
            },
            "normalization": {
                "present": bool(normalization.get("present")),
                "empty_reason": _public_text(
                    str(normalization.get("empty_reason") or "")
                ),
                "steps": _public_value(_list(normalization.get("steps"))),
            },
            "resolution": {
                "present": bool(resolution.get("present")),
                "empty_reason": _public_text(str(resolution.get("empty_reason") or "")),
                "outcome": resolution.get("outcome"),
                "path": _public_value(resolution.get("path")),
                "reason": _public_text(str(resolution.get("reason") or "")),
                "observed": resolution.get("observed"),
                "resolved_vrn": resolution.get("resolved_vrn"),
                "candidates": _list(resolution.get("candidates")),
                "corroboration": _public_text(
                    str(resolution.get("corroboration") or "")
                ),
                "anchor_outcome": resolution.get("anchor_outcome"),
            },
            "fusion": {
                "present": bool(fusion.get("present")),
                "empty_reason": _public_text(str(fusion.get("empty_reason") or "")),
                "contested": _public_value(_list(fusion.get("contested"))),
                "conflicts": _public_value(conflicts),
                "cover": (
                    human_vocab(fusion.get("cover"))
                    if fusion.get("cover")
                    else fusion.get("cover")
                ),
            },
            "mapped_values": _public_value(_list(doc.get("mapped_values"))),
            "query_links": _query_links(label, held_canon),
            "title": _title(label, held_canon),
            "banner": _banner(resolution, fusion, doc),
        }
    )
    return ctx


def _title(label: str, canonical: str) -> str:
    if canonical:
        return f"Trace {label} · {canonical} — Setu"
    return f"Trace {label} — Setu"


def _query_links(active: str, canonical: str) -> list[dict[str, str]]:
    links: list[dict[str, str]] = []
    for label, title, hint in QUERY_LINKS:
        href = (
            f"/trace/{canonical}"
            if label == "Q1" and canonical
            else "/trace"
            if label == "Q1"
            else f"/trace?query={label}"
        )
        links.append(
            {
                "label": label,
                "title": title,
                "hint": hint,
                "href": href,
                "active": "is-active" if label == active else "",
            }
        )
    return links


def _list(raw: object) -> list[Any]:
    return list(raw) if isinstance(raw, list) else []


def _as_dict(raw: object) -> dict[str, Any]:
    return dict(raw) if isinstance(raw, dict) else {}


def _public_value(raw: Any) -> Any:
    if isinstance(raw, str):
        return _public_text(raw)
    if isinstance(raw, list):
        return [_public_value(item) for item in raw]
    if isinstance(raw, dict):
        return {key: _public_value(value) for key, value in raw.items()}
    return raw


def _registry_selection_steps(raw: list[Any]) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        held = _public_value(item)
        kind = str(held.get("kind") or "")
        detail = str(held.get("detail") or "")
        if kind == "unfold":
            held["kind"] = "registry relation"
            held["detail"] = re.sub(
                r"^unfold\s+(.+?)\s+→\s+(.+)$",
                r"\1 is provided by \2",
                detail,
                flags=re.IGNORECASE,
            )
        elif kind == "invert":
            held["kind"] = "formatted value"
            held["detail"] = re.sub(
                r"^invert\s+(.+?)\s+→\s+(.+)$",
                r"Format \1 for \2",
                detail,
                flags=re.IGNORECASE,
            )
        steps.append(held)
    return steps


def _literal_rows(raw: list[Any]) -> list[dict[str, Any]]:
    labels = {
        "HYPHENATED_UPPER": "hyphenated uppercase",
        "SPACED_UPPER": "spaced uppercase",
        "COMPACT_UPPER": "compact uppercase",
        "COMPACT_LOWER": "compact lowercase",
    }
    rows: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        held = dict(item)
        internal = str(held.get("plate_format") or "")
        held["plate_format_label"] = labels.get(
            internal,
            internal.replace("_", " ").lower(),
        )
        rows.append(held)
    return rows


def _execution_sources(raw: list[Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        held = _public_value(item)
        source_id = str(held.get("source_id") or "")
        held["source_label"] = SOURCE_TITLE.get(source_id, source_id.upper() or "Registry")
        if held.get("outcome"):
            held["outcome"] = human_vocab(held["outcome"])
        out.append(held)
    return out


def _public_text(value: str) -> str:
    text = operator_text(value)
    text = re.sub(r"\bGAV\b", "registry mapping", text)
    for internal, label in (
        ("HYPHENATED_UPPER", "hyphenated uppercase"),
        ("SPACED_UPPER", "spaced uppercase"),
        ("COMPACT_UPPER", "compact uppercase"),
        ("COMPACT_LOWER", "compact lowercase"),
    ):
        text = text.replace(internal, label)
    return text


def _banner(
    resolution: dict[str, Any],
    fusion: dict[str, Any],
    doc: dict[str, Any],
) -> dict[str, str]:
    del fusion
    outcome = str(resolution.get("outcome") or "")
    if doc.get("degraded"):
        return {"status": "insufficient", "label": "Degraded answer"}
    if outcome == "RESOLVED":
        return {"status": "healthy", "label": "Identity resolved"}
    if outcome:
        return {"status": "degraded", "label": outcome.replace("_", " ").title()}
    return {"status": "", "label": ""}

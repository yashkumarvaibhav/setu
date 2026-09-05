"""Federation-trace page context (`SETU-0041`, `§19.3`, `UIUX.md` S3).

Maps the mediator trace document onto compact-density sections. Pruned,
blocked, empty and no-response stay four chip states. A timeout is not an
empty table.
"""

from __future__ import annotations

from typing import Any

from gui.plate import MALFORMED_MESSAGE, ParsedPlate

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
            "unavailable_source": "Mediator",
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
                "kind": kind if kind in {"malformed", "error", "unavailable"} else "error",
                "canonical": held_canon,
                "query_label": label,
                "message": str(doc.get("message") or "The mediator did not return a trace."),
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
            "unfolding": _list(doc.get("unfolding")),
            "literals": _list(doc.get("literals")),
            "subqueries": _list(doc.get("subqueries")),
            "plan_sources": _list(plan.get("sources")),
            "plan_calls": _list(plan.get("calls")),
            "execution": {
                "wall_ms": execution.get("wall_ms"),
                "sources": _list(execution.get("sources")),
            },
            "normalization": {
                "present": bool(normalization.get("present")),
                "empty_reason": str(normalization.get("empty_reason") or ""),
                "steps": _list(normalization.get("steps")),
            },
            "resolution": {
                "present": bool(resolution.get("present")),
                "empty_reason": str(resolution.get("empty_reason") or ""),
                "outcome": resolution.get("outcome"),
                "path": resolution.get("path"),
                "reason": str(resolution.get("reason") or ""),
                "observed": resolution.get("observed"),
                "resolved_vrn": resolution.get("resolved_vrn"),
                "candidates": _list(resolution.get("candidates")),
                "corroboration": str(resolution.get("corroboration") or ""),
                "anchor_outcome": resolution.get("anchor_outcome"),
            },
            "fusion": {
                "present": bool(fusion.get("present")),
                "empty_reason": str(fusion.get("empty_reason") or ""),
                "contested": _list(fusion.get("contested")),
                "conflicts": conflicts,
                "cover": fusion.get("cover"),
            },
            "mapped_values": _list(doc.get("mapped_values")),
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

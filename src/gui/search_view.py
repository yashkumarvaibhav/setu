"""Search-page context (`SETU-0039`). Maps a lookup document onto template names."""

from __future__ import annotations

from typing import Any

from gui.plate import MALFORMED_MESSAGE, ParsedPlate

VERDICT_CHIP: dict[str, tuple[str, str]] = {
    "INSURED": ("insured", "Insured"),
    "EXPIRED": ("expired", "Expired"),
    "NOT_COVERED": ("not-covered", "Not covered"),
    "UNINSURED": ("uninsured", "Uninsured"),
    "STOLEN_OR_SCRAPPED": ("stolen", "Stolen or scrapped"),
    "INSUFFICIENT_EVIDENCE": ("insufficient", "Insufficient evidence"),
}

SOURCE_ORDER: tuple[str, ...] = ("anpr", "insurance", "rto", "theft", "morth")
SOURCE_TITLE: dict[str, str] = {
    "anpr": "ANPR",
    "insurance": "Insurance registry",
    "rto": "RTO",
    "theft": "Theft registry",
    "morth": "MoRTH",
}


def idle_context() -> dict[str, Any]:
    return {
        "page": "search",
        "title": "Search — Setu",
        "query": "",
        "canonical": "",
        "state": "idle",
        "message": "",
        "sources": [],
        "verdict_status": "",
        "verdict_label": "",
        "unavailable_source": "A registry",
    }


def malformed_context(parsed: ParsedPlate, query: str) -> dict[str, Any]:
    ctx = idle_context()
    ctx.update(
        {
            "query": query,
            "canonical": parsed.canonical,
            "state": "malformed",
            "message": MALFORMED_MESSAGE,
        }
    )
    return ctx


def error_context(parsed: ParsedPlate, query: str, message: str) -> dict[str, Any]:
    ctx = idle_context()
    ctx.update(
        {
            "query": query,
            "canonical": parsed.canonical,
            "state": "error",
            "message": message,
        }
    )
    return ctx


def unavailable_context(parsed: ParsedPlate, query: str, message: str) -> dict[str, Any]:
    ctx = idle_context()
    ctx.update(
        {
            "query": query,
            "canonical": parsed.canonical,
            "state": "unavailable",
            "message": message,
            "unavailable_source": "Mediator",
        }
    )
    return ctx


def source_chips(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Five chips in `§4` order. Missing ids stay pending, never silently empty."""
    return _source_chips(doc)


def _source_chips(doc: dict[str, Any]) -> list[dict[str, Any]]:
    raw = doc.get("sources")
    if not isinstance(raw, list):
        return []
    by_id: dict[str, dict[str, Any]] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        source_id = str(item.get("source_id", ""))
        if not source_id:
            continue
        latency = item.get("latency_ms")
        by_id[source_id] = {
            "source_id": source_id,
            "state": str(item.get("state", "no-response")),
            "latency_ms": None if latency is None else int(latency),
        }
    out: list[dict[str, Any]] = []
    for source_id in SOURCE_ORDER:
        if source_id in by_id:
            out.append(by_id[source_id])
            continue
        out.append({"source_id": source_id, "state": "pending", "latency_ms": None})
    return out


def context_from_document(doc: dict[str, Any], *, query: str, canonical: str) -> dict[str, Any]:
    ctx = idle_context()
    kind = str(doc.get("kind", "error"))
    sources = source_chips(doc)
    verdict = doc.get("verdict")
    status, label = ("", "")
    if isinstance(verdict, str) and verdict in VERDICT_CHIP:
        status, label = VERDICT_CHIP[verdict]
    silent = next((item["source_id"] for item in sources if item["state"] == "no-response"), None)
    ctx.update(
        {
            "query": query,
            "canonical": str(doc.get("canonical") or canonical),
            "state": kind,
            "sources": sources,
            "verdict_status": status,
            "verdict_label": label,
            "unavailable_source": SOURCE_TITLE.get(silent or "", "A registry"),
            "message": "",
        }
    )
    if kind == "error":
        ctx["message"] = str(doc.get("message") or "The mediator did not return a search result.")
    return ctx

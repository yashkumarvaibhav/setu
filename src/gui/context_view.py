"""Context page context (Part C): the mediator's context document, shaped for the template.

The mediator returns one document — what each database discovered, what the accumulation
kept, which documents bear on it, and which structured rows those documents cite. This
module only arranges it for reading: databases grouped, tables named, every source in its
reported state so that a stopped or capped registry remains distinct from an empty result.
"""

from __future__ import annotations

from typing import Any

from gui.search_view import SOURCE_TITLE

SOURCE_ORDER: tuple[str, ...] = ("anpr", "insurance", "rto", "theft", "morth")
EXAMPLES: tuple[tuple[str, str], ...] = (
    ("ZZ0AAA0005 stolen vehicle", "A stolen, hypothecated vehicle: FIR, policy, case, challan"),
    ("ZZ0AAA0009 scrapped", "Scrapped but still sighted by the cameras"),
    ("ZZ0AAA0012 owner", "An owner with two vehicles — context crosses to the other plate"),
    ("Qanzuk Syvdor", "A person's name alone: no plate, the databases find the vehicles"),
)

STATE_LABEL: dict[str, str] = {
    "answered": "answered",
    "empty": "answered, holds nothing",
    "incomplete": "incomplete",
    "no-response": "no response",
    "not-asked": "not asked",
}


def idle_context() -> dict[str, Any]:
    return {
        "page": "context",
        "title": "Context & documents — Setu",
        "kind": "idle",
        "q": "",
        "message": "",
        "examples": EXAMPLES,
    }


def error_context(q: str, message: str, *, kind: str = "error") -> dict[str, Any]:
    ctx = idle_context()
    ctx.update({"kind": kind, "q": q, "message": message})
    return ctx


def context_from_document(q: str, document: dict[str, Any]) -> dict[str, Any]:
    federation = document["federation"]
    items = document["context"]["items"]
    by_source: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        by_source.setdefault(item["source_id"], []).append(item)
    called_sources = {call["source_id"] for call in federation["calls"]}
    extra_sources = sorted((called_sources | set(by_source)) - set(SOURCE_ORDER))
    databases: list[dict[str, Any]] = []
    for source_id in (*SOURCE_ORDER, *extra_sources):
        calls = [c for c in federation["calls"] if c["source_id"] == source_id]
        rows = by_source.get(source_id, [])
        relations: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            relations.setdefault(row["relation"], []).append(row)
        databases.append(
            {
                "source_id": source_id,
                "title": SOURCE_TITLE.get(source_id, source_id.upper()),
                "calls": [
                    {**call, "state_label": STATE_LABEL.get(call["state"], call["state"])}
                    for call in calls
                ],
                "tables": [
                    {"name": name, "rows": rows_, "count": len(rows_)}
                    for name, rows_ in sorted(relations.items())
                ],
                "count": len(rows),
            }
        )
    docs = document["documents"]
    return {
        "page": "context",
        "title": "Context & documents — Setu",
        "kind": "result",
        "q": q,
        "query": document["query"],
        "federation": federation,
        "databases": databases,
        "entities": document["context"]["entities"],
        "summary": document["context"]["summary"],
        "bridges": document["context"]["bridges"],
        "documents": docs,
        "candidates": document.get("candidates"),
        "linked": [h for h in docs["hits"] if h["linked"]],
        "related": [h for h in docs["hits"] if not h["linked"]],
        "integrated": document["integrated"],
        "wall_ms": document["wall_ms"],
        "examples": EXAMPLES,
    }

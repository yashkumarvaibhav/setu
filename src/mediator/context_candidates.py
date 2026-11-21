"""A bounded, evidence-backed top three vehicles for the context result page."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from difflib import SequenceMatcher
from typing import Any

from common.descriptor import SourceDescriptor
from documents.index import PLATE_RE, Index
from documents.search import Atom, search
from mediator.intent import ContextQuery
from mediator.normalize import canon_vrn
from mediator.reformulate import NeedsIdentityResolution, exact_canonical


def rank_candidates(
    query: ContextQuery,
    items: Sequence[Mapping[str, Any]],
    descriptors: Mapping[str, SourceDescriptor],
    index: Index | None,
) -> dict[str, Any]:
    """Rank existing context and document citations; never invent a missing plate.

    Document alternatives match query words independently of the requested plate.
    For a plate-only query, require at least 0.8 character similarity. These are
    suggestions, never identity resolutions or assertions of current theft status.
    No new network calls or recursive context searches are made here.
    """
    candidates: dict[str, dict[str, Any]] = {}

    def candidate(plate: str) -> dict[str, Any]:
        return candidates.setdefault(plate, {
            "plate": plate, "score": 0.0, "exact": plate in query.plates,
            "sources": [], "documents": [], "reasons": [],
        })

    for item in items:
        descriptor = descriptors.get(str(item["source_id"]))
        if descriptor is None or item["relation"] not in descriptor.shared_key.relations:
            continue
        plate = canon_vrn(item["row"].get(descriptor.shared_key.attribute))
        try:
            exact_canonical(plate)
        except NeedsIdentityResolution:
            continue
        held = candidate(plate)
        held["score"] = max(held["score"], float(item["score"]))
        if item["source_id"] not in held["sources"]:
            held["sources"].append(item["source_id"])
        held["reasons"] = ["Found in the structured query context"]

    if index is not None:
        atoms = [Atom("word", word, 1.0, "query") for word in query.words]
        atoms += [Atom("word", word, 0.3, "query expansion") for word in query.expansions]
        hits = search(index, atoms, limit=index.size) if atoms else []
        # A plate-only miss still gets close, explicitly labelled suggestions.
        documents = [(h.document, h.score) for h in hits] if atoms else [
            (entry.doc, 0.0) for entry in index.documents
        ]
        for doc, relevance in documents:
            plates = {canon_vrn(m.group()) for m in PLATE_RE.finditer(doc.title + " " + doc.body)}
            for plate in sorted(plates):
                try:
                    exact_canonical(plate)
                except NeedsIdentityResolution:
                    continue
                similarity = max(
                    (SequenceMatcher(None, plate, wanted).ratio() for wanted in query.plates),
                    default=0.0,
                )
                if not atoms and similarity < 0.8:
                    continue
                held = candidate(plate)
                held["score"] = max(held["score"], relevance + similarity)
                if doc.doc_id not in held["documents"]:
                    held["documents"].append(doc.doc_id)
                reason = (
                    "Cited in documents matching the query topic or name"
                    if atoms else "Similar plate spelling in the document repository"
                )
                if reason not in held["reasons"]:
                    held["reasons"].append(reason)

    exact_found = any(c["exact"] and c["sources"] for c in candidates.values())
    ranked = sorted(candidates.values(), key=lambda c: (
        -int(c["exact"]), -c["score"], c["plate"],
    ))[:3]
    for item in ranked:
        item["score"] = round(item["score"], 4)
        item["sources"].sort()
        item["documents"] = item["documents"][:3]
    return {
        "state": "answered" if ranked else "empty",
        "fallback": bool(query.plates) and not exact_found,
        "items": ranked,
        "repository_available": index is not None,
    }

"""Context discovery across databases, then retrieval over unstructured text (Part C).

The pipeline answers one question — *what else do we know that bears on this query?* — in
four steps, each of which keeps `§14.2` intact (a source that did not answer is never read as
a source that knows nothing).

1. **Parse.** The line names plates and words (`mediator.intent`).
2. **Federate.** The query is pushed to every registry's `GET /context`, each in its own
   plate spelling (`§10.2`), concurrently and within each source's budget. Each *database*
   walks its own primary-key/foreign-key graph from the seed and returns the rows it reached,
   with the path, a relevance score, the entities the rows mention, and any *other vehicle*
   its neighbourhood points at (the owner's second registration, the previous owner's
   vehicle). The mediator never sees a table the source did not choose to describe.
3. **Accumulate.** Items are merged, de-duplicated, re-scored and trimmed to what is highly
   related to the query. A neighbouring vehicle strong enough to matter (a *bridge*) is itself
   federated in a second round — the step that carries context across databases, because no
   foreign key does — but its items are discounted by the bridge's own score, so the
   accumulation stays about the query and does not drift into the whole registry.
4. **Retrieve and integrate.** The accumulated context becomes weighted atoms (plates and
   identifiers are keys; people, organisations and places are names; query words are topical)
   and the document repository is searched with all of them at once. A document that cites a
   key the structured rows contain is *linked* to those rows and shown beside them; a document
   that only shares a name is *related*, and says so.

Nothing is learned and nothing is hidden: every score is a product of declared weights, every
atom that matched a document is listed with it, and a stopped registry appears as a
`no-response` row in the federation report rather than as a quiet absence of context.
"""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final

from common.context import ContextBridge, ContextEntity, ContextItem, ContextResponse
from common.descriptor import SourceDescriptor
from common.result import Answered, AnsweredEmpty, FailureReason, NoResponse, SourceResult
from documents.index import Index, alnum, build_index
from documents.search import Atom, Hit, search
from documents.store import DocumentSignature, RepositoryUnavailable, load_documents, signature
from mediator.catalog import SourceCatalog
from mediator.context_candidates import rank_candidates
from mediator.intent import ContextQuery, InvalidContextQuery, parse_context_query
from mediator.normalize import canon_vrn
from mediator.reformulate import NeedsIdentityResolution, exact_canonical, plate_literals

DEFAULT_ROUNDS: Final[int] = 2
MAX_BRIDGES: Final[int] = 3
BRIDGE_MIN_SCORE: Final[float] = 0.4
BRIDGE_DISCOUNT: Final[float] = 0.6
FINAL_FLOOR: Final[float] = 0.2
MAX_ITEMS: Final[int] = 120
MAX_ENTITIES: Final[int] = 60
MAX_ATOMS: Final[int] = 48
RELATED_ANCHORS: Final[frozenset[str]] = frozenset({"person", "organisation", "identifier"})
MIN_RELATED_ENTITIES: Final[int] = 2
"""A document that cites no key of the vehicle is *related* only if it names at least this many
distinct entities of the context (the same police station and the same insurer, say). One shared
city is a coincidence, not correlation."""
LINKED_LIMIT: Final[int] = 10
RELATED_LIMIT: Final[int] = 6
"""Documents are returned in two bands, each ranked on its own. A vehicle with a dozen notices
would otherwise fill every slot with documents that cite it and bury the ones that matter
*beyond* it — the bulletin about the same police station, the report on another claim by the
same insurer. Linked and related are different kinds of evidence and are not made to compete."""
CORROBORATION_BONUS: Final[float] = 0.15
SOURCE_ORDER: Final[tuple[str, ...]] = ("anpr", "insurance", "rto", "theft", "morth")

# How strongly each kind of context entity should steer document retrieval.
ENTITY_WEIGHT: Final[dict[str, float]] = {
    "identifier": 2.0,
    "person": 1.2,
    "organisation": 1.0,
    "place": 0.8,
    "status": 0.3,
}
QUERY_WORD_WEIGHT: Final[float] = 0.6
EXPANSION_WEIGHT: Final[float] = 0.3
PLATE_WEIGHT: Final[float] = 3.0
BRIDGE_PLATE_WEIGHT: Final[float] = 1.5


@dataclass(frozen=True)
class SourceCall:
    """One federated `/context` call and what came back — the tri-state, spelled out."""

    source_id: str
    round: int
    subject: str
    state: str
    """``answered`` · ``empty`` · ``incomplete`` · ``no-response`` · ``not-asked``."""

    latency_ms: float | None
    seeds: int = 0
    items: int = 0
    relations: tuple[str, ...] = ()
    reason: str = ""
    notes: tuple[str, ...] = ()


@dataclass
class Accumulated:
    items: list[dict[str, Any]] = field(default_factory=list)
    entities: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    bridges: dict[str, dict[str, Any]] = field(default_factory=dict)
    edges: list[dict[str, str]] = field(default_factory=list)


# ── document index cache ──────────────────────────────────────────────────────────────

_INDEX_CACHE: dict[Path, tuple[DocumentSignature, Index]] = {}


def document_index(app_root: Path) -> Index:
    """The in-memory index, rebuilt when the repository's files change."""
    fingerprint = signature(app_root)
    held = _INDEX_CACHE.get(app_root)
    if held is not None and held[0] == fingerprint:
        return held[1]
    index = build_index(load_documents(app_root))
    if signature(app_root) != fingerprint:
        raise RepositoryUnavailable("the document repository changed during this search; retry")
    _INDEX_CACHE[app_root] = (fingerprint, index)
    return index


# ── federation ───────────────────────────────────────────────────────────────────────


def _descriptors(
    catalog: SourceCatalog, descriptors: Mapping[str, SourceDescriptor] | None
) -> tuple[Mapping[str, SourceDescriptor], dict[str, NoResponse]]:
    if descriptors is not None:
        return descriptors, {}
    sources = catalog.source_ids
    if not sources:
        return {}, {}
    live: dict[str, SourceDescriptor] = {}
    failures: dict[str, NoResponse] = {}
    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        results = pool.map(catalog.fetch_descriptor, sources)
        for source_id, result in zip(sources, results, strict=True):
            if isinstance(result, Answered):
                live[source_id] = result.payload
            elif isinstance(result, NoResponse):
                failures[source_id] = result
    return live, failures


def _keys_for(canon_plates: Sequence[str], descriptor: SourceDescriptor) -> list[str]:
    keys: list[str] = []
    for canon in canon_plates:
        try:
            keys.extend(plate_literals(canon, descriptor.shared_key.plate_format))
        except NeedsIdentityResolution:
            continue
    return list(dict.fromkeys(keys))


def _federate(
    catalog: SourceCatalog,
    descriptors: Mapping[str, SourceDescriptor],
    descriptor_failures: Mapping[str, NoResponse],
    plates: Sequence[str],
    terms: Sequence[str],
    *,
    round_number: int,
    subject: str,
    hops: int,
    cap: int,
    floor: float,
) -> tuple[list[tuple[str, SourceResult[ContextResponse], list[str]]], list[SourceCall]]:
    """Ask every registered source, concurrently. A source with no seed is *not asked*."""
    asked: list[tuple[str, list[str]]] = []
    calls: list[SourceCall] = []
    for source_id in catalog.source_ids:
        failure = descriptor_failures.get(source_id)
        if failure is not None:
            call = _call_of(source_id, failure, round_number, subject)
            calls.append(replace(call, reason=f"descriptor unavailable: {call.reason}"))
            continue
        descriptor = descriptors.get(source_id)
        keys = _keys_for(plates, descriptor) if descriptor is not None else []
        # Sending just the topic words would seed rows unrelated to the named vehicle.
        if plates and not keys:
            calls.append(SourceCall(
                source_id, round_number, subject, "no-response", None,
                reason="no descriptor for planning a plate lookup",
            ))
            continue
        if not keys and not terms:
            calls.append(
                SourceCall(
                    source_id,
                    round_number,
                    subject,
                    "not-asked",
                    None,
                    reason="nothing to seed this source with: no key and no query word",
                )
            )
            continue
        asked.append((source_id, keys))
    results: list[tuple[str, SourceResult[ContextResponse], list[str]]] = []
    if asked:
        with ThreadPoolExecutor(max_workers=len(asked)) as pool:
            futures = [
                (
                    source_id,
                    keys,
                    pool.submit(
                        catalog.fetch_context,
                        source_id,
                        keys,
                        terms,
                        hops=hops,
                        cap=cap,
                        floor=floor,
                    ),
                )
                for source_id, keys in asked
            ]
            for source_id, keys, future in futures:
                results.append((source_id, future.result(), keys))
    for source_id, result, _keys in results:
        calls.append(_call_of(source_id, result, round_number, subject))
    calls.sort(key=lambda c: SOURCE_ORDER.index(c.source_id) if c.source_id in SOURCE_ORDER else 9)
    return results, calls


def _call_of(
    source_id: str, result: SourceResult[ContextResponse], round_number: int, subject: str
) -> SourceCall:
    latency = round(result.latency_ms)
    match result:
        case Answered(payload=payload):
            return SourceCall(
                source_id,
                round_number,
                subject,
                "incomplete" if payload.truncated else "answered",
                latency,
                seeds=payload.seed_count,
                items=len(payload.items),
                relations=payload.visited_relations,
                reason="source search was capped" if payload.truncated else "",
                notes=payload.notes,
            )
        case AnsweredEmpty():
            return SourceCall(
                source_id,
                round_number,
                subject,
                "empty",
                latency,
                reason="answered: this source holds no record for the query (not an outage)",
            )
        case NoResponse(reason=why, detail=detail):
            return SourceCall(
                source_id,
                round_number,
                subject,
                "no-response",
                latency,
                reason=f"{why.value}: {detail}"
                if why is not FailureReason.NOT_SUPPORTED
                else f"{why.value}: {detail} — not the same as holding no context",
            )
    raise AssertionError("unreachable")


# ── accumulation ─────────────────────────────────────────────────────────────────────


def _accumulate(
    acc: Accumulated,
    source_id: str,
    payload: ContextResponse,
    *,
    round_number: int,
    multiplier: float,
    origin: str,
    skip_plates: frozenset[str] = frozenset(),
    collect_bridges: bool = True,
) -> None:
    known = {(i["source_id"], i["address"]) for i in acc.items}
    for item in payload.items:
        if (source_id, item.address) in known:
            continue
        acc.items.append(_item_view(source_id, item, round_number, multiplier, origin))
    for edge in payload.edges:
        acc.edges.append(
            {
                "source_id": source_id,
                "from": edge.from_address,
                "to": edge.to_address,
                "via": edge.via,
            }
        )
    for entity in payload.entities:
        _merge_entity(acc, source_id, entity, multiplier, round_number)
    for bridge in payload.bridges if collect_bridges else ():
        try:
            canon = exact_canonical(bridge.plate)
        except NeedsIdentityResolution:
            continue
        if canon in skip_plates:
            continue  # a neighbour that points back at a vehicle already in the context
        held = acc.bridges.get(canon)
        view = _bridge_view(source_id, bridge, canon)
        if held is None or view["score"] > held["score"]:
            sources = set(held["sources"]) if held else set()
            acc.bridges[canon] = {**view, "sources": sorted(sources | {source_id})}
        else:
            held["sources"] = sorted({*held["sources"], source_id})


def _item_view(
    source_id: str, item: ContextItem, round_number: int, multiplier: float, origin: str
) -> dict[str, Any]:
    return {
        "source_id": source_id,
        "address": item.address,
        "relation": item.relation,
        "label": item.label,
        "key": item.key,
        "row": item.row,
        "hop": item.hop,
        "role": item.role,
        "via": list(item.via),
        "local_score": item.score,
        "score": round(item.score * multiplier, 4),
        "matched_terms": list(item.matched_terms),
        "round": round_number,
        "origin": origin,
    }


def _merge_entity(
    acc: Accumulated, source_id: str, entity: ContextEntity, multiplier: float, round_number: int
) -> None:
    key = (entity.kind, entity.value.casefold())
    score = round(entity.score * multiplier, 4)
    held = acc.entities.get(key)
    where = f"{source_id}.{entity.relation}.{entity.attribute}"
    if held is None:
        acc.entities[key] = {
            "kind": entity.kind,
            "value": entity.value,
            "score": score,
            "sources": [source_id],
            "origins": [where],
            "count": entity.count,
            "round": round_number,
        }
        return
    held["score"] = max(held["score"], score)
    held["count"] += entity.count
    held["round"] = min(held["round"], round_number)
    if source_id not in held["sources"]:
        held["sources"].append(source_id)
    if where not in held["origins"]:
        held["origins"].append(where)


def _bridge_view(source_id: str, bridge: ContextBridge, canon: str) -> dict[str, Any]:
    return {
        "plate": canon,
        "score": bridge.score,
        "via": list(bridge.via),
        "found_in": f"{source_id}.{bridge.relation}.{bridge.attribute}",
        "reason": bridge.reason,
        "sources": [source_id],
    }


def _finalise(acc: Accumulated) -> None:
    """Corroboration, floor and caps. Applied once, after every round."""
    for entity in acc.entities.values():
        extra = max(0, len(entity["sources"]) - 1)
        entity["score"] = round(min(1.0, entity["score"] * (1 + CORROBORATION_BONUS * extra)), 4)
    kept = [item for item in acc.items if item["score"] >= FINAL_FLOOR or item["role"] == "seed"]
    kept.sort(key=lambda i: (-i["score"], i["source_id"], i["address"]))
    acc.items[:] = kept[:MAX_ITEMS]
    kept_addresses = {(i["source_id"], i["address"]) for i in acc.items}
    acc.edges[:] = [
        e
        for e in acc.edges
        if (e["source_id"], e["from"]) in kept_addresses
        and (e["source_id"], e["to"]) in kept_addresses
    ]


# ── atoms ────────────────────────────────────────────────────────────────────────────


def build_atoms(
    query: ContextQuery,
    acc: Accumulated,
    descriptors: Mapping[str, SourceDescriptor],
    followed: Sequence[str],
) -> tuple[list[Atom], dict[tuple[str, str], list[tuple[str, str]]]]:
    """The context as retrieval atoms, plus which structured rows each *key* atom came from."""
    atoms: list[Atom] = []
    owners: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for plate in query.plates:
        atoms.append(Atom("plate", plate, PLATE_WEIGHT, "query", direct=True))
        owners[("plate", alnum(plate))] = _plate_rows(acc, plate, descriptors)
    for plate in followed:
        bridge = acc.bridges[plate]
        atoms.append(
            Atom(
                "plate",
                plate,
                round(BRIDGE_PLATE_WEIGHT * bridge["score"], 3),
                f"bridge:{bridge['found_in']}",
            )
        )
    for entity in sorted(acc.entities.values(), key=lambda e: -e["score"]):
        kind = entity["kind"]
        weight = ENTITY_WEIGHT.get(kind, 0.3) * entity["score"]
        if weight < 0.05:
            continue
        origin = entity["origins"][0]
        if kind == "identifier":
            rows = _identifier_rows(acc, entity)
            atoms.append(
                Atom("identifier", entity["value"], round(weight, 3), origin, bool(rows), kind)
            )
            if rows:
                key = ("identifier", alnum(entity["value"]))
                owners.setdefault(key, []).extend(rows)
        elif kind == "status":
            atoms.append(Atom("word", entity["value"], round(weight, 3), origin))
        else:
            atoms.append(Atom("phrase", entity["value"], round(weight, 3), origin, False, kind))
    for word in query.words:
        atoms.append(Atom("word", word, QUERY_WORD_WEIGHT, "query"))
    for word in query.expansions:
        atoms.append(Atom("word", word, EXPANSION_WEIGHT, "thesaurus"))
    atoms.sort(key=lambda a: (-a.weight, a.kind, a.text))
    return atoms[:MAX_ATOMS], owners


def _identifier_rows(acc: Accumulated, entity: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Retained round-one rows that supplied this identifier in a declared field."""
    origins = set(entity["origins"])
    value = entity["value"].casefold()
    return [
        (item["source_id"], item["address"])
        for item in acc.items
        if item["round"] == 1 and any(
            f"{item['source_id']}.{item['relation']}.{field}" in origins
            and raw is not None and str(raw).strip().casefold() == value
            for field, raw in item["row"].items()
        )
    ]


def _plate_rows(
    acc: Accumulated, plate: str, descriptors: Mapping[str, SourceDescriptor]
) -> list[tuple[str, str]]:
    """The seed rows a document citing the plate is *about* — at most two per relation.

    A vehicle has nine camera reads; a document that cites its plate is about the vehicle, not
    about all nine reads, so linking it to every one would bury the registration, the policy
    and the FIR it actually describes.
    """
    taken: dict[tuple[str, str], int] = {}
    rows: list[tuple[str, str]] = []
    for item in acc.items:
        if item["round"] != 1 or item["role"] != "seed":
            continue
        descriptor = descriptors.get(item["source_id"])
        if descriptor is None:
            continue
        key = descriptor.shared_key
        if item["relation"] not in key.relations:
            continue
        if canon_vrn(item["row"].get(key.attribute)) != plate:
            continue
        slot = (item["source_id"], item["relation"])
        if taken.get(slot, 0) >= 2:
            continue
        taken[slot] = taken.get(slot, 0) + 1
        rows.append((item["source_id"], item["address"]))
    return rows


# ── the whole pipeline ───────────────────────────────────────────────────────────────


def discover_context(
    app_root: Path,
    text: str,
    *,
    catalog: SourceCatalog | None = None,
    descriptors: Mapping[str, SourceDescriptor] | None = None,
    rounds: int = DEFAULT_ROUNDS,
    hops: int = 3,
    row_cap: int = 60,
    min_score: float = 0.3,
    with_documents: bool = True,
) -> dict[str, Any]:
    """Run the four steps for one query line and return the integrated document."""
    started = time.monotonic()
    query = parse_context_query(text)
    held_catalog = catalog if catalog is not None else SourceCatalog.from_app(app_root)
    held_descriptors, descriptor_failures = _descriptors(held_catalog, descriptors)
    acc = Accumulated()
    calls: list[SourceCall] = []

    first, first_calls = _federate(
        held_catalog,
        held_descriptors,
        descriptor_failures,
        query.plates,
        query.terms,
        round_number=1,
        subject=", ".join(query.plates) or "query words",
        hops=hops,
        cap=row_cap,
        floor=min_score,
    )
    calls.extend(first_calls)
    for source_id, result, _keys in first:
        if isinstance(result, Answered):
            _accumulate(
                acc,
                source_id,
                result.payload,
                round_number=1,
                multiplier=1.0,
                origin="query",
                skip_plates=frozenset(query.plates),
            )

    followed: list[str] = []
    if rounds >= 2:
        known = set(query.plates)
        ranked = sorted(acc.bridges.values(), key=lambda b: (-b["score"], b["plate"]))
        for bridge in ranked:
            if len(followed) >= MAX_BRIDGES:
                break
            if bridge["plate"] in known or bridge["score"] < BRIDGE_MIN_SCORE:
                continue
            multiplier = round(BRIDGE_DISCOUNT * bridge["score"], 4)
            second, second_calls = _federate(
                held_catalog,
                held_descriptors,
                descriptor_failures,
                [bridge["plate"]],
                query.words,
                round_number=2,
                subject=bridge["plate"],
                hops=2,
                cap=max(10, row_cap // 2),
                floor=0.4,
            )
            calls.extend(second_calls)
            for source_id, result, _keys in second:
                if isinstance(result, Answered):
                    _accumulate(
                        acc,
                        source_id,
                        result.payload,
                        round_number=2,
                        multiplier=multiplier,
                        origin=f"bridge {bridge['plate']} (via {bridge['found_in']})",
                        # One hop across databases is the bound: a neighbour's neighbours are
                        # not followed, so they are not reported as if they had been.
                        collect_bridges=False,
                    )
            followed.append(bridge["plate"])
            known.add(bridge["plate"])
    _finalise(acc)

    atoms, owners = build_atoms(query, acc, held_descriptors, followed)
    documents = _documents(app_root, atoms, owners, query.document_topics) if with_documents else {
        "state": "not-run",
        "reason": "document retrieval was not requested",
        "hits": [],
        "atoms": [],
    }
    integrated = _integrated(acc, documents)
    candidate_index = None
    if with_documents:
        with suppress(RepositoryUnavailable):
            candidate_index = document_index(app_root)
    candidates = rank_candidates(query, acc.items, held_descriptors, candidate_index)

    answered = [c for c in calls if c.state in {"answered", "empty"}]
    asked = [c for c in calls if c.state != "not-asked"]
    return {
        "query": {
            "raw": query.raw,
            "plates": list(query.plates),
            "words": list(query.words),
            "expansions": list(query.expansions),
            "unresolved": list(query.unresolved),
        },
        "federation": {
            "calls": [_call_dict(c) for c in calls],
            "bridges_followed": followed,
            "rounds": 2 if followed else 1,
            "completeness": round(len(answered) / len(asked), 2) if asked else 0.0,
            "silent": sorted({c.source_id for c in calls if c.state == "no-response"}),
            "incomplete": sorted({c.source_id for c in calls if c.state == "incomplete"}),
        },
        "context": {
            "items": acc.items,
            "edges": acc.edges,
            "entities": sorted(acc.entities.values(), key=lambda e: -e["score"])[:MAX_ENTITIES],
            "bridges": sorted(acc.bridges.values(), key=lambda b: -b["score"]),
            "by_source": _by_source(acc),
            "summary": _summary(acc),
        },
        "documents": documents,
        "candidates": candidates,
        "integrated": integrated,
        "wall_ms": round((time.monotonic() - started) * 1000),
    }


def _call_dict(call: SourceCall) -> dict[str, Any]:
    return {
        "source_id": call.source_id,
        "round": call.round,
        "subject": call.subject,
        "state": call.state,
        "latency_ms": call.latency_ms,
        "seeds": call.seeds,
        "reached": call.items,
        "relations": list(call.relations),
        "reason": call.reason,
        "notes": list(call.notes),
    }


def _summary(acc: Accumulated) -> dict[str, Any]:
    """How focused the accumulated context is: where it came from and how relevant it is."""
    own = [i["score"] for i in acc.items if i["round"] == 1]
    neighbour = [i["score"] for i in acc.items if i["round"] == 2]
    scores = own + neighbour
    return {
        "rows": len(scores),
        "own": len(own),
        "neighbour": len(neighbour),
        "mean_score": round(sum(scores) / len(scores), 3) if scores else 0.0,
        "own_mean_score": round(sum(own) / len(own), 3) if own else 0.0,
        "neighbour_mean_score": round(sum(neighbour) / len(neighbour), 3) if neighbour else 0.0,
        "floor": FINAL_FLOOR,
        "cap": MAX_ITEMS,
    }


def _by_source(acc: Accumulated) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for item in acc.items:
        entry = out.setdefault(item["source_id"], {"items": 0, "relations": {}})
        entry["items"] += 1
        entry["relations"][item["relation"]] = entry["relations"].get(item["relation"], 0) + 1
    return out


def _documents(
    app_root: Path,
    atoms: Sequence[Atom],
    owners: Mapping[tuple[str, str], Sequence[tuple[str, str]]],
    topic_terms: frozenset[str],
) -> dict[str, Any]:
    atom_view = [
        {
            "kind": a.kind,
            "text": a.text,
            "weight": a.weight,
            "origin": a.origin,
            "direct": a.direct,
        }
        for a in atoms
    ]
    try:
        index = document_index(app_root)
    except RepositoryUnavailable as exc:
        return {"state": "unavailable", "reason": str(exc), "hits": [], "atoms": atom_view}
    ranked = search(
        index,
        atoms,
        limit=index.size,
        min_entities=MIN_RELATED_ENTITIES,
        anchor_entities=RELATED_ANCHORS,
        topic_terms=topic_terms,
    )
    hits = [h for h in ranked if h.linked][:LINKED_LIMIT] + [
        h for h in ranked if not h.linked
    ][:RELATED_LIMIT]
    return {
        "state": "answered" if hits else "empty",
        "repository": {"documents": index.size},
        "atoms": atom_view,
        "hits": [_hit_view(hit, owners) for hit in hits],
    }


def _hit_view(
    hit: Hit, owners: Mapping[tuple[str, str], Sequence[tuple[str, str]]]
) -> dict[str, Any]:
    linked_to: list[str] = []
    for match in hit.matches:
        if match.specific:
            for source_id, address in owners.get(
                (match.atom.kind, alnum(match.atom.text)),
                (),
            ):
                label = f"{source_id}:{address}"
                if label not in linked_to:
                    linked_to.append(label)
    doc = hit.document
    return {
        "doc_id": doc.doc_id,
        "doc_type": doc.doc_type,
        "title": doc.title,
        "issued_by": doc.issued_by,
        "published_on": doc.published_on.isoformat(),
        "score": hit.score,
        "coverage": hit.coverage,
        "linked": hit.linked,
        "link": "linked" if hit.linked else "related",
        "why": [
            {
                "kind": m.atom.kind,
                "text": m.atom.text,
                "origin": m.atom.origin,
                "weight": m.atom.weight,
                "count": m.count,
                "document_frequency": m.document_frequency,
                "contribution": m.contribution,
            }
            for m in hit.matches
        ],
        "snippets": [s.html for s in hit.snippets],
        "linked_rows": linked_to,
    }


def _integrated(acc: Accumulated, documents: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Structured rows with the documents that cite them, side by side."""
    by_row: dict[str, list[str]] = {}
    for hit in documents.get("hits", []):
        for label in hit["linked_rows"]:
            by_row.setdefault(label, []).append(hit["doc_id"])
    out: list[dict[str, Any]] = []
    for item in acc.items:
        label = f"{item['source_id']}:{item['address']}"
        docs = by_row.get(label)
        if docs:
            out.append(
                {
                    "source_id": item["source_id"],
                    "address": item["address"],
                    "label": item["label"],
                    "score": item["score"],
                    "documents": docs,
                }
            )
    return out


def format_context(document: Mapping[str, Any]) -> str:
    """Operator text for `python -m mediator.context`."""
    lines: list[str] = []
    query = document["query"]
    lines.append(f"query  {query['raw']!r}")
    lines.append(f"  plates {query['plates'] or '-'}  words {query['words'] or '-'}")
    if query["expansions"]:
        lines.append(f"  thesaurus added {query['expansions']}")
    fed = document["federation"]
    lines.append("")
    lines.append(f"federation  (completeness {fed['completeness']:.2f}, rounds {fed['rounds']})")
    for call in fed["calls"]:
        extra = f"  {call['reason']}" if call["reason"] else ""
        lines.append(
            f"  r{call['round']} {call['source_id']:<10}{call['state']:<12}"
            f"seeds={call['seeds']:<3} reached={call['reached']:<3} "
            f"{','.join(call['relations'])}{extra}"
        )
    ctx = document["context"]
    lines.append("")
    lines.append(f"context  {len(ctx['items'])} items from {len(ctx['by_source'])} databases")
    for item in ctx["items"][:25]:
        lines.append(
            f"  {item['score']:.2f} r{item['round']} {item['source_id']:<9} "
            f"hop{item['hop']} {item['role']:<7} {item['label'][:78]}"
        )
    if ctx["bridges"]:
        names = ", ".join(f"{b['plate']}({b['score']:.2f})" for b in ctx["bridges"][:6])
        lines.append(f"  bridges: {names}")
    docs = document["documents"]
    lines.append("")
    lines.append(f"documents  [{docs['state']}]  {len(docs['hits'])} integrated")
    for hit in docs["hits"][:10]:
        lines.append(f"  {hit['score']:7.2f} {hit['link']:<8} {hit['doc_id']} {hit['title'][:70]}")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser(prog="python -m mediator.context")
    parser.add_argument("--q", required=True, help="a plate, a name or a topic")
    parser.add_argument("--json", action="store_true", help="the full document as JSON")
    parser.add_argument("--rounds", type=int, default=DEFAULT_ROUNDS)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        document = discover_context(args.root, args.q, rounds=args.rounds)
    except InvalidContextQuery as exc:
        parser.error(str(exc))
    sys.stdout.write(
        json.dumps(document, indent=2) + "\n" if args.json else format_context(document)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

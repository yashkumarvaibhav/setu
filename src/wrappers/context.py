"""Local context discovery: walk one source's own PK/FK graph from a seed (Part C).

This is the engine behind `GET /context` on every wrapper. It is generic on purpose: it is
written against `WrapperSource.descriptor()` (the declared relations, keys and foreign keys)
and `WrapperSource.query()` (the bounded predicate vocabulary of `§10.4`), so the same
algorithm serves a SQLite file, a MariaDB database, a PostgreSQL database and a directory of
JSON documents without any dialect knowledge — a wrapper's engine can still be swapped
without this module changing (`§4.7`).

The walk
--------
1. **Seed.** Rows that carry the query's shared-key literals (every relation the descriptor
   lists under `shared_key.relations`) are hop 0, score 1. Query words additionally seed
   *dimension* relations a source opts in (owners, insurers, cameras), by a bounded scan.
2. **Expand.** From every reached row, follow each declared foreign key *up* to the parent
   row, and every declared reference *down* to the child rows. A child reached through a
   parent that was itself reached from a child is a **sibling** — the owner's other
   registration, the policy's other claims. Each step multiplies the score by that step's
   weight, so relevance decays with graph distance and the decay is visible in `via`.
   A sibling is a *bridge* to another entity and is not expanded further: its own
   neighbourhood is discovered by asking every source about it, which is the mediator's job.
3. **Guard hubs.** A dimension row that thousands of facts point at (a camera, an insurer) is
   not expanded into its children — one vehicle's passing a camera does not make the
   camera's whole traffic relevant — unless a child contains a query word.
4. **Rank and trim.** Rows below `min_score` are dropped, the best `row_cap` are kept (seeds
   always), and the entities and neighbouring vehicles the kept rows mention are extracted.

Every number is a product of declared weights and a word-overlap boost; nothing is learned,
so any score can be reproduced from the path printed beside it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from common.context import (
    ContextBridge,
    ContextEdge,
    ContextEntity,
    ContextItem,
    ContextRequest,
    ContextResponse,
    ContextSpec,
    RelationContext,
    Role,
)
from common.descriptor import RelationDescriptor, SourceDescriptor
from common.query import (
    MAX_IN_VALUES,
    Cell,
    EqualityPredicate,
    MembershipPredicate,
    PredicateValue,
    QueryRequest,
)
from wrappers.source import SourceUnavailable, UnknownRelation, WrapperSource

# Per-edge weights. Going *up* to a parent describes the entity the row belongs to (the
# owner of a registration, the insurer of a policy) and loses little; going *down* to a
# child finds more facts about the same entity; crossing to a sibling is a wider claim.
WEIGHT_UP = 0.85
WEIGHT_DOWN = 0.8
WEIGHT_SIBLING = 0.55
SEED_TERM_SCORE = 0.9
SEED_TERM_CAP = 12
"""At most this many rows of one dimension relation are seeded from query words — the ones
that match the most words. A name the user typed picks out the person; a city picks out a
bounded sample of the people in it, with a note saying so."""
TERM_BOOST = 0.25
HUB_LIMIT = 40
"""A parent with more children than this is a hub (a camera, an insurer). Its children are
admitted only when they contain a query word."""

TOKEN_RE = re.compile(r"[a-z0-9]+")
MAX_KEYS_PER_CALL = MAX_IN_VALUES


def tokens(value: object) -> frozenset[str]:
    """Lower-case alphanumeric words of a cell. Numbers keep their digits."""
    if value is None:
        return frozenset()
    return frozenset(TOKEN_RE.findall(str(value).lower()))


def address_of(relation: str, key: Mapping[str, Cell]) -> str:
    parts = ",".join(f"{name}={value}" for name, value in sorted(key.items()))
    return f"{relation}[{parts}]"


@dataclass
class _Node:
    relation: str
    key: dict[str, Cell]
    row: dict[str, Cell]
    hop: int
    role: Role
    path_score: float
    via: tuple[str, ...]
    came_up: bool
    """True if the last step was *up* to a parent; a following *down* step is a sibling."""

    matched: tuple[str, ...] = ()

    @property
    def address(self) -> str:
        return address_of(self.relation, self.key)


@dataclass
class _Walk:
    descriptor: SourceDescriptor
    spec: ContextSpec
    request: ContextRequest
    source: WrapperSource
    nodes: dict[str, _Node] = field(default_factory=dict)
    edges: list[ContextEdge] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    truncated: bool = False

    def relation(self, name: str) -> RelationDescriptor:
        return self.descriptor.relation(name)

    def key_of(self, relation: str, row: Mapping[str, Cell]) -> dict[str, Cell]:
        return {name: row[name] for name in self.relation(relation).primary_key}

    def query_in(
        self, relation: str, attribute: str, values: Sequence[Cell]
    ) -> tuple[list[dict[str, Cell]], int]:
        """Rows of `relation` whose `attribute` is in `values`, batched to the IN bound."""
        wanted: list[PredicateValue] = [
            v for v in dict.fromkeys(values) if v is not None and v != ""
        ]
        rows: list[dict[str, Cell]] = []
        matched = 0
        for start in range(0, len(wanted), MAX_KEYS_PER_CALL):
            batch = tuple(wanted[start : start + MAX_KEYS_PER_CALL])
            predicate = (
                EqualityPredicate(attribute=attribute, value=batch[0])
                if len(batch) == 1
                else MembershipPredicate(attribute=attribute, values=batch)
            )
            answer = self.source.query(QueryRequest(relation=relation, predicates=(predicate,)))
            rows.extend(dict(row) for row in answer.rows)
            matched += answer.matched_row_count
        return rows, matched

    def matched_terms(self, relation: str, row: Mapping[str, Cell]) -> tuple[str, ...]:
        if not self.request.terms:
            return ()
        names = {a.name for a in self.relation(relation).attributes}
        words: set[str] = set()
        for name, value in row.items():
            if name in names:
                words |= tokens(value)
        return tuple(term for term in self.request.terms if term in words)

    def admit(
        self,
        relation: str,
        row: Mapping[str, Cell],
        *,
        hop: int,
        role: Role,
        path_score: float,
        via: tuple[str, ...],
        came_up: bool,
        parent: _Node | None,
    ) -> _Node | None:
        """Record a reached row once; a second arrival adds an edge but no duplicate."""
        key = self.key_of(relation, row)
        address = address_of(relation, key)
        if address in self.nodes:
            if parent is not None:
                self.edges.append(
                    ContextEdge(from_address=parent.address, to_address=address, via=via[-1])
                )
            return None
        node = _Node(
            relation=relation,
            key=key,
            row=dict(row),
            hop=hop,
            role=role,
            path_score=path_score,
            via=via,
            came_up=came_up,
            matched=self.matched_terms(relation, row),
        )
        self.nodes[address] = node
        if parent is not None:
            self.edges.append(
                ContextEdge(from_address=parent.address, to_address=address, via=via[-1])
            )
        return node


def _edge_label(
    child_relation: str, child_attr: str, parent_relation: str, parent_attr: str
) -> str:
    return f"{child_relation}.{child_attr} → {parent_relation}.{parent_attr}"


def discover(
    source: WrapperSource,
    spec: ContextSpec,
    request: ContextRequest,
) -> ContextResponse:
    """The whole discovery for one source. Raises `SourceUnavailable` if the store is down."""
    descriptor = source.descriptor()
    walk = _Walk(descriptor=descriptor, spec=spec, request=request, source=source)
    seeds = _seed(walk)
    if not seeds:
        return ContextResponse(
            source_id=descriptor.source_id,
            schema_version=descriptor.schema_version,
            seed_count=0,
            notes=(
                "no row in this source carries the query's key or matches its words — "
                "an answer (this source holds no record), not a failure",
            ),
        )
    frontier = list(seeds)
    for _hop in range(1, request.max_hops + 1):
        reached = _expand_up(walk, frontier) + _expand_down(walk, frontier)
        if not reached:
            break
        frontier = reached
    return _finish(walk)


def _seed(walk: _Walk) -> list[_Node]:
    request, descriptor = walk.request, walk.descriptor
    seeds: list[_Node] = []
    shared = descriptor.shared_key
    if request.keys:
        for relation in shared.relations:
            rows, _ = walk.query_in(relation, shared.attribute, request.keys)
            for row in rows:
                node = walk.admit(
                    relation,
                    row,
                    hop=0,
                    role="seed",
                    path_score=1.0,
                    via=(),
                    came_up=False,
                    parent=None,
                )
                if node is not None:
                    seeds.append(node)
    if request.terms:
        for relation_name, context in walk.spec.items():
            if not context.seed_terms:
                continue
            answer = walk.source.query(QueryRequest(relation=relation_name))
            if answer.truncated:
                walk.notes.append(
                    f"{relation_name}: word seeding scanned a truncated relation "
                    f"({len(answer.rows)} of {answer.matched_row_count} rows)"
                )
            candidates: list[tuple[int, str, dict[str, Cell], list[str]]] = []
            for row in answer.rows:
                words: set[str] = set()
                for attribute in context.seed_terms:
                    words |= tokens(row.get(attribute))
                hit = [term for term in request.terms if term in words]
                if hit:
                    candidates.append(
                        (len(hit), address_of(relation_name, walk.key_of(relation_name, row)),
                         row, hit)
                    )
            if not candidates:
                continue
            best = max(count for count, _address, _row, _hit in candidates)
            chosen = sorted(
                (c for c in candidates if c[0] == best), key=lambda c: c[1]
            )
            if len(chosen) > SEED_TERM_CAP:
                walk.notes.append(
                    f"{relation_name}: {len(chosen)} rows match {best} query word(s); "
                    f"seeded the first {SEED_TERM_CAP}"
                )
                chosen = chosen[:SEED_TERM_CAP]
            for count, _address, row, hit in chosen:
                node = walk.admit(
                    relation_name,
                    row,
                    hop=0,
                    role="seed",
                    path_score=SEED_TERM_SCORE if count >= 2 else SEED_TERM_SCORE - 0.1,
                    via=(),
                    came_up=False,
                    parent=None,
                )
                if node is not None:
                    node.matched = tuple(hit)
                    seeds.append(node)
    return seeds


def _expand_up(walk: _Walk, frontier: Sequence[_Node]) -> list[_Node]:
    """Follow each declared foreign key from a reached row to its parent row."""
    reached: list[_Node] = []
    by_edge: dict[tuple[str, str, str, str], list[_Node]] = {}
    for node in frontier:
        if node.role == "sibling":
            continue  # a sibling is a bridge to another vehicle, not a place to keep digging
        for declared in walk.relation(node.relation).attributes:
            target = declared.references
            if target is None or node.row.get(declared.name) in (None, ""):
                continue
            by_edge.setdefault(
                (node.relation, declared.name, target.relation, target.attribute), []
            ).append(node)
    for (relation, fk_name, parent_relation, parent_attribute), nodes in by_edge.items():
        values = [n.row[fk_name] for n in nodes]
        rows, _ = walk.query_in(parent_relation, parent_attribute, values)
        index = {row[parent_attribute]: row for row in rows}
        label = _edge_label(relation, fk_name, parent_relation, parent_attribute)
        for node in nodes:
            row = index.get(node.row[fk_name])
            if row is None:
                continue
            created = walk.admit(
                parent_relation,
                row,
                hop=node.hop + 1,
                role="parent",
                path_score=node.path_score * WEIGHT_UP,
                via=(*node.via, label),
                came_up=True,
                parent=node,
            )
            if created is not None:
                reached.append(created)
    return reached


def _referrers(descriptor: SourceDescriptor, relation: str) -> list[tuple[str, str, str]]:
    """Every (child relation, child attribute, referenced attribute) pointing at `relation`."""
    found: list[tuple[str, str, str]] = []
    for candidate in descriptor.relations:
        for attribute in candidate.attributes:
            target = attribute.references
            if target is not None and target.relation == relation:
                found.append((candidate.name, attribute.name, target.attribute))
    return found


def _expand_down(walk: _Walk, frontier: Sequence[_Node]) -> list[_Node]:
    """Follow each declared reference from a reached row to the rows that point at it."""
    reached: list[_Node] = []
    groups: dict[tuple[str, str, str, str], list[_Node]] = {}
    for node in frontier:
        if node.role == "sibling":
            continue
        for child, child_attr, parent_attr in _referrers(walk.descriptor, node.relation):
            if node.row.get(parent_attr) in (None, ""):
                continue
            groups.setdefault((node.relation, parent_attr, child, child_attr), []).append(node)
    for (parent_relation, parent_attr, child, child_attr), nodes in groups.items():
        declared_hub = walk.spec.get(parent_relation, RelationContext()).hub
        if declared_hub and not walk.request.terms:
            # Nothing could admit a hub's child without a query word, so do not even fetch
            # them: a camera's 300 reads would be read, shipped and thrown away.
            walk.notes.append(
                f"hub: {len(nodes)} {parent_relation} row(s) are declared hubs; their {child} "
                f"rows were not fetched (no query word could admit them)"
            )
            continue
        values = [n.row[parent_attr] for n in nodes]
        rows, _matched = walk.query_in(child, child_attr, values)
        per_parent: dict[Cell, int] = {}
        for row in rows:
            per_parent[row.get(child_attr)] = per_parent.get(row.get(child_attr), 0) + 1
        label = _edge_label(child, child_attr, parent_relation, parent_attr)
        owner: dict[Cell, list[_Node]] = {}
        for node in nodes:
            owner.setdefault(node.row[parent_attr], []).append(node)
        hubs: set[Cell] = set()
        for row in rows:
            value = row.get(child_attr)
            is_hub = declared_hub or per_parent[value] > HUB_LIMIT
            for node in owner.get(value, []):
                words = walk.matched_terms(child, row)
                if is_hub and not words:
                    hubs.add(value)
                    continue
                sibling = node.came_up
                weight = WEIGHT_SIBLING if sibling else WEIGHT_DOWN
                role: Role = "sibling" if sibling else "child"
                created = walk.admit(
                    child,
                    row,
                    hop=node.hop + 1,
                    role=role,
                    path_score=node.path_score * weight,
                    via=(*node.via, label),
                    came_up=False,
                    parent=node,
                )
                if created is not None:
                    reached.append(created)
        if hubs:
            sizes = sorted(per_parent[value] for value in hubs)
            spread = f"{sizes[0]}" if sizes[0] == sizes[-1] else f"{sizes[0]}-{sizes[-1]}"
            walk.notes.append(
                f"hub: {len(hubs)} {parent_relation} row(s) point at {spread} {child} rows "
                f"each via {child}.{child_attr}; only rows containing a query word were admitted"
            )
    return reached


def _score(walk: _Walk, node: _Node) -> float:
    boost = 1.0
    if walk.request.terms and node.matched:
        boost += TERM_BOOST * len(node.matched) / len(walk.request.terms) + 0.1
    return round(min(1.0, node.path_score * boost), 4)


def _label(context: RelationContext, relation: str, row: Mapping[str, Cell]) -> str:
    attributes = context.label or tuple(list(row)[:3])
    pieces = [str(row[name]) for name in attributes if row.get(name) not in (None, "")]
    text = " · ".join(pieces) if pieces else relation
    return f"{relation}: {text}"[:300]


def _finish(walk: _Walk) -> ContextResponse:
    request = walk.request
    scored = [(node, _score(walk, node)) for node in walk.nodes.values()]
    kept = [pair for pair in scored if pair[0].role == "seed" or pair[1] >= request.min_score]
    dropped = len(scored) - len(kept)
    kept.sort(key=lambda pair: (pair[0].role != "seed", -pair[1], pair[0].address))
    if len(kept) > request.row_cap:
        walk.truncated = True
        walk.notes.append(
            f"row cap {request.row_cap} reached; {len(kept) - request.row_cap} lower-scored "
            f"rows were not returned"
        )
        kept = kept[: request.row_cap]
    if dropped:
        walk.notes.append(f"{dropped} row(s) fell below the relevance floor {request.min_score}")

    seed_literals = {str(key).strip().lower() for key in request.keys}
    items: list[ContextItem] = []
    for node, score in kept:
        context = walk.spec.get(node.relation, RelationContext())
        items.append(
            ContextItem(
                relation=node.relation,
                key=node.key,
                label=_label(context, node.relation, node.row),
                row=node.row,
                hop=node.hop,
                role=node.role,
                via=node.via,
                score=score,
                matched_terms=node.matched,
            )
        )
    kept_addresses = {item.address for item in items}
    edges = tuple(
        edge
        for edge in walk.edges
        if edge.from_address in kept_addresses and edge.to_address in kept_addresses
    )
    return ContextResponse(
        source_id=walk.descriptor.source_id,
        schema_version=walk.descriptor.schema_version,
        seed_count=sum(1 for node in walk.nodes.values() if node.role == "seed"),
        items=tuple(items),
        edges=edges,
        entities=_entities(walk.spec, items),
        bridges=_bridges(walk.spec, items, seed_literals),
        notes=tuple(walk.notes),
        truncated=walk.truncated,
        visited_relations=tuple(sorted({item.relation for item in items})),
    )


def _entities(spec: ContextSpec, items: Iterable[ContextItem]) -> tuple[ContextEntity, ...]:
    best: dict[tuple[str, str], ContextEntity] = {}
    for item in items:
        context = spec.get(item.relation)
        if context is None:
            continue
        for attribute, kind in context.entities.items():
            value = item.row.get(attribute)
            if value in (None, ""):
                continue
            text = str(value).strip()
            key = (kind, text.casefold())
            held = best.get(key)
            if held is None:
                best[key] = ContextEntity(
                    kind=kind,
                    value=text[:200],
                    relation=item.relation,
                    attribute=attribute,
                    score=item.score,
                )
            else:
                best[key] = held.model_copy(
                    update={"score": max(held.score, item.score), "count": held.count + 1}
                )
    return tuple(sorted(best.values(), key=lambda e: (-e.score, e.kind, e.value)))


def _bridges(
    spec: ContextSpec, items: Iterable[ContextItem], seed_literals: set[str]
) -> tuple[ContextBridge, ...]:
    """Plates the neighbourhood mentions that the query did not name."""
    found: dict[str, ContextBridge] = {}
    for item in items:
        context = spec.get(item.relation)
        if context is None:
            continue
        for attribute in context.plates:
            value = item.row.get(attribute)
            if value in (None, ""):
                continue
            plate = str(value)
            if plate.strip().lower() in seed_literals:
                continue
            held = found.get(plate)
            if held is None or item.score > held.score:
                found[plate] = ContextBridge(
                    plate=plate,
                    relation=item.relation,
                    attribute=attribute,
                    score=item.score,
                    via=item.via,
                    reason=f"reached through {len(item.via)} foreign-key step(s)",
                )
    return tuple(sorted(found.values(), key=lambda b: (-b.score, b.plate)))


__all__ = ["HUB_LIMIT", "SourceUnavailable", "UnknownRelation", "address_of", "discover", "tokens"]

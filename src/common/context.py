"""`GET /context` — what one source can say about the *neighbourhood* of a query (Part C).

Part A answers a question about one vehicle by asking five sources for the rows that carry
its plate. Part C asks a wider question: given what the user asked, what else do the
sources know that bears on it? Each registry answers that for itself, from its own
foreign-key graph, and never reaches another registry — the mediator accumulates.

Three rules shape the contract.

**A source describes its own neighbourhood and nothing else.** The seed is the user's query
as this source can read it: shared-key literals in the source's own spelling, or the query's
words when no keys are provided. From the seed rows the source walks its *declared*
primary-key/foreign-key edges up to parents, down to children, and across to siblings through
a shared parent, and reports every row it
reached with the path that reached it. No cross-source reference exists to follow, which is
the same isolation `§4` already enforces for `/query`.

**Relevance is computed where the evidence is, and is explainable.** Every item carries a
score that is a product of per-edge weights along its path and a boost for query words it
contains, plus the path itself. Nothing is scored by a learned model, so a reviewer can
reproduce any number from the edges listed beside it.

**Silence is not emptiness.** A wrapper that cannot reach its store answers 503, never an
empty context (`§14.2`). A complete search that matched nothing reports zero seeds.
A bounded search can report zero seeds and the truncation that prevented a complete search.

The operation is JSON on every wrapper, like `/health` and `/records`: it is an enrichment
operation consumed by the mediator and operator tools, and nesting rows, edges and entities
does not fit a CSV body. The four federated data operations keep their per-source wire
formats (`D-003`).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Literal, Self

from pydantic import Field, model_validator

from common.descriptor import SourceDescriptor
from common.model import ContractModel, Identifier
from common.query import MAX_IN_VALUES, Cell

# The extension relations Part C adds to each source. They are reached by foreign-key
# traversal from the Part A relations and are deliberately *not* part of the seven-view
# global schema, the schema matcher's input, or the record-matching snapshots: they extend
# what a source knows, not what the integrated vehicle *is*.
CONTEXT_RELATIONS: Final[Mapping[str, frozenset[str]]] = {
    "anpr": frozenset({"speed_violation", "violation_notice"}),
    "insurance": frozenset({"surveyor", "claim_assessment"}),
    "rto": frozenset({"ownership_transfer"}),
    "theft": frozenset({"theft_investigation", "recovery_event", "scrap_inspection"}),
    "morth": frozenset({"officer", "case_action", "challan_payment"}),
}

def core_view(descriptor: SourceDescriptor) -> SourceDescriptor:
    """The descriptor without the Part C extension relations.

    The schema matcher, the correspondence ledger and the seven GAV views are Part A's
    contract: they relate what a source says a *vehicle* is to the global schema, and their
    published precision, recall and review counts were measured over the Part A relations. The
    extension relations extend what a source knows *around* a vehicle and are reached by
    foreign-key traversal, so they are deliberately outside that input. Subsetting a valid
    descriptor cannot break it: extension relations only ever reference Part A keys or each
    other, never the reverse.
    """
    hidden = CONTEXT_RELATIONS.get(descriptor.source_id, frozenset())
    if not hidden:
        return descriptor
    kept = tuple(r for r in descriptor.relations if r.name not in hidden)
    return descriptor.model_copy(update={"relations": kept})


MAX_TERMS: Final[int] = 16
MAX_TERM_LENGTH: Final[int] = 64
DEFAULT_HOPS: Final[int] = 3
MAX_HOPS: Final[int] = 4
DEFAULT_ROW_CAP: Final[int] = 60
MAX_ROW_CAP: Final[int] = 200
DEFAULT_MIN_SCORE: Final[float] = 0.3

type Role = Literal["seed", "parent", "child", "sibling"]


class ContextRequest(ContractModel):
    """The seed of a discovery, as one source can read it."""

    keys: tuple[str, ...] = Field(default=(), max_length=MAX_IN_VALUES)
    """Shared-key literals in **this source's** spelling (`§10.2`). Empty means the query
    named no vehicle; the source then seeds from ``terms`` alone."""

    terms: tuple[str, ...] = Field(default=(), max_length=MAX_TERMS)
    """Lower-case query words. Without keys they seed entity lookups in dimension
    relations. They also raise the score of reached rows that contain them."""

    max_hops: int = Field(default=DEFAULT_HOPS, ge=1, le=MAX_HOPS)
    row_cap: int = Field(default=DEFAULT_ROW_CAP, ge=1, le=MAX_ROW_CAP)
    min_score: float = Field(default=DEFAULT_MIN_SCORE, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _terms_are_bounded_words(self) -> Self:
        for term in self.terms:
            if not term or len(term) > MAX_TERM_LENGTH:
                raise ValueError(f"context term must be 1..{MAX_TERM_LENGTH} characters")
        if not self.keys and not self.terms:
            raise ValueError("a context request needs a key or a term — nothing to seed from")
        return self


class ContextItem(ContractModel):
    """One row a source reached, with the path that reached it."""

    relation: Identifier
    key: dict[str, Cell]
    """The row's primary key, so the item can be addressed without its content."""

    label: str = Field(max_length=300)
    """A short human description built from attributes the source declares as its label."""

    row: dict[str, Cell]
    hop: int = Field(ge=0)
    role: Role
    via: tuple[str, ...] = ()
    """The foreign-key edges walked from a seed, nearest first, e.g.
    ``("registration.owner_id → owner.owner_id",)``. Empty for a seed."""

    score: float = Field(ge=0.0, le=1.0)
    matched_terms: tuple[str, ...] = ()

    @property
    def address(self) -> str:
        parts = ",".join(f"{name}={value}" for name, value in sorted(self.key.items()))
        return f"{self.relation}[{parts}]"


class ContextEdge(ContractModel):
    """A foreign-key step between two reached rows."""

    from_address: str
    to_address: str
    via: str


class ContextEntity(ContractModel):
    """A named thing a reached row mentions: a person, organisation, place, identifier."""

    kind: str = Field(min_length=1, max_length=32)
    value: str = Field(min_length=1, max_length=200)
    relation: Identifier
    attribute: Identifier
    score: float = Field(ge=0.0, le=1.0)
    count: int = Field(default=1, ge=1)


class ContextBridge(ContractModel):
    """A *vehicle* the neighbourhood points at that the query did not name.

    Bridges are how context crosses databases: an owner's other registration is not
    reachable from `insurance` by any foreign key, but its plate is a shared-key literal
    that every registry can be asked about.
    """

    plate: str = Field(min_length=1, max_length=64)
    """In this source's own spelling; the mediator canonicalises it."""

    relation: Identifier
    attribute: Identifier
    score: float = Field(ge=0.0, le=1.0)
    via: tuple[str, ...] = ()
    reason: str = Field(default="", max_length=200)


class ContextResponse(ContractModel):
    """Everything one source discovered, bounded by the request's caps."""

    source_id: Identifier
    schema_version: str
    seed_count: int = Field(ge=0)
    items: tuple[ContextItem, ...] = ()
    edges: tuple[ContextEdge, ...] = ()
    entities: tuple[ContextEntity, ...] = ()
    bridges: tuple[ContextBridge, ...] = ()
    notes: tuple[str, ...] = ()
    """Honest bounds: hubs not expanded, rows dropped for score or cap."""

    truncated: bool = False
    """A native lookup or discovery cap omitted rows from this search."""

    visited_relations: tuple[str, ...] = ()
    """Every relation the walk touched — the evidence that context came from several
    tables of one database rather than from one."""


class RelationContext(ContractModel):
    """How a source wants one of its relations read as context."""

    label: tuple[str, ...] = ()
    """Attributes joined into the item's label, in order."""

    entities: dict[str, str] = Field(default_factory=dict)
    """Attribute → entity kind (``person``, ``organisation``, ``place``, ``identifier``,
    ``status``, ``amount``, ``vehicle``)."""

    plates: tuple[str, ...] = ()
    """Attributes that carry a plate in this source's own spelling."""

    seed_terms: tuple[str, ...] = ()
    """Attributes a query word may match to *seed* this relation. Reserved for small
    dimension relations (owners, insurers, cameras): matching is a bounded scan of the
    relation, so a large fact table is never listed here."""

    hub: bool = False
    """A dimension row that thousands of facts point at (a camera, an insurer).
    Word-only searches can reach its independently matching children."""


type ContextSpec = Mapping[str, RelationContext]

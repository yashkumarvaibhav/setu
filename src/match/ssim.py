"""Structural similarity — `Ssim` (`SETU-0022`, `§8.2`, `C§4.7`, `F25`).

The context signal of the hybrid matcher. `Lsim` asks whether two attributes are
*called* the same thing; `Ssim` asks whether they *sit* in the same place.

`C§4.7`'s tree match, bottom-up, with the mutual dependence it insists on:

* a **leaf** is similar when it is linguistically and data-type similar **and** its
  context — its ancestors — is similar;
* a **compound** node is similar when it is linguistically similar **and** the elements
  in its subtree are similar;
* the two rules feed each other, so the whole thing is iterated to a fixed point.

`§8.2` caps that iteration at 5 rounds. The cap is safe for a reason rather than by
hope: each rule is an average, so the round-to-round map is a strict contraction —
leaf scores depend on node scores with coefficient at most `1/2` and node scores on
leaf scores with at most `1/2`, giving a factor of `1/4` per round, and `1/6` once the
data-type term is present as it always is for a real descriptor. The measured ratios
are exactly those. Five rounds therefore leave a residual far below anything `§8.3`'s
thresholds can see — see :data:`TOLERANCE`.

**A tree here is general, not three levels.** `F25`'s two trees are four deep and are
not relational descriptors at all, and reproducing them is `SETU-0022`'s own acceptance
criterion. So :class:`SchemaNode` is an ordinary tree, :func:`tree_of` adapts a
`SourceDescriptor` into one, and nothing in the algorithm knows how deep it is. That is
also what lets `PO.POShipTo.City` match `PurchaseOrder.DeliverTo.Address.City` across a
depth mismatch, which is the case `F25` draws and the one a level-indexed implementation
silently cannot express.

**What this module does not do.** It never reads an instance. `Isim` is the instance
signal (`SETU-0023`); mixing a profile in here would make `SETU-0024`'s ablation
meaningless, because nobody could then say which signal carried a correspondence. A
test asserts the import graph, not just the intention.

**What `Ssim` is worth, stated honestly.** It is *context*, not identity. Because the
context term is shared by every attribute pair under the same two nodes, a similar
relation pair lifts every attribute inside it — `rto.registration.make` scores 0.77
against `anpr.plate_reads.image_ref`, which is nonsense on its own. That is not a
defect to be tuned away; it is what a context signal is, and it is why `D-006` gives it
`w_S = 0.20`, the smallest of the three weights, and why the constraint gate demotes
after scoring. A reader of `§19.4` should be able to see a high `Ssim` on an absurd pair
and understand it, so the number is published rather than smoothed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from common.descriptor import SourceDescriptor
from common.vocabulary import AttributeType

from .cluster import type_compatible
from .lsim import lsim

type NodePath = tuple[str, ...]
"""A node's address from the root, inclusive: ``("rto", "registration", "make")``.

Paths rather than object identity, because the same attribute name appears in several
relations (`registration_mark` is in three of `rto`'s) and a score keyed on the name
alone would collide them into one.
"""


@dataclass(frozen=True)
class SchemaNode:
    """One node of a schema tree.

    A node is a leaf exactly when it has no children. Nothing else marks the
    distinction — a relation with no attributes is impossible (`RelationDescriptor`
    requires at least one), and inventing a `kind` field would let the tree disagree
    with its own shape.
    """

    name: str
    children: tuple[SchemaNode, ...] = ()
    declared_type: AttributeType | None = None
    """The leaf's type, where the tree has one to declare.

    ``None`` means *this tree does not say*, which is not the same as *the types
    differ*. `F25` is a slide: it draws `Qty` and `Quantity` and declares no type for
    either. Scoring that absence as a type mismatch would invent evidence against a
    pair, so the leaf rule averages the terms it has and omits the ones it does not —
    the same discipline `§14.2` applies to a source that did not answer, arriving in
    the matcher.
    """

    @property
    def is_leaf(self) -> bool:
        return not self.children


@dataclass(frozen=True)
class SchemaTree:
    """A schema as `C§4.7` wants to see it: a tree, plus the edges that are not tree
    edges.

    `§8.2`: "relation → attribute, with foreign keys as cross-edges". A foreign key is
    declared attribute-to-attribute, so that is how it is stored — as drawn, not as
    interpreted. What it *means* structurally is that the two relations are
    neighbours, and :meth:`neighbours` derives that rather than baking it in.
    """

    root: SchemaNode
    cross_edges: frozenset[tuple[NodePath, NodePath]] = frozenset()
    """Undirected, stored with each pair sorted so one edge has one representation.

    Both endpoints are in **this** tree. There is no representation for an edge
    leaving it, and that omission is the same one `AttributeReference` makes: the five
    sources are isolated (`§4`, `§6.3`), and somewhere to put a cross-source foreign
    key is an invitation to add one.
    """

    def __post_init__(self) -> None:
        known = set(self.paths())
        for edge in self.cross_edges:
            if len(edge) != 2:
                raise ValueError(f"cross edge {edge} is not a pair")
            unknown = [p for p in edge if p not in known]
            if unknown:
                raise ValueError(
                    f"cross edge {edge} names {unknown}, which is not in this tree — a "
                    f"cross-edge leaving the tree would be a cross-source foreign key "
                    f"(§4, §6.3)"
                )
            if tuple(sorted(edge)) != edge:
                raise ValueError(f"cross edge {edge} is not stored in sorted order")

    def walk(self) -> Iterator[tuple[NodePath, SchemaNode]]:
        """Every node with its path, parents before children."""
        yield from _walk(self.root, ())

    def nodes(self) -> dict[NodePath, SchemaNode]:
        return dict(self.walk())

    def paths(self) -> tuple[NodePath, ...]:
        return tuple(path for path, _ in self.walk())

    def leaf_paths(self) -> tuple[NodePath, ...]:
        return tuple(path for path, node in self.walk() if node.is_leaf)

    def internal_paths(self) -> tuple[NodePath, ...]:
        return tuple(path for path, node in self.walk() if not node.is_leaf)

    def leaves_under(self, path: NodePath) -> tuple[NodePath, ...]:
        """The leaf paths in the subtree rooted at `path`, `path` itself included."""
        depth = len(path)
        return tuple(p for p in self.leaf_paths() if p[:depth] == path)

    def neighbours(self, path: NodePath) -> tuple[NodePath, ...]:
        """The internal nodes a cross-edge relates to `path`.

        An edge between two attributes makes their **parents** neighbours: that is
        what `registration.owner_id → owner.owner_id` says structurally, and it is
        `C§4.4`'s "keys and foreign keys" and "neighbouring attributes" evidence
        rather than a new kind of similarity.
        """
        found: set[NodePath] = set()
        for left, right in self.cross_edges:
            for near, far in ((left, right), (right, left)):
                if near[:-1] == path and far[:-1] != path:
                    found.add(far[:-1])
        return tuple(sorted(found))

    def vicinity(self, path: NodePath) -> tuple[NodePath, ...]:
        """The leaves that form an internal node's context (`C§4.7`, `C§4.4`).

        Its own subtree, plus the subtrees of its cross-edge neighbours. Without the
        second half `rto`'s foreign keys are recorded and never used, and the one
        source with a real tree contributes no structural evidence at all — which is
        `SETU-0022`'s third acceptance criterion, measured rather than assumed.
        """
        seen: dict[NodePath, None] = {}
        for source in (path, *self.neighbours(path)):
            for leaf in self.leaves_under(source):
                seen.setdefault(leaf, None)
        return tuple(seen)


def _walk(node: SchemaNode, prefix: NodePath) -> Iterator[tuple[NodePath, SchemaNode]]:
    path = (*prefix, node.name)
    yield path, node
    for child in node.children:
        yield from _walk(child, path)


def tree_of(descriptor: SourceDescriptor) -> SchemaTree:
    """A source (or the mediated schema) as a tree: source → relation → attribute.

    `§8.1`'s target side arrives here too, because `D-010` put the mediated schema in
    the descriptor shape precisely so the matcher could treat it as one more tree.
    """
    relations = tuple(
        SchemaNode(
            name=relation.name,
            children=tuple(
                SchemaNode(name=attribute.name, declared_type=attribute.declared_type)
                for attribute in relation.attributes
            ),
        )
        for relation in descriptor.relations
    )
    root = descriptor.source_id
    edges: set[tuple[NodePath, NodePath]] = set()
    for relation in descriptor.relations:
        for attribute in relation.attributes:
            target = attribute.references
            if target is None or target.relation == relation.name:
                continue
            here: NodePath = (root, relation.name, attribute.name)
            there: NodePath = (root, target.relation, target.attribute)
            first, second = sorted((here, there))
            edges.add((first, second))
    return SchemaTree(
        root=SchemaNode(name=root, children=relations),
        cross_edges=frozenset(edges),
    )


TOLERANCE: Final[float] = 1e-3
"""Round-to-round change below which the fixed point is reached (`D-030`).

Derived, not chosen by feel. The iteration contracts by at most `1/4` per round (`1/6`
once the data-type term is present), so a delta under this bounds the distance to the
true fixed point by `delta·r/(1-r)` ≤ `3.3e-4` — `6.7e-5` on `Wsim` at `w_S = 0.20`,
four orders of magnitude below the 0.30 between `θ` and `§8.3`'s reject line. All five
sources reach it in four rounds, one inside the cap.

`1e-4` is not chosen, and the reason is headroom rather than failure: `rto` does
converge at `1e-4`, but only at round 5 — the last permitted one — with a margin of
1.8%. It is one small slowdown away from reporting non-convergence on a matcher that
converged.
"""

MAX_ROUNDS: Final[int] = 5
"""`§8.2`'s cap on the mutual-dependence iteration."""


def type_similarity(left: AttributeType | None, right: AttributeType | None) -> float | None:
    """Graded data-type similarity, or `None` where the trees do not declare one.

    `None` is *no evidence*, and the caller omits it from the mean rather than
    scoring it zero — a slide that draws `Qty` without a type has not said that its
    type differs (`D-030`, and `§14.2` is the same distinction one layer down).

    Graded rather than a gate because `§8.2` puts the constraint gate after scoring,
    where it may only demote. `type_compatible` is deliberately permissive (`H3`,
    `H9`), so this separates 60% of real pairs from 39% while rejecting 0.9%.
    """
    if left is None or right is None:
        return None
    if left is right:
        return 1.0
    return 0.5 if type_compatible(left, right) else 0.0


def _mean(*terms: float | None) -> float:
    """Mean of the terms that carry evidence. No terms at all is 0.0, not 1.0."""
    present = [term for term in terms if term is not None]
    if not present:
        return 0.0
    return sum(present) / len(present)


def _best_match_mean(
    left: Sequence[NodePath],
    right: Sequence[NodePath],
    leaves: Mapping[tuple[NodePath, NodePath], float],
) -> float:
    """Mean of best matches in **each** direction, over two sets of leaves.

    The same shape as `Lsim`'s `token_set_similarity`, for the same reason: a small
    relation whose every attribute is matched inside a large one is a *partial*
    structural match, not a perfect one. A one-directional mean scores `rto.fitness`
    against `rto.registration` as near-perfect, because all three of `fitness`'s
    attributes find a partner among `registration`'s eleven.
    """
    if not left or not right:
        return 0.0
    forward = sum(max(leaves[(a, b)] for b in right) for a in left) / len(left)
    backward = sum(max(leaves[(a, b)] for a in left) for b in right) / len(right)
    return (forward + backward) / 2


@dataclass(frozen=True)
class StructuralMatch:
    """The fixed point, with the evidence that it *is* one.

    `rounds` and `deltas` are part of the result rather than a log line because
    `SETU-0022` has to assert convergence, and because a matcher that silently
    stopped iterating at the cap would produce scores nobody could tell from
    converged ones.
    """

    leaves: Mapping[tuple[NodePath, NodePath], float]
    nodes: Mapping[tuple[NodePath, NodePath], float]
    deltas: tuple[float, ...]
    tolerance: float = TOLERANCE

    @property
    def rounds(self) -> int:
        """Mutual-dependence rounds run after initialization."""
        return len(self.deltas)

    @property
    def converged(self) -> bool:
        return bool(self.deltas) and self.deltas[-1] < self.tolerance

    @property
    def monotone(self) -> bool:
        """Whether every round moved less than the one before it.

        A contraction has this property; an oscillation does not, and an oscillation
        here is silent — the scores simply stop meaning anything, and every number
        downstream still looks plausible. `SETU-0022` step 4 asks for it by name.
        """
        return all(b <= a for a, b in zip(self.deltas, self.deltas[1:], strict=False))

    def leaf(self, left: NodePath, right: NodePath) -> float:
        return self.leaves[(left, right)]

    def node(self, left: NodePath, right: NodePath) -> float:
        return self.nodes[(left, right)]

    def best_match(self, left: NodePath) -> tuple[NodePath, float]:
        """The right-hand leaf `left` aligns to, and its score.

        Ties break on the path, so an alignment decided by a hair is reproducible
        rather than dependent on dictionary order — `F25`'s `UoM` is decided by 0.012
        against the wrong partner when the name signal is missing its acronym.
        """
        candidates = [(right, score) for (a, right), score in self.leaves.items() if a == left]
        if not candidates:
            raise KeyError(f"{left} is not a leaf of the left tree")
        return min(candidates, key=lambda pair: (-pair[1], pair[0]))


def ssim(
    left: SchemaTree,
    right: SchemaTree,
    *,
    name_similarity: Callable[[str, str], float] = lsim,
    tolerance: float = TOLERANCE,
    max_rounds: int = MAX_ROUNDS,
) -> StructuralMatch:
    """`C§4.7`'s bottom-up tree match, iterated to a fixed point.

    Round 0 initializes from the evidence that needs no context: a leaf pair scores
    `mean(name, type)`, and a compound pair scores `mean(name, vicinity)` over those
    leaves. Each round after that applies the two rules in `C§4.7`'s order — leaves
    first, then compounds from the leaves just computed, which is what "bottom-up
    traversal" means and what makes the mutual dependence converge in four rounds
    rather than eight.

    `name_similarity` is injectable so `F25` can supply `C§4.6` step 2's own acronym
    without it entering a vehicle federation's thesaurus (`D-029`, `D-030`), and so
    `SETU-0024` can ablate the linguistic term.
    """
    left_leaves, right_leaves = left.leaf_paths(), right.leaf_paths()
    left_nodes, right_nodes = left.internal_paths(), right.internal_paths()
    nodes_of_left, nodes_of_right = left.nodes(), right.nodes()

    name = {
        (a, b): name_similarity(nodes_of_left[a].name, nodes_of_right[b].name)
        for a in left_leaves
        for b in right_leaves
    }
    types = {
        (a, b): type_similarity(
            nodes_of_left[a].declared_type, nodes_of_right[b].declared_type
        )
        for a in left_leaves
        for b in right_leaves
    }
    node_name = {
        (a, b): name_similarity(nodes_of_left[a].name, nodes_of_right[b].name)
        for a in left_nodes
        for b in right_nodes
    }
    left_vicinity = {path: left.vicinity(path) for path in left_nodes}
    right_vicinity = {path: right.vicinity(path) for path in right_nodes}

    def compounds(
        leaves: Mapping[tuple[NodePath, NodePath], float],
    ) -> dict[tuple[NodePath, NodePath], float]:
        return {
            (a, b): _mean(
                node_name[(a, b)],
                _best_match_mean(left_vicinity[a], right_vicinity[b], leaves),
            )
            for a in left_nodes
            for b in right_nodes
        }

    leaves = {key: _mean(name[key], types[key]) for key in name}
    compound = compounds(leaves)

    deltas: list[float] = []
    for _ in range(max_rounds):
        next_leaves = {
            (a, b): _mean(name[(a, b)], types[(a, b)], compound[(a[:-1], b[:-1])])
            for a in left_leaves
            for b in right_leaves
        }
        next_compound = compounds(next_leaves)
        delta = max(
            max(abs(next_leaves[key] - leaves[key]) for key in leaves),
            max(abs(next_compound[key] - compound[key]) for key in compound),
        )
        deltas.append(delta)
        leaves, compound = next_leaves, next_compound
        if delta < tolerance:
            break

    return StructuralMatch(
        leaves=leaves, nodes=compound, deltas=tuple(deltas), tolerance=tolerance
    )


SHARED_KEY: Final[dict[str, tuple[str, ...]]] = {
    "anpr": ("plate_reads",),
    "insurance": ("policy",),
    "rto": ("registration", "fitness", "hypothecation"),
    "theft": ("theft_report", "scrappage"),
    "morth": ("enforcement_case", "challan"),
}
"""Which relation of each source carries the shared key (`§4.6`, `H1`).

Spelled out rather than read from `SharedKeyDescriptor.relations` so the report below
stays a fixed, readable table: a source that stopped declaring its shared key would
change the descriptor and this would then disagree with it loudly, which is what
`§16.3` wants.
"""


def shared_key_table(
    sources: Sequence[SourceDescriptor], target: SourceDescriptor
) -> dict[tuple[str, str, str], float]:
    """`Ssim` of every source's shared-key attribute against the global `vrn`.

    The one number from this module that `§8.3`'s report and `§19.4`'s review screen
    both need, and the one `SETU-0024` has to combine: the five source spellings of
    one column share almost nothing linguistically (`H1`), and `morth.vehicle_id` is
    out of `Lsim`'s reach entirely (`D-027`), so this is the structural signal doing
    the job `§8.2` gives it.
    """
    vrn: NodePath = (target.source_id, "Vehicle", target.shared_key.attribute)
    scores: dict[tuple[str, str, str], float] = {}
    target_tree = tree_of(target)
    for descriptor in sources:
        match = ssim(tree_of(descriptor), target_tree)
        attribute = descriptor.shared_key.attribute
        for relation in SHARED_KEY[descriptor.source_id]:
            key = (descriptor.source_id, relation, attribute)
            scores[key] = match.leaf((descriptor.source_id, relation, attribute), vrn)
    return scores


def format_shared_key_table(
    sources: Sequence[SourceDescriptor], target: SourceDescriptor
) -> str:
    """The table as `python -m match.ssim` prints it, for the report."""
    scores = shared_key_table(sources, target)
    vrn = f"{target.source_id}.Vehicle.{target.shared_key.attribute}"
    lines = [f"Ssim — structural similarity against {vrn} (§8.2, C§4.7)", ""]
    width = max(len(".".join(key)) for key in scores)
    for key, score in scores.items():
        lines.append(f"  {'.'.join(key):<{width}}  {score:.3f}")
    lines.append("")
    lines.append(
        "  Structure alone puts all five source spellings of the shared key in the "
        "same place,\n  which is what §8.2 asks of it — Lsim reaches only four of "
        "them (D-027)."
    )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    from wrappers.anpr import DESCRIPTOR as ANPR
    from wrappers.insurance import DESCRIPTOR as INSURANCE
    from wrappers.morth import DESCRIPTOR as MORTH
    from wrappers.rto import DESCRIPTOR as RTO
    from wrappers.theft import DESCRIPTOR as THEFT

    from .global_schema import MEDIATED_SCHEMA

    print(
        format_shared_key_table(
            (ANPR, INSURANCE, RTO, THEFT, MORTH), MEDIATED_SCHEMA
        )
    )

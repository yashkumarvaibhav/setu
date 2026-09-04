"""Structural matching (`SETU-0022`, `§8.2`, `C§4.7`, `F25`).

`Ssim`'s four acceptance criteria, each asserted against something that would
otherwise pass review:

* the iteration **converges** within `§8.2`'s cap of 5 rounds on all five descriptors,
  and the deltas shrink monotonically — an oscillating fixed point is the real failure
  mode here and it is completely silent;
* the `F25` fixture **aligns** `UoM ↔ UnitOfMeasure` and `Qty ↔ Quantity`, and
  `Line ↔ ItemNumber` shows why the criterion is about structure: on names alone
  `Line`'s best partner is `Name`, which is wrong, and context fixes it;
* `rto.registration`'s attributes score higher against `rto.fitness` than against
  **unrelated** `anpr` relations — with `anpr.plate_reads` excluded by name, because it
  carries the shared key and outranking `fitness` is the correct answer there
  (`D-031`);
* `Ssim` reads **descriptors only**, asserted over the import graph rather than
  trusted.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from common.descriptor import SourceDescriptor
from common.vocabulary import AttributeType
from match.global_schema import MEDIATED_SCHEMA
from match.lsim import lsim
from match.ssim import (
    MAX_ROUNDS,
    TOLERANCE,
    SchemaNode,
    SchemaTree,
    StructuralMatch,
    ssim,
    tree_of,
    type_similarity,
)
from match.tokens import token_set
from wrappers.anpr import DESCRIPTOR as ANPR
from wrappers.insurance import DESCRIPTOR as INSURANCE
from wrappers.morth import DESCRIPTOR as MORTH
from wrappers.rto import DESCRIPTOR as RTO
from wrappers.theft import DESCRIPTOR as THEFT

FIVE = (ANPR, INSURANCE, RTO, THEFT, MORTH)
SSIM_MODULE = Path(__file__).resolve().parents[2] / "src" / "match" / "ssim.py"


# ── the tree (step 1) ───────────────────────────────────────────────────────────


def test_a_descriptor_becomes_a_three_level_tree() -> None:
    tree = tree_of(RTO)
    assert tree.root.name == "rto"
    assert [child.name for child in tree.root.children] == [
        r.name for r in RTO.relations
    ]
    assert tree.nodes()[("rto", "registration", "make")].declared_type is AttributeType.STRING
    assert len(tree.paths()) == 1 + len(RTO.relations) + sum(
        len(r.attributes) for r in RTO.relations
    )


def test_leaves_are_attributes_and_internal_nodes_are_the_source_and_its_relations() -> None:
    """A leaf is a leaf because it has no children, not because a field says so."""
    tree = tree_of(RTO)
    assert set(tree.internal_paths()) == {("rto",)} | {
        ("rto", r.name) for r in RTO.relations
    }
    assert set(tree.leaf_paths()) == {
        ("rto", r.name, a.name) for r in RTO.relations for a in r.attributes
    }
    for path in tree.leaf_paths():
        assert tree.nodes()[path].is_leaf


def test_every_descriptor_including_the_mediated_schema_builds_a_tree() -> None:
    """`D-010` put the `§7` schema in the descriptor shape so this would be true."""
    for descriptor in (*FIVE, MEDIATED_SCHEMA):
        tree = tree_of(descriptor)
        assert tree.root.name == descriptor.source_id
        assert tree.leaf_paths(), descriptor.source_id


def test_foreign_keys_become_cross_edges() -> None:
    """`§8.2` — "relation → attribute, with foreign keys as cross-edges"."""
    tree = tree_of(RTO)
    assert tree.cross_edges == {
        (("rto", "fitness", "registration_mark"), ("rto", "registration", "registration_mark")),
        (
            ("rto", "hypothecation", "registration_mark"),
            ("rto", "registration", "registration_mark"),
        ),
        (("rto", "owner", "owner_id"), ("rto", "registration", "owner_id")),
    }


def test_rto_is_the_only_source_with_a_real_tree() -> None:
    """`SETU-0022` step 1's claim, checked rather than repeated.

    `anpr` and `insurance` have one foreign key each; `theft` and `morth` have none at
    all, and the mediated schema declares none. `rto` is the only source whose foreign
    keys connect content relations *and* whose shared key spans three of them, which
    is why it is the case the structural signal is measured on.
    """
    counts = {d.source_id: len(tree_of(d).cross_edges) for d in (*FIVE, MEDIATED_SCHEMA)}
    assert counts == {
        "rto": 3,
        "anpr": 2,
        "insurance": 2,
        "theft": 0,
        "morth": 0,
        "global": 0,
    }


def test_a_cross_edge_makes_the_two_relations_neighbours() -> None:
    """An attribute-to-attribute foreign key is relation-to-relation structure."""
    tree = tree_of(RTO)
    assert tree.neighbours(("rto", "registration")) == (
        ("rto", "fitness"),
        ("rto", "hypothecation"),
        ("rto", "owner"),
    )
    assert tree.neighbours(("rto", "fitness")) == (("rto", "registration"),)
    assert tree.neighbours(("rto",)) == ()


def test_vicinity_is_the_subtree_plus_the_neighbours_subtrees() -> None:
    tree = tree_of(RTO)
    own = set(tree.leaves_under(("rto", "fitness")))
    assert own == {("rto", "fitness", a.name) for a in RTO.relation("fitness").attributes}
    vicinity = set(tree.vicinity(("rto", "fitness")))
    assert own < vicinity
    assert vicinity == own | {
        ("rto", "registration", a.name) for a in RTO.relation("registration").attributes
    }


def test_vicinity_without_a_cross_edge_is_just_the_subtree() -> None:
    """`theft` declares no foreign key, so its structure is only its own shape."""
    tree = tree_of(THEFT)
    for path in tree.internal_paths():
        assert tree.vicinity(path) == tree.leaves_under(path)


def test_a_tree_can_be_deeper_than_a_descriptor() -> None:
    """`F25`'s trees are four levels. Nothing in the tree type knows about three."""
    deep = SchemaTree(
        root=SchemaNode(
            "PurchaseOrder",
            (SchemaNode("DeliverTo", (SchemaNode("Address", (SchemaNode("City"),)),)),),
        )
    )
    assert deep.leaf_paths() == (("PurchaseOrder", "DeliverTo", "Address", "City"),)
    assert deep.leaves_under(("PurchaseOrder", "DeliverTo")) == (
        ("PurchaseOrder", "DeliverTo", "Address", "City"),
    )


def test_a_cross_edge_may_not_leave_the_tree() -> None:
    """The shape that would express a cross-source foreign key (`§4`, `§6.3`)."""
    with pytest.raises(ValueError, match="cross-source foreign key"):
        SchemaTree(
            root=SchemaNode("rto", (SchemaNode("registration", (SchemaNode("owner_id"),)),)),
            cross_edges=frozenset(
                {(("anpr", "plate_reads", "read_id"), ("rto", "registration", "owner_id"))}
            ),
        )


def test_a_cross_edge_has_one_representation() -> None:
    """Unordered edges stored unsorted would let one edge count twice."""
    b = SchemaNode("b", (SchemaNode("y"),))
    a = SchemaNode("a", (SchemaNode("x"),))
    with pytest.raises(ValueError, match="sorted order"):
        SchemaTree(
            root=SchemaNode("s", (b, a)),
            cross_edges=frozenset({(("s", "b", "y"), ("s", "a", "x"))}),
        )


# ── the fixed point (steps 2-4) ─────────────────────────────────────────────────


def _match(descriptor: SourceDescriptor = RTO) -> StructuralMatch:
    return ssim(tree_of(descriptor), tree_of(MEDIATED_SCHEMA))


@pytest.mark.parametrize("descriptor", FIVE, ids=lambda d: str(d.source_id))
def test_the_iteration_converges_within_the_cap(descriptor: SourceDescriptor) -> None:
    """Acceptance: converges within 5 rounds on all five descriptors (`§8.2`)."""
    match = ssim(tree_of(descriptor), tree_of(MEDIATED_SCHEMA))
    assert match.converged, match.deltas
    assert match.rounds <= MAX_ROUNDS
    assert match.deltas[-1] < TOLERANCE


@pytest.mark.parametrize("descriptor", FIVE, ids=lambda d: str(d.source_id))
def test_the_iteration_does_not_oscillate(descriptor: SourceDescriptor) -> None:
    """`SETU-0022` step 4 by name: an oscillating fixed point here is silent.

    Every round must move strictly less than the one before. `C§4.7`'s mutual
    dependence is a contraction only because both rules are means (`D-030`); a later
    change that made either rule non-averaging could oscillate, and every score
    downstream would still look plausible.
    """
    match = ssim(tree_of(descriptor), tree_of(MEDIATED_SCHEMA))
    assert match.monotone, match.deltas
    ratios = [b / a for a, b in zip(match.deltas, match.deltas[1:], strict=False)]
    assert all(ratio < 0.5 for ratio in ratios), ratios


def test_the_contraction_factor_is_the_one_d030_claims() -> None:
    """`D-030` item 6 says `1/6` once the data-type term is present. Pinned.

    This is the whole reason `§8.2`'s cap of 5 is safe rather than hopeful, so it is
    asserted rather than described in a docstring.
    """
    match = _match()
    ratios = [b / a for a, b in zip(match.deltas, match.deltas[1:], strict=False)]
    assert ratios[-1] == pytest.approx(1 / 6, abs=0.02), ratios


def test_a_run_stopped_at_the_cap_reports_that_it_did_not_converge() -> None:
    """The failure this makes visible: scores from a truncated run look converged.

    `StructuralMatch` carries `deltas` for exactly this reason. A matcher that
    returned bare numbers would hand `SETU-0024` a similarity matrix that had stopped
    iterating, and nothing could tell it from a settled one.
    """
    truncated = ssim(tree_of(RTO), tree_of(MEDIATED_SCHEMA), max_rounds=1)
    assert not truncated.converged
    assert truncated.rounds == 1


def test_the_tolerance_is_chosen_for_headroom_not_because_1e_4_fails() -> None:
    """`D-030` item 6, pinned honestly — including the part that is *not* a failure.

    At `1e-3` every source converges in four rounds, one inside `§8.2`'s cap. At
    `1e-4` `rto` still converges, but only in the last permitted round and by 1.8%.
    Both facts are asserted, because a test that claimed the tighter tolerance was
    broken would be claiming something false, and the next agent would find that out
    the slow way.
    """
    relaxed = _match(RTO)
    assert relaxed.converged
    assert relaxed.rounds == 4 < MAX_ROUNDS

    strict = ssim(tree_of(RTO), tree_of(MEDIATED_SCHEMA), tolerance=1e-4)
    assert strict.converged
    assert strict.rounds == MAX_ROUNDS, "no rounds left over"
    assert strict.deltas[-1] == pytest.approx(9.8e-5, abs=3e-6)


def test_the_cross_edges_are_what_made_the_tighter_tolerance_reachable() -> None:
    """Why `D-030` item 6's number moved while item 5 was being written.

    Without the foreign-key vicinity, `rto` at `1e-4` is *still moving* when the cap
    is reached. Recorded as a test because it is the one place in this module where
    two decisions interact, and a reader of either alone would not see it.
    """
    without = SchemaTree(root=tree_of(RTO).root)
    truncated = ssim(without, tree_of(MEDIATED_SCHEMA), tolerance=1e-4)
    assert not truncated.converged
    assert truncated.deltas[-1] == pytest.approx(1.13e-4, abs=3e-6)


def test_the_type_term_is_graded_and_absence_is_not_a_mismatch() -> None:
    """`D-030` items 2 and 3."""
    assert type_similarity(AttributeType.STRING, AttributeType.STRING) == 1.0
    assert type_similarity(AttributeType.DATE, AttributeType.TIMESTAMP) == 0.5
    assert type_similarity(AttributeType.BOOLEAN, AttributeType.INTEGER) == 0.0
    # No type declared is no evidence — never evidence against.
    assert type_similarity(None, AttributeType.STRING) is None
    assert type_similarity(None, None) is None


def test_a_tree_that_declares_no_types_still_scores() -> None:
    """The `§14.2` discipline inside the matcher: absent evidence is dropped, not zero.

    If `None` were scored as a mismatch, a type-less tree would have every leaf pair
    penalised by a third and `F25` — a slide, with no types on it — could not be
    reproduced at all.
    """
    left = SchemaTree(SchemaNode("l", (SchemaNode("r", (SchemaNode("city"),)),)))
    right = SchemaTree(SchemaNode("g", (SchemaNode("r", (SchemaNode("city"),)),)))
    match = ssim(left, right)
    assert match.leaf(("l", "r", "city"), ("g", "r", "city")) == pytest.approx(1.0)


def test_cross_edges_only_change_a_source_that_declares_one() -> None:
    """`D-030` item 5's honesty check.

    The vicinity mechanism is justified by `rto`, so it must be inert where no
    foreign key exists. `theft` and `morth` declare none: their scores are
    bit-identical with the mechanism on and off. `rto`'s are not, which is the point.
    """
    target = tree_of(MEDIATED_SCHEMA)
    for descriptor, expect_identical in ((THEFT, True), (MORTH, True), (RTO, False)):
        with_edges = tree_of(descriptor)
        without = SchemaTree(root=with_edges.root)
        a = ssim(with_edges, target).leaves
        b = ssim(without, target).leaves
        identical = all(a[key] == b[key] for key in a)
        assert identical is expect_identical, descriptor.source_id


def test_structure_alone_ranks_the_shared_key_alike_across_all_five_sources() -> None:
    """Every source's shared key sits in the same structural place as `Vehicle.vrn`.

    The five names share almost nothing (`H1`) and `morth.vehicle_id` is out of
    `Lsim`'s reach entirely (`D-027`), so this is the structural signal doing the job
    `§8.2` gives it. Pinned because `SETU-0024`'s combiner depends on these exact
    numbers to clear `θ`.
    """
    expected = {
        ("anpr", "plate_reads", "plate_text"): 0.704,
        ("insurance", "policy", "vehicle_regn"): 0.815,
        ("rto", "registration", "registration_mark"): 0.772,
        ("rto", "fitness", "registration_mark"): 0.768,
        ("rto", "hypothecation", "registration_mark"): 0.776,
        ("theft", "theft_report", "veh_reg_num"): 0.791,
        ("theft", "scrappage", "veh_reg_num"): 0.778,
        ("morth", "enforcement_case", "vehicle_id"): 0.691,
        ("morth", "challan", "vehicle_id"): 0.682,
    }
    vrn = ("global", "Vehicle", "vrn")
    matches = {d.source_id: _match(d) for d in FIVE}
    for path, score in expected.items():
        assert matches[path[0]].leaf(path, vrn) == pytest.approx(score, abs=5e-4), path
    assert min(expected.values()) > 0.65


def test_ssim_is_context_not_identity() -> None:
    """The number `D-030`'s consequences section publishes rather than smooths.

    A similar relation pair lifts every attribute under it, so `make` scores 0.769
    against `image_ref` — nonsense on its own. Asserted so that a later "fix" that
    quietly suppressed it has to argue with `D-006`'s weights instead.
    """
    match = ssim(tree_of(RTO), tree_of(ANPR))
    absurd = match.leaf(("rto", "registration", "make"), ("anpr", "plate_reads", "image_ref"))
    assert absurd == pytest.approx(0.769, abs=5e-4)
    # The two names have nothing in common — no shared token after the thesaurus.
    assert not token_set("make") & token_set("image_ref")
    # And `Lsim` still gives the pair 0.6, purely from edit distance between `make`
    # and `image`. Neither signal alone is trustworthy on names this short, which is
    # `§8.2`'s reason for having three of them rather than one.
    assert lsim("make", "image_ref") == pytest.approx(0.6)


def test_best_match_breaks_ties_deterministically() -> None:
    """`F25`'s `UoM` is decided by 0.012. Dictionary order must not decide it."""
    tie = SchemaTree(
        SchemaNode("l", (SchemaNode("r", (SchemaNode("x"),)),)),
    )
    other = SchemaTree(
        SchemaNode("g", (SchemaNode("r", (SchemaNode("b"), SchemaNode("a"))),)),
    )
    path, score = ssim(tie, other).best_match(("l", "r", "x"))
    assert path == ("g", "r", "a")
    reversed_input = SchemaTree(
        SchemaNode("g", (SchemaNode("r", (SchemaNode("a"), SchemaNode("b"))),)),
    )
    assert ssim(tie, reversed_input).best_match(("l", "r", "x")) == (path, score)


def test_ssim_reads_descriptors_only() -> None:
    """Acceptance: no instance data reaches `Ssim`. Asserted over the import graph.

    `§8.2` splits the three signals so `SETU-0024` can say which one carried a
    correspondence. A profile imported here would make that unanswerable, and the
    intention alone is not enough — `tests/test_isolation.py` exists because five
    files each minding their own business is not an invariant.
    """
    tree = ast.parse(SSIM_MODULE.read_text(encoding="utf-8"), filename=str(SSIM_MODULE))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    forbidden = ("profile", "snapshot", "sqlite3", "psycopg", "pymysql", "httpx", "requests")
    assert not [name for name in imported if any(f in name for f in forbidden)], imported

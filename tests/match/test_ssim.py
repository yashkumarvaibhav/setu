"""Structural matching (`SETU-0022`, `§8.2`, `C§4.7`, `F25`).

`Ssim`'s four acceptance criteria, each asserted against something that would
otherwise pass review:

* the iteration **converges** within `§8.2`'s cap of 5 rounds on all five descriptors,
  and the deltas shrink monotonically — an oscillating fixed point is the real failure
  mode here and it is completely silent;
* the `F25` fixture **aligns** `UoM ↔ UnitOfMeasure` and `Qty ↔ Quantity`, and
  `Line ↔ ItemNumber` shows why the criterion is about structure: by name alone `Line`
  ranks `ItemNumber` third, behind `Name` and `City` tied above it, so no tie-break
  saves it and only context does;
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
from statistics import mean

import pytest

from common.context import core_view
from common.descriptor import SourceDescriptor
from common.vocabulary import AttributeType
from match.global_schema import MEDIATED_SCHEMA
from match.lsim import lsim, token_set_similarity
from match.ssim import (
    MAX_ROUNDS,
    TOLERANCE,
    SchemaNode,
    SchemaTree,
    StructuralMatch,
    format_shared_key_table,
    shared_key_table,
    ssim,
    tree_of,
    type_similarity,
)
from match.tokens import drop_stops, expand, token_set, tokenize
from wrappers.anpr import DESCRIPTOR as _ANPR
from wrappers.insurance import DESCRIPTOR as _INSURANCE
from wrappers.morth import DESCRIPTOR as _MORTH
from wrappers.rto import DESCRIPTOR as _RTO
from wrappers.theft import DESCRIPTOR as _THEFT

# `Ssim` and the matcher see each source's Part A relations only: Part C's extension relations
# are reached by foreign-key traversal, not by schema matching (`common.context.core_view`).
ANPR, INSURANCE, MORTH, RTO, THEFT = (
    core_view(d) for d in (_ANPR, _INSURANCE, _MORTH, _RTO, _THEFT)
)

FIVE = (ANPR, INSURANCE, RTO, THEFT, MORTH)
SSIM_MODULE = Path(__file__).resolve().parents[2] / "src" / "match" / "ssim.py"


# ── the tree (step 1) ───────────────────────────────────────────────────────────


def test_a_descriptor_becomes_a_three_level_tree() -> None:
    tree = tree_of(RTO)
    assert tree.root.name == "rto"
    assert [child.name for child in tree.root.children] == [r.name for r in RTO.relations]
    assert tree.nodes()[("rto", "registration", "make")].declared_type is AttributeType.STRING
    assert len(tree.paths()) == 1 + len(RTO.relations) + sum(
        len(r.attributes) for r in RTO.relations
    )


def test_leaves_are_attributes_and_internal_nodes_are_the_source_and_its_relations() -> None:
    """A leaf is a leaf because it has no children, not because a field says so."""
    tree = tree_of(RTO)
    assert set(tree.internal_paths()) == {("rto",)} | {("rto", r.name) for r in RTO.relations}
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
    # SETU-0060 adds native context leaves; D-064 records score drift, not new weights.
    expected = {
        ("anpr", "plate_reads", "plate_text"): 0.709,
        ("insurance", "policy", "vehicle_regn"): 0.815,
        ("rto", "registration", "registration_mark"): 0.772,
        ("rto", "fitness", "registration_mark"): 0.767,
        ("rto", "hypothecation", "registration_mark"): 0.775,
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

    A similar relation pair lifts every attribute under it, so `make` scores 0.771
    against `image_ref` — nonsense on its own. Asserted so that a later "fix" that
    quietly suppressed it has to argue with `D-006`'s weights instead.
    """
    match = ssim(tree_of(RTO), tree_of(ANPR))
    absurd = match.leaf(("rto", "registration", "make"), ("anpr", "plate_reads", "image_ref"))
    assert absurd == pytest.approx(0.771, abs=5e-4)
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


# ── F25 (step 5) ────────────────────────────────────────────────────────────────

# `F25` exactly as the slide draws it (`course/figures/F25-structure-matching-po-tree.png`).
# The asymmetry is the point and is not tidied up: `City` and `Street` hang directly off
# `POShipTo` on the left, and off `DeliverTo.Address` on the right. The correspondence
# therefore crosses a depth mismatch, which is the case a level-indexed implementation
# cannot express at all.
PO = SchemaTree(
    SchemaNode(
        "PO",
        (
            SchemaNode("POShipTo", (SchemaNode("Name"), SchemaNode("City"), SchemaNode("Street"))),
            SchemaNode(
                "POLines",
                (SchemaNode("Item", (SchemaNode("Line"), SchemaNode("UoM"), SchemaNode("Qty"))),),
            ),
        ),
    )
)
PURCHASE_ORDER = SchemaTree(
    SchemaNode(
        "PurchaseOrder",
        (
            SchemaNode(
                "Items",
                (
                    SchemaNode(
                        "Item",
                        (
                            SchemaNode("ItemNumber"),
                            SchemaNode("UnitOfMeasure"),
                            SchemaNode("Quantity"),
                        ),
                    ),
                ),
            ),
            SchemaNode(
                "DeliverTo",
                (
                    SchemaNode("Name"),
                    SchemaNode("Address", (SchemaNode("City"), SchemaNode("Street"))),
                ),
            ),
        ),
    )
)

# `C§4.6` step 2's own acronym — "Expand acronyms — `UOM → unit + of + measure`" — supplied
# to the fixture and **not** to the domain thesaurus. Exactly the call `D-029` made for the
# lecture's `cust → customer`: `SETU-0020`'s table holds only forms that appear in `§4` or
# `§7`, and a purchase-order acronym in a vehicle federation's vocabulary would inflate
# `Lsim` on pairs the gold set never sees.
#
# Keyed on the raw name rather than a token, because `tokenize("UoM")` is `("uo", "m")`:
# the camel-case rule splits between the lowercase `o` and the uppercase `M`, which is
# right for `ocrConfidence` and wrong for an acronym carrying an internal lowercase letter.
# No attribute in `§4` or `§7` is spelled that way, so this is `F25`'s problem and not the
# federation's — but it is pinned below so the reason this dict exists stays visible.
F25_ACRONYMS = {"UoM": ("unit", "of", "measure")}


def _f25_tokens(name: str) -> frozenset[str]:
    if name in F25_ACRONYMS:
        return drop_stops(expand(F25_ACRONYMS[name]))
    return token_set(name)


def _f25_name_similarity(left: str, right: str) -> float:
    return token_set_similarity(_f25_tokens(left), _f25_tokens(right))


def _f25() -> StructuralMatch:
    return ssim(PO, PURCHASE_ORDER, name_similarity=_f25_name_similarity)


def test_the_tokenizer_splits_a_mixed_case_acronym() -> None:
    """Why `F25_ACRONYMS` is keyed on the name and not on a token.

    Pinned rather than described: if `tokenize` later learned to keep `UoM` whole, this
    fails and the fixture's indirection can be deleted instead of outliving its reason.
    """
    assert tokenize("UoM") == ("uo", "m")
    assert tokenize("ocrConfidence") == ("ocr", "confidence")


def test_f25_converges() -> None:
    """A type-less tree contracts by `1/4` rather than `1/6` (`D-030` item 6).

    Slower, because the leaf rule averages two terms instead of three — and still
    inside `§8.2`'s cap, which is the only claim that matters.
    """
    match = _f25()
    assert match.converged
    assert match.rounds <= MAX_ROUNDS
    assert match.monotone, match.deltas


def test_f25_aligns_uom_and_qty() -> None:
    """Acceptance: the `F25` fixture aligns `UoM ↔ UnitOfMeasure` and `Qty ↔ Quantity`."""
    match = _f25()
    uom, uom_score = match.best_match(("PO", "POLines", "Item", "UoM"))
    qty, qty_score = match.best_match(("PO", "POLines", "Item", "Qty"))
    assert uom == ("PurchaseOrder", "Items", "Item", "UnitOfMeasure")
    assert qty == ("PurchaseOrder", "Items", "Item", "Quantity")
    assert uom_score == pytest.approx(0.957, abs=5e-4)
    assert qty_score == pytest.approx(0.957, abs=5e-4)


def test_f25_aligns_line_to_itemnumber_on_structure_alone() -> None:
    """The pair that shows what the criterion is *for*.

    By name alone `Line` ranks `ItemNumber` **third**, at 0.229, behind `Name` and
    `City` which tie at 0.250. So the name signal does not merely pick the wrong
    partner — it cannot separate the right one, and no tie-break rescues it. Context
    puts it back: `Line` and `ItemNumber` are both under `Item ↔ Item`, and nothing
    else in the right-hand tree is.
    """
    ranked = sorted(
        (
            (_f25_name_similarity("Line", path[-1]), path[-1])
            for path in PURCHASE_ORDER.leaf_paths()
        ),
        reverse=True,
    )
    assert [name for _, name in ranked[:3]] == ["Name", "City", "ItemNumber"]
    assert ranked[0][0] == pytest.approx(0.250) and ranked[1][0] == pytest.approx(0.250)
    assert ranked[2][0] == pytest.approx(0.229, abs=5e-4)

    aligned, score = _f25().best_match(("PO", "POLines", "Item", "Line"))
    assert aligned == ("PurchaseOrder", "Items", "Item", "ItemNumber")
    assert score == pytest.approx(0.572, abs=5e-4)


def test_f25_aligns_across_a_depth_mismatch() -> None:
    """`POShipTo.City` is three deep; `DeliverTo.Address.City` is four.

    `C§4.7` is a tree algorithm, not a level-by-level one, and this is the assertion
    that keeps it that way.
    """
    match = _f25()
    for leaf in ("City", "Street"):
        aligned, _ = match.best_match(("PO", "POShipTo", leaf))
        assert aligned == ("PurchaseOrder", "DeliverTo", "Address", leaf)
    assert len(("PO", "POShipTo", "City")) != len(("PurchaseOrder", "DeliverTo", "Address", "City"))


def test_f25_matches_the_two_container_nodes_the_slide_draws() -> None:
    """The slide's compound correspondences: `Item ↔ Item` and `POShipTo ↔ DeliverTo`.

    `Item ↔ Item` is the highest-scoring internal pair, and it has to be — it is what
    carries `UoM` and `Line`. `POShipTo ↔ DeliverTo` share no token at all, so the
    whole of their score is their subtrees agreeing.
    """
    match = _f25()
    items = match.node(("PO", "POLines", "Item"), ("PurchaseOrder", "Items", "Item"))
    ship_to = match.node(("PO", "POShipTo"), ("PurchaseOrder", "DeliverTo"))
    assert items == pytest.approx(0.914, abs=5e-4)
    assert items == max(match.nodes.values())
    assert not token_set("POShipTo") & token_set("DeliverTo")
    # They share no token; the 0.107 the name signal does give them is edit distance
    # between `ship` and `deliver`, which is noise. Nearly all of 0.383 is the subtrees.
    assert _f25_name_similarity("POShipTo", "DeliverTo") == pytest.approx(0.107, abs=5e-4)
    assert ship_to == pytest.approx(0.383, abs=5e-4)


# ── criterion 3: same-source structure beats unrelated cross-source (D-031) ─────


def _attribute_paths(descriptor: SourceDescriptor, relation: str) -> list[tuple[str, ...]]:
    """Every leaf path of one relation, as `Ssim` addresses them."""
    return [
        (descriptor.source_id, relation, a.name) for a in descriptor.relation(relation).attributes
    ]


UNRELATED_ANPR = ("cameras", "observed_vehicle")
"""The `anpr` relations that do **not** carry the shared key.

`anpr.plate_reads` is excluded from "unrelated" by name and on purpose (`D-031`): it
holds `plate_text`, the shared key, so `registration_mark ↔ plate_text` at 0.868 is the
correspondence the federation is built on. A structural matcher that ranked it below an
unrelated same-source pair would be broken, and the criterion is about `rto`'s tree.
"""


def test_same_source_relations_outrank_unrelated_cross_source_ones() -> None:
    """Acceptance criterion 3, at relation level — the cleaner statement of it."""
    within = ssim(tree_of(RTO), tree_of(RTO))
    across = ssim(tree_of(RTO), tree_of(ANPR))
    same_source = {
        name: within.node(("rto", "registration"), ("rto", name))
        for name in ("owner", "fitness", "hypothecation")
    }
    unrelated = {
        name: across.node(("rto", "registration"), ("anpr", name)) for name in UNRELATED_ANPR
    }
    assert min(same_source.values()) > max(unrelated.values()), (same_source, unrelated)
    assert same_source["fitness"] == pytest.approx(0.566, abs=5e-4)
    assert unrelated["cameras"] == pytest.approx(0.399, abs=5e-4)

    # And the one anpr relation that beats them is the one sharing the key.
    shared = across.node(("rto", "registration"), ("anpr", "plate_reads"))
    assert shared > max(same_source.values())
    assert shared == pytest.approx(0.713, abs=5e-4)


def test_registration_attributes_score_higher_against_fitness_than_unrelated_anpr() -> None:
    """Acceptance criterion 3 as written, on both aggregations (`D-031`)."""
    within = ssim(tree_of(RTO), tree_of(RTO))
    across = ssim(tree_of(RTO), tree_of(ANPR))
    registration = _attribute_paths(RTO, "registration")
    fitness = _attribute_paths(RTO, "fitness")
    unrelated = [p for name in UNRELATED_ANPR for p in _attribute_paths(ANPR, name)]

    all_pairs_fitness = mean(within.leaf(a, b) for a in registration for b in fitness)
    all_pairs_unrelated = mean(across.leaf(a, b) for a in registration for b in unrelated)
    assert all_pairs_fitness > all_pairs_unrelated
    assert (all_pairs_fitness, all_pairs_unrelated) == (
        pytest.approx(0.503, abs=5e-4),
        pytest.approx(0.456, abs=5e-4),
    )

    best_fitness = mean(max(within.leaf(a, b) for b in fitness) for a in registration)
    best_unrelated = mean(max(across.leaf(a, b) for b in unrelated) for a in registration)
    assert best_fitness > best_unrelated
    assert (best_fitness, best_unrelated) == (
        pytest.approx(0.628, abs=5e-4),
        pytest.approx(0.579, abs=5e-4),
    )


def test_the_foreign_key_vicinity_widens_criterion_three_it_does_not_create_it() -> None:
    """What `D-030` item 5 is actually worth, measured rather than asserted.

    Criterion 3 holds without the cross-edges too, so the honest claim is about
    *margin*, not truth: at relation level the gap between `registration ↔ fitness`
    and `registration ↔ anpr.cameras` is 0.068 without the vicinity and 0.167 with
    it, and 0.068 across scores that span 0.33 to 0.71 is too thin to call structure.

    The one place it does decide the outcome is the aggregation over **all** of
    `anpr`: without the vicinity `fitness` loses outright (0.448 against 0.488), which
    is the reading `D-031` rejects — so the mechanism is justified by the margin, and
    the reading is justified separately.
    """
    plain_rto = SchemaTree(root=tree_of(RTO).root)
    plain_anpr = SchemaTree(root=tree_of(ANPR).root)
    within = ssim(plain_rto, plain_rto)
    across = ssim(plain_rto, plain_anpr)

    without = within.node(("rto", "registration"), ("rto", "fitness")) - across.node(
        ("rto", "registration"), ("anpr", "cameras")
    )
    with_edges = ssim(tree_of(RTO), tree_of(RTO)).node(
        ("rto", "registration"), ("rto", "fitness")
    ) - ssim(tree_of(RTO), tree_of(ANPR)).node(("rto", "registration"), ("anpr", "cameras"))
    assert without == pytest.approx(0.068, abs=5e-4)
    assert with_edges == pytest.approx(0.167, abs=5e-4)

    registration = _attribute_paths(RTO, "registration")
    fitness = _attribute_paths(RTO, "fitness")
    all_anpr = [p for r in ANPR.relations for p in _attribute_paths(ANPR, r.name)]
    assert mean(within.leaf(a, b) for a in registration for b in fitness) == pytest.approx(
        0.448, abs=5e-4
    )
    assert mean(across.leaf(a, b) for a in registration for b in all_anpr) == pytest.approx(
        0.488, abs=5e-4
    )


def test_the_published_table_is_the_tested_numbers() -> None:
    """The report and the assertions must not be able to drift apart.

    `python -m match.ssim` is what the `§8.3` report quotes, so it reads the same
    function the tests above pin. A separate code path for the printed table is how a
    report ends up quoting numbers no test ever checked.
    """
    table = shared_key_table(FIVE, MEDIATED_SCHEMA)
    vrn = ("global", "Vehicle", "vrn")
    for key, score in table.items():
        source = next(d for d in FIVE if d.source_id == key[0])
        assert _match(source).leaf(key, vrn) == score
    assert len(table) == 9
    rendered = format_shared_key_table(FIVE, MEDIATED_SCHEMA)
    for key in table:
        assert ".".join(key) in rendered
    assert "D-027" in rendered

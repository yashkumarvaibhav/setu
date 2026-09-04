"""Blocking before comparison (`SETU-0020`, `§8.2`, `C§4.6` step 5).

`§4`'s five sources declare about forty attributes and `§7` declares fifty. Comparing
every source attribute against every global one is 2,000 pairs, each needing a linguistic
score, a structural score and an instance score. `C§4.6` step 5 says cluster first.

The rule is **cheap and it must never lose a true pair**. A block that is wrong is worse
than no block at all: the pair it drops never reaches the review queue, so a human never
sees it and the recall loss is invisible — it looks like a scoring problem forever after.

A pair survives if **either** signal fires:

* **keyword overlap** — any shared token after the thesaurus has run, taking the
  relation name as context as well as the attribute name (`C§4.4`).
* **both attributes carry a date** — that is, both declare a `date_format`, whatever
  their storage type. `insurance.start_dt` is a `STRING` holding `DD-MM-YYYY` and
  `InsuranceCover.valid_from` is a `DATE` (`H3`); they share no token at all, and a
  keyword-only block loses that correspondence silently.

Both of those were measured rather than assumed. Against nineteen hand-checked true
correspondences, keyword-only blocking dropped three — `start_dt → valid_from`,
`end_dt → valid_to` and `recovery_status → resolution` — a 16% recall loss before any
score was computed. The date signal recovers the first two; a `resolution -> status`
thesaurus entry recovers the third.

Datatype compatibility is applied as a filter on top, and on this schema it removes
almost nothing: `theft` renders everything as text (`H9`) and text pairs with anything,
so the type signal is nearly free of information here. It is kept because it costs one
comparison and would matter on a schema with fewer textual columns — but the reduction
this module achieves comes from keywords, and claiming otherwise would be claiming a
result the numbers do not support.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from common.descriptor import SourceDescriptor
from common.vocabulary import AttributeType

from .global_schema import MEDIATED_SCHEMA
from .tokens import qualified_token_set

TEXTUAL = frozenset({AttributeType.STRING})
TEMPORAL = frozenset({AttributeType.DATE, AttributeType.TIMESTAMP})
NUMERIC = frozenset({AttributeType.INTEGER, AttributeType.DECIMAL, AttributeType.FLOAT})
BOOLEAN = frozenset({AttributeType.BOOLEAN})


def type_compatible(left: AttributeType, right: AttributeType) -> bool:
    """Could these two hold the same information?

    Deliberately permissive, and `H3`/`H9` are why. `insurance.start_dt` is a `STRING`
    holding a date and `InsuranceCover.valid_from` is a `DATE`; `theft` renders every
    value as text. A strict type equality here would block the two conflicts the project
    is built to demonstrate before the matcher ever scored them.
    """
    if left is right:
        return True
    # Text pairs with anything: it is what an untyped source looks like (`H9`).
    if left in TEXTUAL or right in TEXTUAL:
        return True
    if left in TEMPORAL and right in TEMPORAL:
        return True
    if left in NUMERIC and right in NUMERIC:
        return True
    return not (left in BOOLEAN or right in BOOLEAN)


@dataclass(frozen=True)
class CandidatePair:
    """One source attribute against one global attribute (`D-010`)."""

    source_id: str
    source_relation: str
    source_attribute: str
    global_relation: str
    global_attribute: str

    def describe(self) -> str:
        return (
            f"{self.source_id}.{self.source_relation}.{self.source_attribute}"
            f" -> {self.global_relation}.{self.global_attribute}"
        )


@dataclass(frozen=True)
class Blocking:
    """What the block kept, and what it cost."""

    pairs: tuple[CandidatePair, ...]
    naive_count: int

    @property
    def kept(self) -> int:
        return len(self.pairs)

    @property
    def reduction(self) -> float:
        if self.naive_count == 0:
            return 0.0
        return 1.0 - (self.kept / self.naive_count)

    def describe(self) -> str:
        return (
            f"{self.kept} candidate pairs from {self.naive_count} naive "
            f"({self.reduction * 100:.0f}% fewer)"
        )


def candidate_pairs(
    sources: Iterable[SourceDescriptor],
    target: SourceDescriptor = MEDIATED_SCHEMA,
) -> Blocking:
    """Every source attribute against every global one, blocked (`C§4.6` step 5)."""
    source_attributes = [
        (descriptor.source_id, relation.name, attribute)
        for descriptor in sources
        for relation in descriptor.relations
        for attribute in relation.attributes
    ]
    global_attributes = [
        (relation.name, attribute)
        for relation in target.relations
        for attribute in relation.attributes
    ]
    naive = len(source_attributes) * len(global_attributes)

    kept: list[CandidatePair] = []
    global_tokens = {
        (relation, attribute.name): qualified_token_set(relation, attribute.name)
        for relation, attribute in global_attributes
    }
    for source_id, relation_name, attribute in source_attributes:
        tokens = qualified_token_set(relation_name, attribute.name)
        for global_relation, global_attribute in global_attributes:
            if not type_compatible(attribute.declared_type, global_attribute.declared_type):
                continue
            shared = tokens & global_tokens[(global_relation, global_attribute.name)]
            both_dates = (
                attribute.date_format is not None
                and global_attribute.date_format is not None
            )
            if not shared and not both_dates:
                continue
            kept.append(
                CandidatePair(
                    source_id=source_id,
                    source_relation=relation_name,
                    source_attribute=attribute.name,
                    global_relation=global_relation,
                    global_attribute=global_attribute.name,
                )
            )
    return Blocking(pairs=tuple(kept), naive_count=naive)


def keyword_blocked(
    sources: Iterable[SourceDescriptor],
    target: SourceDescriptor = MEDIATED_SCHEMA,
) -> Blocking:
    """The stricter block: shared keyword **required**, no date signal.

    Not what the matcher uses. It is computed so the cost of strictness is a number
    rather than an assertion — a test asserts which true correspondences it loses, so
    that if someone later "simplifies" the block to this, the three pairs it drops fail
    loudly instead of becoming an unexplained dip in recall.
    """
    source_attributes = [
        (descriptor.source_id, relation.name, attribute)
        for descriptor in sources
        for relation in descriptor.relations
        for attribute in relation.attributes
    ]
    global_attributes = [
        (relation.name, attribute)
        for relation in target.relations
        for attribute in relation.attributes
    ]
    kept: list[CandidatePair] = []
    for source_id, relation_name, attribute in source_attributes:
        tokens = qualified_token_set(relation_name, attribute.name)
        for global_relation, global_attribute in global_attributes:
            if tokens & qualified_token_set(global_relation, global_attribute.name):
                kept.append(
                    CandidatePair(
                        source_id=source_id,
                        source_relation=relation_name,
                        source_attribute=attribute.name,
                        global_relation=global_relation,
                        global_attribute=global_attribute.name,
                    )
                )
    return Blocking(
        pairs=tuple(kept),
        naive_count=len(source_attributes) * len(global_attributes),
    )


def pairs_for(blocking: Blocking, source_id: str) -> Sequence[CandidatePair]:
    return [pair for pair in blocking.pairs if pair.source_id == source_id]

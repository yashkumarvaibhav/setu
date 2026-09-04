"""Constraint gate (`SETU-0024`, `§8.2`, `C§4.4`, `C§9`).

After scoring, a pair is *demoted* — never promoted — when types are incompatible,
when a declared key is paired with a nullable attribute, or when the pair is on
the `H13` false-friend blocklist. Demotion is recorded with its reason; it is
evidence, not a silent filter.

The blocklist is a **constraint**, not a gold-set lookup. The gold set measures
whether the matcher said no; the blocklist is why it is allowed to. They cover
the same six source-to-global pairings because `H13` designed them that way, and
a test asserts the coverage so neither can drift.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final

from common.descriptor import AttributeDescriptor

from .cluster import type_compatible
from .config import MatcherConfig

type PairKey = tuple[str, str, str, str, str]
type SourceAttr = tuple[str, str, str]


class Verdict(StrEnum):
    """`§8.3`. The band between propose and reject is a queue, not a coin flip."""

    PROPOSED = "proposed"
    NEEDS_REVIEW = "needs_review"
    REJECTED = "rejected"


# Ranked worst → best so a demotion is a decrease. A promotion would be an increase,
# and apply_gate refuses to produce one.
_RANK: Final[dict[Verdict, int]] = {
    Verdict.REJECTED: 0,
    Verdict.NEEDS_REVIEW: 1,
    Verdict.PROPOSED: 2,
}


H13_BLOCKLIST: Final[frozenset[PairKey]] = frozenset(
    {
        ("insurance", "policy", "pol_status", "Adverse", "resolution"),
        ("insurance", "policy", "pol_status", "Enforcement", "case_status"),
        ("theft", "theft_report", "recovery_status", "InsuranceCover", "cover_status"),
        ("theft", "theft_report", "recovery_status", "Enforcement", "case_status"),
        ("morth", "enforcement_case", "status", "InsuranceCover", "cover_status"),
        ("morth", "enforcement_case", "status", "Adverse", "resolution"),
    }
)
"""The six source-to-global pairings `H13` exists to make the matcher reject.

Each is a column called 'status' (or a synonym the thesaurus will treat as one)
pointed at the wrong global status-like attribute. The three *true* sides —
`pol_status → cover_status`, `recovery_status → resolution`,
`status → case_status` — are not on this list.
"""


SOURCE_FALSE_FRIENDS: Final[tuple[tuple[SourceAttr, SourceAttr], ...]] = (
    (
        ("theft", "theft_report", "recovery_status"),
        ("insurance", "policy", "pol_status"),
    ),
    (
        ("theft", "theft_report", "recovery_status"),
        ("morth", "enforcement_case", "status"),
    ),
    (
        ("insurance", "policy", "pol_status"),
        ("morth", "enforcement_case", "status"),
    ),
)
"""Source-to-source `H13` pairings, for the report's rejected list.

The matcher emits source-to-global groups (`D-010`). These three are the
evidence that the three columns are not equivalent to *each other* either —
including the owner-check pair `theft.recovery_status ↔ insurance.pol_status`.
"""


def classify(score: float, config: MatcherConfig) -> Verdict:
    """`§8.3` / `D-006`: ≥ propose → proposed; < reject → rejected; else review."""
    if score >= config.propose:
        return Verdict.PROPOSED
    if score < config.reject:
        return Verdict.REJECTED
    return Verdict.NEEDS_REVIEW


def _demote(verdict: Verdict) -> Verdict:
    if verdict is Verdict.PROPOSED:
        return Verdict.NEEDS_REVIEW
    return Verdict.REJECTED


def apply_gate(
    *,
    source_id: str,
    source_relation: str,
    source_attribute: str,
    global_relation: str,
    global_attribute: str,
    source_attr: AttributeDescriptor,
    global_attr: AttributeDescriptor,
    scored: float,
    verdict: Verdict,
    config: MatcherConfig,
) -> tuple[Verdict, tuple[str, ...]]:
    """Apply the constraint gate. `scored` and `config` are accepted so a caller
    can show them as evidence; the gate does not recompute a score, and it does
    not use `scored` to promote.

    Returns the (possibly demoted) verdict and the reasons, in the order the
    rules fired.
    """
    del scored, config  # evidence for the caller; the gate does not re-score.
    original = verdict
    reasons: list[str] = []

    if not type_compatible(source_attr.declared_type, global_attr.declared_type):
        reasons.append(
            "incompatible types: "
            f"{source_attr.declared_type} vs {global_attr.declared_type}"
        )
        verdict = _demote(verdict)

    if (source_attr.is_key and global_attr.nullable) or (
        global_attr.is_key and source_attr.nullable
    ):
        reasons.append(
            "key-versus-nullable: a declared key does not match a nullable attribute"
        )
        verdict = _demote(verdict)

    pair: PairKey = (
        source_id,
        source_relation,
        source_attribute,
        global_relation,
        global_attribute,
    )
    if pair in H13_BLOCKLIST:
        reasons.append(
            "H13 false-friend blocklist: "
            f"{source_id}.{source_attribute} is not "
            f"{global_relation}.{global_attribute} — three columns called "
            "status, none equivalent (C§9)"
        )
        verdict = Verdict.REJECTED

    if _RANK[verdict] > _RANK[original]:
        raise RuntimeError(
            f"constraint gate promoted {original} to {verdict}; "
            "§8.2 says it may only demote"
        )
    return verdict, tuple(reasons)

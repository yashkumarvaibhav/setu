"""Review-queue assembly (`SETU-0025`, `§8.3`, `§19.4`).

The store holds decisions. This module is what the reviewer (and later
`SETU-0042`) reads: the queue grouped the way `UIUX.md` S4 draws it, the
matcher's precision and recall, and the `SETU-0023` probe-set delta so a
reviewer can see how much to trust what they are approving.

A missing metric is omitted, never zero-filled (`§14.2`). Precision of 0.0
would mean "we measured and found nothing"; it must not mean "we have not
run the matcher yet".
"""

from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from common.context import core_view
from common.profile import AttributeProfile
from mediator.normalize import canon_vrn

from .config import default_config
from .gate import SOURCE_FALSE_FRIENDS
from .global_schema import MEDIATED_SCHEMA
from .isim import isim
from .store import (
    Correspondence,
    CorrespondenceStore,
    MatchDiff,
    ReviewState,
    load_store,
)
from .wsim import MatchResult, metrics_against_gold, run_matcher

type AttrKey = tuple[str, str, str]

SHARED_KEY: Final[tuple[AttrKey, ...]] = (
    ("anpr", "plate_reads", "plate_text"),
    ("insurance", "policy", "vehicle_regn"),
    ("rto", "registration", "registration_mark"),
    ("theft", "theft_report", "veh_reg_num"),
    ("morth", "enforcement_case", "vehicle_id"),
)

# A review ordering is not a fourth matcher signal. It never changes Wsim, the
# matcher verdict, or the compiler gate. It answers the separate operational
# question: which uncertain pairing should a reviewer inspect first?
QUERY_IMPACT: Final[dict[str, tuple[str, ...]]] = {
    "Vehicle": ("Q1", "Q4"),
    "Owner": ("Q1", "Q4"),
    "InsuranceCover": ("Q1", "Q2", "Q4"),
    "Sighting": ("Q1", "Q2", "Q3", "Q4"),
    "Legal": ("Q1", "Q4"),
    "Adverse": ("Q1", "Q3", "Q4"),
    "Enforcement": ("Q1", "Q4"),
}


@dataclass(frozen=True)
class ReviewPriority:
    """Evidence for ordering the human review queue, never a truth score."""

    score: float
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class ProbePair:
    left: str
    right: str
    raw: float
    normalized: float
    already_aligned: bool

    @property
    def gain(self) -> float:
        return self.normalized - self.raw

    def to_dict(self) -> dict[str, object]:
        return {
            "left": self.left,
            "right": self.right,
            "raw": self.raw,
            "normalized": self.normalized,
            "gain": self.gain,
            "already_aligned": self.already_aligned,
        }


@dataclass(frozen=True)
class ProbeDelta:
    """The `SETU-0023` raw-vs-normalized overlap, for the `§19.4` header.

    `raw` and `normalized` are means over the cross-format shared-key pairs —
    the nine pairs whose raw overlap is the demonstration. The already-aligned
    `insurance`/`morth` pair is reported beside them, never mixed into `raw`.
    Either mean is `None` when that side was not measured.
    """

    raw: float | None
    normalized: float | None
    pairs: tuple[ProbePair, ...]

    @property
    def gain(self) -> float | None:
        if self.raw is None or self.normalized is None:
            return None
        return self.normalized - self.raw

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw": self.raw,
            "normalized": self.normalized,
            "gain": self.gain,
            "pairs": [pair.to_dict() for pair in self.pairs],
        }


def _label(key: AttrKey) -> str:
    return f"{key[0]}.{key[1]}.{key[2]}"


def probe_set_delta(profiles: Mapping[AttrKey, AttributeProfile]) -> ProbeDelta | None:
    """`SETU-0023` step 5, computed from the profiles the matcher just used.

    Returns `None` when fewer than two shared-key columns are present — a
    source that did not answer is not a source whose overlap is zero.
    """
    available = [key for key in SHARED_KEY if key in profiles]
    if len(available) < 2:
        return None
    pairs: list[ProbePair] = []
    raw_cross: list[float] = []
    normalized_cross: list[float] = []
    for left, right in itertools.combinations(available, 2):
        match = isim(profiles[left], profiles[right], normalize=canon_vrn)
        aligned = {left[0], right[0]} == {"insurance", "morth"}
        pairs.append(
            ProbePair(
                left=_label(left),
                right=_label(right),
                raw=match.raw_overlap,
                normalized=match.value_overlap,
                already_aligned=aligned,
            )
        )
        if not aligned:
            raw_cross.append(match.raw_overlap)
            normalized_cross.append(match.value_overlap)
    return ProbeDelta(
        raw=(sum(raw_cross) / len(raw_cross)) if raw_cross else None,
        normalized=(
            sum(normalized_cross) / len(normalized_cross) if normalized_cross else None
        ),
        pairs=tuple(pairs),
    )


def _profiles_from_snapshot(
    sources: Mapping[str, Any],
) -> dict[AttrKey, AttributeProfile]:
    built: dict[AttrKey, AttributeProfile] = {}
    for source_id, snapshot in sources.items():
        profile = getattr(snapshot, "profile", None)
        if profile is None:
            continue
        for attribute in profile.attributes:
            built[(source_id, attribute.relation, attribute.attribute)] = attribute
    return built


def run_matcher_inputs(root: Path) -> tuple[MatchResult, dict[AttrKey, AttributeProfile]]:
    """Snapshot if one exists, otherwise the offline corpus (`SETU-0024`).

    The snapshot is what an integrator outside an autonomous source actually
    gets (`§8.1`). The offline path lets the review API work when the wrappers
    are down — and says nothing about those wrappers having answered.
    """
    from match.snapshot import SnapshotError, read

    try:
        snapshot = read(root)
    except SnapshotError:
        snapshot = None

    if snapshot is not None and snapshot.sources:
        profiles = _profiles_from_snapshot(snapshot.sources)
        # theft's CSV `/profile` does not round-trip to a SourceProfile
        # (`mediator.catalog.fetch_profile` returns NOT_SUPPORTED). Filling
        # only the gaps from the seeded corpus keeps Isim for that source
        # rather than scoring a missing profile as a blank one (`§14.2`).
        missing_sources = {
            source_id
            for source_id, _snapshot in snapshot.sources.items()
            if _snapshot.profile is None
        }
        if missing_sources:
            from match.offline import offline_profiles

            for key, profile in offline_profiles().items():
                if key[0] in missing_sources:
                    profiles.setdefault(key, profile)
        result = run_matcher(
            tuple(core_view(d) for d in snapshot.descriptors()),
            MEDIATED_SCHEMA,
            profiles=profiles or None,
            normalize=canon_vrn,
        )
        return result, profiles

    from match.offline import FIVE_DESCRIPTORS, offline_profiles

    profiles = dict(offline_profiles())
    result = run_matcher(
        FIVE_DESCRIPTORS,
        MEDIATED_SCHEMA,
        profiles=profiles,
        normalize=canon_vrn,
    )
    return result, profiles


def run_into_store(root: Path, store: CorrespondenceStore | None = None) -> MatchDiff:
    """Run the matcher and merge. Human decisions already in `store` survive."""
    held = store if store is not None else load_store(root)
    result, profiles = run_matcher_inputs(root)
    metrics = metrics_against_gold(result)
    delta = probe_set_delta(profiles)
    return held.ingest(
        result,
        profiles=profiles,
        metrics=metrics,
        probe=None if delta is None else delta.to_dict(),
    )


def queue_document(store: CorrespondenceStore) -> dict[str, Any]:
    """The `/match/queue` body: scores, review evidence, and completeness.

    `NEEDS_REVIEW` is ordered by operational value, not alphabetically. A high
    priority asks for a person's attention; it does not authorize a mapping.
    Only an explicit accept continues to make a pairing visible to the compiler.
    """
    metrics = store.metrics()
    probe = store.probe_delta()
    completeness = store.completeness()
    accepted = store.accepted_set()
    last_diff = store.last_diff()
    all_items = store.all()
    sections = {
        "proposed": _rows_for(store.in_state(ReviewState.PROPOSED), all_items),
        "needs_review": _rows_for(store.in_state(ReviewState.NEEDS_REVIEW), all_items),
        "rejected": _rows_for(store.in_state(ReviewState.REJECTED), all_items),
        "accepted": _rows_for(store.in_state(ReviewState.ACCEPTED), all_items),
    }
    config = default_config()
    return {
        "precision": None if metrics is None else metrics.precision,
        "recall": None if metrics is None else metrics.recall,
        "labelled": None if metrics is None else metrics.labelled,
        "probe_set_delta": probe,
        "completeness": completeness.to_dict(),
        "accepted_version": accepted.content_hash,
        "diff": None if last_diff is None else last_diff.to_dict(),
        "weights": {
            "w_L": config.w_L,
            "w_S": config.w_S,
            "w_I": config.w_I,
            "propose": config.propose,
            "reject": config.reject,
        },
        "h13_source_pairs": _h13_source_pairs(),
        **sections,
    }


def _rows_for(
    items: Sequence[Correspondence],
    all_items: Sequence[Correspondence],
) -> list[dict[str, Any]]:
    """Render queue rows and rank only the human-review band.

    The other states retain the stable ledger order. Ranking rejected items
    would make a safety gate look negotiable, and ranking proposed items would
    imply that the reviewer should second-guess an automatic suggestion first.
    """
    rows: list[dict[str, Any]] = []
    for item in items:
        row = item.to_dict()
        if item.state is ReviewState.NEEDS_REVIEW:
            priority = review_priority(item, all_items)
            row["review_priority"] = priority.score
            row["priority_reasons"] = list(priority.reasons)
        rows.append(row)
    if items and items[0].state is ReviewState.NEEDS_REVIEW:
        rows.sort(
            key=lambda row: (
                -float(row["review_priority"]),
                -float(row["wsim"]),
                str(row["source_id"]),
                str(row["source_relation"]),
                str(row["source_attribute"]),
            )
        )
    return rows


def review_priority(
    item: Correspondence,
    all_items: Sequence[Correspondence],
) -> ReviewPriority:
    """Rank uncertain pairings by impact and independent supporting evidence.

    The formula is deliberately deterministic and visible to the reviewer:

    * query impact: an unmapped target can block one or more Q1--Q4 views;
    * threshold proximity: a near-threshold score is a useful expert decision;
    * relation support: other proposed or accepted fields connect the same
      source relation to the same global relation;
    * signal disagreement: a wide Lsim/Ssim/Isim spread needs human judgement.

    This is review triage, not re-scoring. In particular it cannot overcome the
    H13 gate or move a row into `PROPOSED`.
    """
    config = default_config()
    accepted_targets = {
        (member.global_relation, member.global_attribute)
        for member in all_items
        if member.state is ReviewState.ACCEPTED
    }
    target = (item.global_relation, item.global_attribute)
    queries = QUERY_IMPACT.get(item.global_relation, ())
    target_unmapped = target not in accepted_targets
    impact = (len(queries) / 4.0) if target_unmapped else 0.0

    band_width = config.propose - config.reject
    proximity = max(0.0, 1.0 - abs(config.propose - item.wsim) / band_width)

    siblings = [
        other
        for other in all_items
        if other.key != item.key
        and other.source_id == item.source_id
        and other.source_relation == item.source_relation
        and other.global_relation == item.global_relation
        and other.state in {ReviewState.PROPOSED, ReviewState.ACCEPTED}
    ]
    sibling_mean = (sum(other.wsim for other in siblings) / len(siblings)) if siblings else 0.0
    relation_support = min(1.0, len(siblings) / 2.0) * sibling_mean

    signals = [item.lsim, item.ssim]
    if item.isim is not None:
        signals.append(item.isim)
    disagreement = max(signals) - min(signals)

    score = 0.35 * impact + 0.25 * proximity + 0.25 * relation_support + 0.15 * disagreement
    reasons: list[str] = []
    if target_unmapped and queries:
        reasons.append(f"Can unblock {', '.join(queries)} through {item.global_relation}.")
    gap = config.propose - item.wsim
    if gap >= 0:
        reasons.append(f"Wsim is {gap:.3f} below the proposal threshold.")
    if siblings:
        reasons.append(
            f"{len(siblings)} accepted or proposed sibling mapping(s) support "
            f"{item.source_id}.{item.source_relation} → {item.global_relation}."
        )
    if disagreement >= 0.20:
        reasons.append(f"Signals disagree by {disagreement:.3f}; expert judgement is useful.")
    if not reasons:
        reasons.append("Needs a human decision before it can affect an integrated result.")
    return ReviewPriority(score=score, reasons=tuple(reasons))


def _h13_source_pairs() -> list[dict[str, str]]:
    """Recorded `H13` source-to-source false friends (`§5`, `C§9`). Not a rescore."""
    reason = (
        "H13 false-friend rule: three columns called status, none equivalent (C§9)"
    )
    return [
        {
            "left": f"{left[0]}.{left[1]}.{left[2]}",
            "right": f"{right[0]}.{right[1]}.{right[2]}",
            "left_short": f"{left[0]}.{left[2]}",
            "right_short": f"{right[0]}.{right[2]}",
            "reason": reason,
        }
        for left, right in SOURCE_FALSE_FRIENDS
    ]

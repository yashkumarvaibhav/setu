"""Wsim combiner (`SETU-0024`, `§8.2`, `C§4.8`, `D-006`, `D-010`, `D-034`).

Weighted combination of the three signals, a demote-only constraint gate, and
the source-to-global correspondence groups that `§9` compiles. Weights and
thresholds come from :mod:`match.config`; this file does not contain them.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from common.descriptor import AttributeDescriptor, SourceDescriptor
from common.profile import AttributeProfile

from .cluster import CandidatePair, candidate_pairs
from .config import MatcherConfig, default_config
from .gate import Verdict, apply_gate, classify
from .global_schema import GLOBAL_ATTRIBUTES, MEDIATED_SCHEMA
from .gold import GOLD_SET
from .isim import Normalizer, isim
from .lsim import lsim
from .ssim import ssim, tree_of

type PairKey = tuple[str, str, str, str, str]
type AttrKey = tuple[str, str, str]
type SignalSet = frozenset[str]

ALL_SIGNALS: Final[SignalSet] = frozenset({"L", "S", "I"})
LINGUISTIC: Final[SignalSet] = frozenset({"L"})
PLUS_STRUCTURAL: Final[SignalSet] = frozenset({"L", "S"})


def wsim_module_path() -> Path:
    """Where the combiner lives — the no-literals test pins this file."""
    return Path(__file__).resolve()


def combine(
    linguistic: float,
    structural: float,
    instance: float | None,
    config: MatcherConfig,
    *,
    signals: SignalSet = ALL_SIGNALS,
) -> float:
    """`Wsim = w_L·Lsim + w_S·Ssim + w_I·Isim`, over the signals that exist.

    An absent instance score is omitted and the remaining weights are renormalized
    (`D-033`, `D-030`, `§14.2`). Scoring it zero would spend `w_I` of the formula
    on a quantity that was not observed — a source that did not answer, arriving
    in the combiner. Ablation passes a smaller `signals` set so 'Lsim alone'
    means the linguistic number, not the linguistic number times `w_L`.
    """
    parts: list[tuple[float, float]] = []
    if "L" in signals:
        parts.append((config.w_L, linguistic))
    if "S" in signals:
        parts.append((config.w_S, structural))
    if "I" in signals and instance is not None:
        parts.append((config.w_I, instance))
    total = sum(weight for weight, _ in parts)
    if total == 0.0:
        return 0.0
    return sum(weight * value for weight, value in parts) / total


def _attribute(
    descriptor: SourceDescriptor, relation: str, name: str
) -> AttributeDescriptor:
    for attribute in descriptor.relation(relation).attributes:
        if attribute.name == name:
            return attribute
    raise KeyError(f"{descriptor.source_id}.{relation} has no attribute {name!r}")


@dataclass(frozen=True)
class ScoredPair:
    """One source attribute against one global attribute, with evidence."""

    source_id: str
    source_relation: str
    source_attribute: str
    global_relation: str
    global_attribute: str
    lsim: float
    ssim: float
    isim: float | None
    wsim: float
    verdict: Verdict
    demotions: tuple[str, ...]
    source_attr: AttributeDescriptor
    global_attr: AttributeDescriptor

    @property
    def key(self) -> PairKey:
        return (
            self.source_id,
            self.source_relation,
            self.source_attribute,
            self.global_relation,
            self.global_attribute,
        )

    def describe(self) -> str:
        return (
            f"{self.source_id}.{self.source_relation}.{self.source_attribute} "
            f"→ {self.global_relation}.{self.global_attribute}"
        )


@dataclass(frozen=True)
class CorrespondenceGroup:
    """One global attribute and every source attribute that currently feeds it."""

    global_relation: str
    global_attribute: str
    members: tuple[ScoredPair, ...]

    def describe(self) -> str:
        return f"{self.global_relation}.{self.global_attribute}"


@dataclass(frozen=True)
class MatchResult:
    """The matcher's deliverable: groups, the unmapped rest, and every scored pair."""

    config: MatcherConfig
    pairs: tuple[ScoredPair, ...]
    groups: tuple[CorrespondenceGroup, ...]
    unmapped: tuple[tuple[str, str], ...]
    blocked: frozenset[PairKey]

    def group(self, relation: str, attribute: str) -> CorrespondenceGroup | None:
        for candidate in self.groups:
            if candidate.global_relation == relation and candidate.global_attribute == attribute:
                return candidate
        return None

    def score_for(self, key: PairKey) -> ScoredPair | None:
        for pair in self.pairs:
            if pair.key == key:
                return pair
        return None


@dataclass(frozen=True)
class GoldSlice:
    """Precision and recall on the labelled set, under one signal combination."""

    precision: float
    recall: float
    true_positives: frozenset[PairKey]
    false_positives: frozenset[PairKey]
    false_negatives: frozenset[PairKey]


@dataclass(frozen=True)
class Ablation:
    linguistic: GoldSlice
    plus_structural: GoldSlice
    hybrid: GoldSlice


@dataclass(frozen=True)
class GoldMetrics:
    labelled: int
    precision: float
    recall: float
    true_positives: frozenset[PairKey]
    false_positives: frozenset[PairKey]
    false_negatives: frozenset[PairKey]
    ablation: Ablation
    weights: MatcherConfig

    def to_json(self) -> str:
        def slice_dump(row: GoldSlice) -> dict[str, float | int]:
            return {
                "precision": row.precision,
                "recall": row.recall,
                "true_positives": len(row.true_positives),
                "false_positives": len(row.false_positives),
                "false_negatives": len(row.false_negatives),
            }

        payload = {
            "labelled": self.labelled,
            "precision": self.precision,
            "recall": self.recall,
            "true_positives": len(self.true_positives),
            "false_positives": len(self.false_positives),
            "false_negatives": len(self.false_negatives),
            "weights": {
                "w_L": self.weights.w_L,
                "w_S": self.weights.w_S,
                "w_I": self.weights.w_I,
            },
            "thresholds": {
                "propose": self.weights.propose,
                "reject": self.weights.reject,
            },
            "ablation": {
                "linguistic": slice_dump(self.ablation.linguistic),
                "plus_structural": slice_dump(self.ablation.plus_structural),
                "hybrid": slice_dump(self.ablation.hybrid),
            },
        }
        return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def _rate(numerator: int, denominator: int) -> float:
    if denominator == 0:
        return 0.0
    return numerator / denominator


def _slice_from(
    pairs: Mapping[PairKey, ScoredPair],
    config: MatcherConfig,
    signals: SignalSet,
) -> GoldSlice:
    true_positives: set[PairKey] = set()
    false_positives: set[PairKey] = set()
    false_negatives: set[PairKey] = set()
    matches = 0
    for gold in GOLD_SET:
        if gold.is_match:
            matches += 1
        scored = pairs[gold.key]
        weighted = combine(
            scored.lsim, scored.ssim, scored.isim, config, signals=signals
        )
        verdict = classify(weighted, config)
        verdict, _reasons = apply_gate(
            source_id=scored.source_id,
            source_relation=scored.source_relation,
            source_attribute=scored.source_attribute,
            global_relation=scored.global_relation,
            global_attribute=scored.global_attribute,
            source_attr=scored.source_attr,
            global_attr=scored.global_attr,
            scored=weighted,
            verdict=verdict,
            config=config,
        )
        if verdict is Verdict.PROPOSED:
            if gold.is_match:
                true_positives.add(gold.key)
            else:
                false_positives.add(gold.key)
        elif gold.is_match:
            false_negatives.add(gold.key)
    precision = _rate(len(true_positives), len(true_positives) + len(false_positives))
    recall = _rate(len(true_positives), matches)
    return GoldSlice(
        precision=precision,
        recall=recall,
        true_positives=frozenset(true_positives),
        false_positives=frozenset(false_positives),
        false_negatives=frozenset(false_negatives),
    )


def metrics_against_gold(result: MatchResult) -> GoldMetrics:
    """Precision and recall against the 60-pair gold set, plus the ablation."""
    index = {pair.key: pair for pair in result.pairs}
    hybrid = _slice_from(index, result.config, ALL_SIGNALS)
    ablation = Ablation(
        linguistic=_slice_from(index, result.config, LINGUISTIC),
        plus_structural=_slice_from(index, result.config, PLUS_STRUCTURAL),
        hybrid=hybrid,
    )
    return GoldMetrics(
        labelled=len(GOLD_SET),
        precision=hybrid.precision,
        recall=hybrid.recall,
        true_positives=hybrid.true_positives,
        false_positives=hybrid.false_positives,
        false_negatives=hybrid.false_negatives,
        ablation=ablation,
        weights=result.config,
    )


def _candidates_to_score(
    sources: Sequence[SourceDescriptor],
    target: SourceDescriptor,
) -> tuple[tuple[CandidatePair, ...], frozenset[PairKey]]:
    blocked = candidate_pairs(sources, target)
    blocked_keys = frozenset(
        (
            pair.source_id,
            pair.source_relation,
            pair.source_attribute,
            pair.global_relation,
            pair.global_attribute,
        )
        for pair in blocked.pairs
    )
    extra: list[CandidatePair] = []
    for gold in GOLD_SET:
        key = gold.key
        if key in blocked_keys:
            continue
        extra.append(
            CandidatePair(
                source_id=gold.source_id,
                source_relation=gold.source_relation,
                source_attribute=gold.source_attribute,
                global_relation=gold.global_relation,
                global_attribute=gold.global_attribute,
            )
        )
    return (*blocked.pairs, *extra), blocked_keys


def _instance_scores(
    pairs: Sequence[CandidatePair],
    blocked: frozenset[PairKey],
    profiles: Mapping[AttrKey, AttributeProfile] | None,
    normalize: Normalizer | None,
) -> dict[PairKey, float | None]:
    """`D-034`: Isim is best-peer among blocked candidates for the same global.

    The peer set is the candidate block, not the final group and not gold-only
    extras, so demoting one member cannot silently re-rank another (`§8.3`).
    """
    if profiles is None:
        return {_key_of(pair): None for pair in pairs}

    by_global: dict[tuple[str, str], list[AttrKey]] = defaultdict(list)
    seen: set[tuple[tuple[str, str], AttrKey]] = set()
    for pair in pairs:
        if _key_of(pair) not in blocked:
            continue
        attr = (pair.source_id, pair.source_relation, pair.source_attribute)
        global_key = (pair.global_relation, pair.global_attribute)
        marker = (global_key, attr)
        if marker in seen:
            continue
        seen.add(marker)
        by_global[global_key].append(attr)

    cache: dict[frozenset[AttrKey], float] = {}

    def pairwise(left: AttrKey, right: AttrKey) -> float:
        if left == right:
            return 1.0
        key = frozenset({left, right})
        cached = cache.get(key)
        if cached is not None:
            return cached
        score = isim(profiles[left], profiles[right], normalize=normalize).score
        cache[key] = score
        return score

    scores: dict[PairKey, float | None] = {}
    for pair in pairs:
        attr = (pair.source_id, pair.source_relation, pair.source_attribute)
        if attr not in profiles:
            scores[_key_of(pair)] = None
            continue
        peers = [
            other
            for other in by_global[(pair.global_relation, pair.global_attribute)]
            if other != attr and other in profiles
        ]
        if not peers:
            scores[_key_of(pair)] = None
            continue
        best = max(pairwise(attr, peer) for peer in peers)
        # Tie-break is irrelevant for the number; max is enough. Names only
        # matter when we *report* which peer won, which `best_peer` still does
        # for the review screen (`SETU-0025`).
        scores[_key_of(pair)] = best
    return scores


def _key_of(pair: CandidatePair) -> PairKey:
    return (
        pair.source_id,
        pair.source_relation,
        pair.source_attribute,
        pair.global_relation,
        pair.global_attribute,
    )


def run_matcher(
    sources: Sequence[SourceDescriptor],
    target: SourceDescriptor = MEDIATED_SCHEMA,
    *,
    profiles: Mapping[AttrKey, AttributeProfile] | None = None,
    config: MatcherConfig | None = None,
    normalize: Normalizer | None = None,
) -> MatchResult:
    """Score every blocked candidate (and every gold pair) and group by global."""
    weights = config if config is not None else default_config()
    by_id = {descriptor.source_id: descriptor for descriptor in sources}
    target_tree = tree_of(target)
    structural = {
        descriptor.source_id: ssim(tree_of(descriptor), target_tree)
        for descriptor in sources
    }
    pairs, blocked = _candidates_to_score(sources, target)
    instance = _instance_scores(pairs, blocked, profiles, normalize)

    scored: list[ScoredPair] = []
    seen: set[PairKey] = set()
    for pair in pairs:
        key = _key_of(pair)
        if key in seen:
            continue
        seen.add(key)
        source = by_id[pair.source_id]
        source_attr = _attribute(source, pair.source_relation, pair.source_attribute)
        global_attr = _attribute(target, pair.global_relation, pair.global_attribute)
        linguistic = lsim(pair.source_attribute, pair.global_attribute)
        structure = structural[pair.source_id].leaf(
            (pair.source_id, pair.source_relation, pair.source_attribute),
            (target.source_id, pair.global_relation, pair.global_attribute),
        )
        inst = instance[key]
        weighted = combine(linguistic, structure, inst, weights)
        verdict = classify(weighted, weights)
        verdict, demotions = apply_gate(
            source_id=pair.source_id,
            source_relation=pair.source_relation,
            source_attribute=pair.source_attribute,
            global_relation=pair.global_relation,
            global_attribute=pair.global_attribute,
            source_attr=source_attr,
            global_attr=global_attr,
            scored=weighted,
            verdict=verdict,
            config=weights,
        )
        scored.append(
            ScoredPair(
                source_id=pair.source_id,
                source_relation=pair.source_relation,
                source_attribute=pair.source_attribute,
                global_relation=pair.global_relation,
                global_attribute=pair.global_attribute,
                lsim=linguistic,
                ssim=structure,
                isim=inst,
                wsim=weighted,
                verdict=verdict,
                demotions=demotions,
                source_attr=source_attr,
                global_attr=global_attr,
            )
        )

    grouped: dict[tuple[str, str], list[ScoredPair]] = defaultdict(list)
    for scored_pair in scored:
        if scored_pair.key not in blocked:
            continue
        if scored_pair.verdict is Verdict.REJECTED:
            continue
        grouped[(scored_pair.global_relation, scored_pair.global_attribute)].append(
            scored_pair
        )

    groups: list[CorrespondenceGroup] = []
    for relation, attribute in GLOBAL_ATTRIBUTES:
        members = grouped.get((relation, attribute), [])
        if not members:
            continue
        members.sort(
            key=lambda item: (
                -item.wsim,
                item.source_id,
                item.source_relation,
                item.source_attribute,
            )
        )
        groups.append(
            CorrespondenceGroup(
                global_relation=relation,
                global_attribute=attribute,
                members=tuple(members),
            )
        )
    present = {(group.global_relation, group.global_attribute) for group in groups}
    unmapped = tuple(attr for attr in GLOBAL_ATTRIBUTES if attr not in present)
    return MatchResult(
        config=weights,
        pairs=tuple(scored),
        groups=tuple(groups),
        unmapped=unmapped,
        blocked=blocked,
    )

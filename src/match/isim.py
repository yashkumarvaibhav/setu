"""Instance similarity — `Isim` (`SETU-0023`, `§8.2`, `C§4.5`, `C§4.4`).

The evidence signal of the hybrid matcher. `Lsim` reads names, `Ssim` reads the tree,
and this reads what is actually *in* the columns — as summaries, never as rows (`§4.7`,
`common.profile`). It is the component that recognizes `ZZ 0A AA 0001` and `zz0aaa0001`
as the same *kind* of value, and the one that makes `morth.vehicle_id` reachable at all
after `D-027` took it out of `Lsim`'s reach.

**Source-to-source, and that is not a shortcut.** The mediated schema is a GAV view
(`§9.1`) — it is virtual and holds no rows, so there is no global-side profile to
compare against and `Isim(source, global)` is not a computable quantity. `§8.1` says
what to do instead: "Source-to-source similarity is still computed — it is what makes
the five-way group cohere." So this module scores two *source* attributes, and
`SETU-0024` turns a source attribute's agreement with its peers into the group's
number. `D-027` already frames the decisive case that way — `morth.vehicle_id`
"sharing a length histogram and alphabet with `insurance.vehicle_regn`".

**Four measures, and one of them is not the course's.** `C§4.5` names KL divergence as
the distribution measure. KL is **undefined here**: the shared key's length histograms
are single-valued at 13 (`anpr`, `rto`) and 10 (the other three), so their supports are
disjoint and `KL(p‖q)` is infinite on the federation's central correspondence. This uses
the earth-mover distance instead, which treats 10 and 13 as near and 10 and 40 as far
(`D-032`).

**What is reported but never scored.** Coverage — how much of each other's value space
two samples actually see — is a separate number, because a source holding twenty rows
must not be punished for it (`§8.2`'s "a small source cannot depress its own
similarity"). The raw, un-normalized overlap is kept beside the normalized one for the
same reason `§8.2` asks for both: the delta between them is the clearest evidence in the
project that `§11` and `§8` are different problems, and it belongs in the report and on
the `§19.4` screen rather than inside a score.

**The normalizer is injected.** `canon_vrn` is `§11.1`'s and `SETU-0031`'s (`D-005`),
and it is a phase later than this. `Isim` takes a normalizer as a parameter, which is
also the honest coupling: a matcher that owned the plate rules would be asserting the
very thing step 5 exists to demonstrate.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

from common.profile import AlphabetComposition, AttributeProfile, ProfileScalar

type Normalizer = Callable[[ProfileScalar], str]
"""Canonicalizes one profiled value for comparison (`§11.1`, `D-005`).

Injected rather than imported: `canon_vrn` belongs to `SETU-0031` in `P04`, and a
`P03` matcher reaching forward for it would either duplicate it — there are already
three partial copies in this tree — or invert the phase order.
"""

KEY_UNIQUENESS: Final[float] = 1.0
"""A column whose distinct count equals its non-null count is a candidate key.

`common.profile` says so, and it is why `Isim` needs no descriptor: a *declared* key
necessarily profiles this way, because `RelationDescriptor` already refuses a nullable
key. So the constraint evidence `C§4.4` asks for is available from instances alone.
"""


def _render(value: ProfileScalar) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


# ── character profile (§8.2: length histogram, alphabet composition, separators) ──


def _normalized(histogram: Mapping[int, int]) -> dict[int, float]:
    total = sum(histogram.values())
    return {length: count / total for length, count in histogram.items()} if total else {}


def mean_length(histogram: Mapping[int, int]) -> float:
    total = sum(histogram.values())
    if not total:
        return 0.0
    return sum(length * count for length, count in histogram.items()) / total


def length_similarity(left: Mapping[int, int], right: Mapping[int, int]) -> float:
    """Earth-mover distance over the length distribution, as a similarity.

    Not histogram intersection, and not KL. Both of those score the shared key's two
    format groups — everything is 13 characters or 10 — as *completely* different,
    intersection because their supports are disjoint and KL because it is infinite
    there. Earth-mover asks how far the mass has to move, so 13 against 10 is near and
    13 against 40 is far, which is the question `§8.2` is actually asking.

    Normalized by the larger mean length, so the answer is "how big a fraction of a
    value" rather than an absolute character count. Normalizing by the *observed*
    span instead makes any two single-valued histograms score 0 no matter how close
    they are, which was measured before this line was written (`D-032`).
    """
    left_share, right_share = _normalized(left), _normalized(right)
    if not left_share or not right_share:
        return 0.0
    lengths = sorted(set(left_share) | set(right_share))
    carried_left = carried_right = work = 0.0
    for lower, upper in itertools.pairwise(lengths):
        carried_left += left_share.get(lower, 0.0)
        carried_right += right_share.get(lower, 0.0)
        work += abs(carried_left - carried_right) * (upper - lower)
    scale = max(mean_length(left), mean_length(right))
    if scale == 0.0:
        return 1.0
    return max(0.0, 1.0 - work / scale)


def digit_share(alphabet: AlphabetComposition) -> float:
    """Digits as a fraction of alphanumeric characters — **case-folded**.

    `common.profile` promises this is the discriminating part: "a registration mark, a
    policy number and a chassis number are all short uppercase alphanumeric strings,
    and the mix of digits to letters separates them". It does — a plate is 0.50, a
    chassis number 0.42, a policy number 0.68.

    Case-folded because `§8.2`'s own worked example is `DL 8C AB 1234` against
    `dl8cab1234`, and the design says the character profile recognizes those as the
    same kind of value. Letting upper-versus-lower carry weight was measured first: it
    drops `theft`, the one lowercase source, out of the shared key's neighbourhood
    entirely and leaves it looking like a date column (`D-032`). Case difference is
    real evidence — it is *why* `§11` exists — so it is reported by
    :func:`case_agreement` rather than deleted.
    """
    alphanumeric = alphabet.digits + alphabet.letters_upper + alphabet.letters_lower
    return alphabet.digits / alphanumeric if alphanumeric else 0.0


def separator_rate(alphabet: AlphabetComposition) -> float:
    """Whitespace and punctuation as a fraction of all characters (`§8.2`)."""
    return alphabet.whitespace + alphabet.other


def case_agreement(left: AlphabetComposition, right: AlphabetComposition) -> float:
    """How far the two columns agree on letter case. **Reported, not scored.**

    `theft` renders lowercase and the other four uppercase (`H2`), so this is near
    zero across most of the shared key. That is not a reason to think the columns
    differ; it is the reason `§11` normalization is a separate step.
    """
    letters_left = left.letters_upper + left.letters_lower
    letters_right = right.letters_upper + right.letters_lower
    if letters_left == 0.0 or letters_right == 0.0:
        return 1.0
    upper_left = left.letters_upper / letters_left
    upper_right = right.letters_upper / letters_right
    return 1.0 - abs(upper_left - upper_right)


def character_profile(left: AttributeProfile, right: AttributeProfile) -> float:
    """`§8.2`'s three named parts, averaged: length, composition, separator pattern."""
    return (
        length_similarity(left.length_histogram, right.length_histogram)
        + (1.0 - abs(digit_share(left.alphabet) - digit_share(right.alphabet)))
        + (1.0 - abs(separator_rate(left.alphabet) - separator_rate(right.alphabet)))
    ) / 3


# ── value-set overlap on an aligned probe set (§8.2) ─────────────────────────────


@dataclass(frozen=True)
class Overlap:
    """Value-set agreement, and how much of each other the two samples could see."""

    score: float
    """Containment of the smaller sample in the larger, over the aligned horizon."""

    coverage: float
    """The smaller sample's size as a fraction of the larger, over that horizon.

    Reported beside the score and **never inside it**. `§8.2` asks that a small source
    not depress its own similarity, and `theft` holds twenty registrations against
    `rto`'s five hundred by design (`§6.2`) — scoring that as disagreement would
    punish a source for the cohort it models.
    """

    probed: int
    """How many values the comparison was actually able to use."""


def aligned_overlap(
    left: AttributeProfile,
    right: AttributeProfile,
    normalize: Normalizer | None = None,
) -> Overlap:
    """Value-set agreement on the probe set both samples actually cover.

    Three things have to be right here, and getting any of them wrong produces a
    number that looks like a normalization failure and is not.

    *The samples are truncated prefixes, not random draws.* `wrappers.profiling` takes
    the first `MAX_SAMPLE_VALUES` distinct values in sorted order. So a 500-row column
    and a 20-row column hand over the 50 smallest and all 20 — mostly different
    entities. Comparing those directly measures the truncation, not the columns. The
    comparison is therefore restricted to the **horizon** both prefixes reach: the
    smaller of the two maxima.

    *Containment, not Jaccard.* Even inside the horizon the two sides hold different
    numbers of values, and Jaccard charges that difference to similarity. Asking
    instead what fraction of the *smaller* side appears in the larger is the question
    "do these columns hold the same kind of entity", which is what `§8.2` wants, and it
    is what keeps coverage out of the score.

    *Formatting is order-preserving, which is what makes the horizon meaningful.* Each
    source spells one plate differently but the spellings sort in the same order as the
    canonical form, so the prefixes of two sources' samples describe overlapping
    regions of one value space rather than arbitrary subsets.
    """
    key: Normalizer = normalize if normalize is not None else _render
    left_values = sorted({key(value) for value in left.sample_values})
    right_values = sorted({key(value) for value in right.sample_values})
    if not left_values or not right_values:
        return Overlap(score=0.0, coverage=0.0, probed=0)
    horizon = min(left_values[-1], right_values[-1])
    inside_left = {value for value in left_values if value <= horizon}
    inside_right = {value for value in right_values if value <= horizon}
    smaller, larger = (
        (inside_left, inside_right)
        if len(inside_left) <= len(inside_right)
        else (inside_right, inside_left)
    )
    if not smaller:
        return Overlap(score=0.0, coverage=0.0, probed=0)
    return Overlap(
        score=len(smaller & larger) / len(smaller),
        coverage=len(smaller) / len(larger),
        probed=len(smaller),
    )


# ── cardinality, null rate and the range check (C§4.4, C§4.5) ────────────────────


def uniqueness(profile: AttributeProfile) -> float:
    """Distinct values as a fraction of non-null ones. 1.0 is a candidate key."""
    if profile.non_null_count == 0:
        return 0.0
    return profile.distinct_count / profile.non_null_count


def looks_like_a_key(profile: AttributeProfile) -> bool:
    return profile.non_null_count > 0 and uniqueness(profile) == KEY_UNIQUENESS


def key_versus_nullable(left: AttributeProfile, right: AttributeProfile) -> bool:
    """One side is a candidate key and the other admits nulls (`C§4.4`).

    A demotion reason for the constraint gate, reported rather than applied: `§8.2`
    says the gate runs after scoring and may only demote, never promote, and that it
    records why.
    """
    return (looks_like_a_key(left) and right.null_rate > 0.0) or (
        looks_like_a_key(right) and left.null_rate > 0.0
    )


def cardinality_similarity(left: AttributeProfile, right: AttributeProfile) -> float:
    """Agreement on uniqueness and on null rate (`C§4.4`).

    Two columns that hold the same thing tend to agree on both: a shared key is unique
    and never null in every source that carries it. A key against a nullable free-text
    column disagrees on both at once, which is what keeps such a pair below `§8.3`'s
    reject line without a gate having to fire.
    """
    unique = 1.0 - abs(uniqueness(left) - uniqueness(right))
    nulls = 1.0 - abs(left.null_rate - right.null_rate)
    return (unique + nulls) / 2


def range_similarity(left: AttributeProfile, right: AttributeProfile) -> float | None:
    """Interval overlap for numeric columns. `None` when either side is not numeric.

    `None` is *no evidence*, and the caller drops it from the mean rather than scoring
    it zero — the same rule `D-030` set for `Ssim`'s absent data-type term, and the
    same `§14.2` discipline. `C§4.5` asks for a distribution distance; a profile
    carries bounds rather than a value histogram for numerics (`common.profile`), so
    the interval is the distribution evidence that exists.
    """
    bounds = (left.min_value, left.max_value, right.min_value, right.max_value)
    if any(bound is None for bound in bounds):
        return None
    values = [bound for bound in bounds if isinstance(bound, int | float)]
    if len(values) != 4 or any(isinstance(bound, bool) for bound in bounds):
        return None
    low_left, high_left, low_right, high_right = values
    union = max(high_left, high_right) - min(low_left, low_right)
    if union == 0:
        return 1.0
    intersection = min(high_left, high_right) - max(low_left, low_right)
    return max(0.0, intersection / union)


# ── the score ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class InstanceMatch:
    """`Isim` with its evidence — `§13.3` and `§15` apply inside the matcher too."""

    character_profile: float
    value_overlap: float
    cardinality: float
    distribution: float | None
    raw_overlap: float
    """The same overlap computed **without** the normalizer. Reported, never scored."""

    coverage: float
    case_agreement: float
    probed: int
    key_versus_nullable: bool

    @property
    def score(self) -> float:
        """`Isim`, in `[0, 1]`: the mean of the measures that carry evidence.

        Coverage, the raw overlap and the case agreement are deliberately absent —
        each is evidence *about* the comparison rather than part of it.
        """
        terms = [self.character_profile, self.value_overlap, self.cardinality]
        if self.distribution is not None:
            terms.append(self.distribution)
        return sum(terms) / len(terms)

    @property
    def normalization_gain(self) -> float:
        """`value_overlap - raw_overlap` — `SETU-0023` step 5's number.

        Near zero for two sources that already share a format, and near one across
        `§4.6`'s spellings. That single figure is the project's clearest evidence that
        normalization and matching are separate problems, which is why it is a property
        of the result rather than something a report recomputes.
        """
        return self.value_overlap - self.raw_overlap


def isim(
    left: AttributeProfile,
    right: AttributeProfile,
    *,
    normalize: Normalizer | None = None,
) -> InstanceMatch:
    """Instance similarity of two **source** attributes, from profiles alone.

    Nothing here reads a row, a database or a descriptor. `§4.7` says the matcher never
    pulls bulk data; `MAX_SAMPLE_VALUES` makes that a fact rather than an intention,
    and a test asserts the import graph.
    """
    overlap = aligned_overlap(left, right, normalize)
    raw = aligned_overlap(left, right, None) if normalize is not None else overlap
    return InstanceMatch(
        character_profile=character_profile(left, right),
        value_overlap=overlap.score,
        cardinality=cardinality_similarity(left, right),
        distribution=range_similarity(left, right),
        raw_overlap=raw.score,
        coverage=overlap.coverage,
        case_agreement=case_agreement(left.alphabet, right.alphabet),
        probed=overlap.probed,
        key_versus_nullable=key_versus_nullable(left, right),
    )


def best_peer(
    profile: AttributeProfile,
    peers: Mapping[str, AttributeProfile],
    *,
    normalize: Normalizer | None = None,
) -> tuple[str, InstanceMatch]:
    """The peer this attribute agrees with most, and the evidence.

    What `SETU-0024` needs to turn source-to-source agreement into a group's number:
    the mediated schema holds no rows (`§9.1`), so a source attribute's instance
    evidence for a global attribute is its agreement with the *other sources* feeding
    it (`§8.1`). `D-027` states the decisive case in exactly this shape —
    `morth.vehicle_id` is identified by its profile matching `insurance.vehicle_regn`.

    Ties break on the peer's name, so a group's evidence does not depend on mapping
    order.
    """
    if not peers:
        raise ValueError("no peers to compare against")
    scored = [(name, isim(profile, peer, normalize=normalize)) for name, peer in peers.items()]
    return min(scored, key=lambda pair: (-pair[1].score, pair[0]))

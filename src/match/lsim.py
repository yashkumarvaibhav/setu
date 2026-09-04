"""Linguistic similarity — `Lsim` (`SETU-0021`, `§8.2`, `C§4.5`, `C§4.6`).

The name signal of the hybrid matcher. Three lexical measures from `C§4.5`
(normalized edit distance, Jaccard over token sets, cosine over token-frequency
vectors) and the `C§4.6` combination that turns them into a single coefficient:

    token similarity     = max(normalized edit distance, synonym hit)
    token-set similarity = mean of best matches in *each* direction

Both directions are the point. A one-directional mean scores `name` against
`owner_full_name` as 1.0 one way and ~0.3 the other; averaging them is what
makes a short name that happens to be contained in a longer one a *partial*
match rather than a perfect one.

This module scores **attribute names**. It does not look at types, instance
profiles, or the relation tree — those are `Ssim` and `Isim`. Mixing them in
here would make the ablation in `SETU-0024` meaningless: you could no longer
say which signal carried a correspondence.

Two refusals, both tested:

* `Address ↔ Location` is not a thesaurus entry. `§8.3` keeps that miss visible.
* `vehicle_id` is not forced above 0.75 against the other shared-key names.
  `D-027` already measured what that forcing costs, and it is `Isim`'s job.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Set
from typing import Final

from .tokens import expand, token_set

SHARED_KEY_NAMES: Final[tuple[str, ...]] = (
    "plate_text",
    "vehicle_regn",
    "registration_mark",
    "veh_reg_num",
    "vehicle_id",
)
"""The five source spellings of the shared key (`H1`, `§4.6`)."""

LSIM_REACHABLE_KEYS: Final[tuple[str, ...]] = (
    "plate_text",
    "vehicle_regn",
    "registration_mark",
    "veh_reg_num",
)
"""The four names tokenization plus the thesaurus make comparable (`D-027`)."""


def levenshtein(left: str, right: str) -> int:
    """Plain edit distance. No transposition, no affine gap — the course's measure."""
    if left == right:
        return 0
    if not left:
        return len(right)
    if not right:
        return len(left)
    previous = list(range(len(right) + 1))
    for i, left_ch in enumerate(left, start=1):
        current = [i]
        for j, right_ch in enumerate(right, start=1):
            insertion = current[j - 1] + 1
            deletion = previous[j] + 1
            substitution = previous[j - 1] + (left_ch != right_ch)
            current.append(min(insertion, deletion, substitution))
        previous = current
    return previous[-1]


def normalized_edit_distance(left: str, right: str) -> float:
    """`1 - lev / max(len)`. Empty against empty is identity, not undefined."""
    longest = max(len(left), len(right))
    if longest == 0:
        return 1.0
    return 1.0 - levenshtein(left, right) / longest


def jaccard(left: Set[str], right: Set[str]) -> float:
    """Set overlap. Empty against empty is 0 — no evidence, not vacuously equal.

    An empty token set matching everything equally well is the failure
    `drop_stops` exists to prevent; returning 1.0 here would reintroduce it
    for any caller that compared two empty sets by accident.
    """
    if not left or not right:
        return 0.0
    union = left | right
    return len(left & right) / len(union)


def cosine(left: Mapping[str, float | int], right: Mapping[str, float | int]) -> float:
    """Token-level cosine over frequency vectors (`C§4.5`).

    Character n-grams are a different measure and are not this function.
    Disjoint supports are orthogonal (0.0). Two empty vectors have no
    direction, so they are 0.0 rather than 1.0.
    """
    if not left or not right:
        return 0.0
    keys = set(left) | set(right)
    dot = sum(left.get(key, 0.0) * right.get(key, 0.0) for key in keys)
    left_norm = math.sqrt(sum(value * value for value in left.values()))
    right_norm = math.sqrt(sum(value * value for value in right.values()))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return dot / (left_norm * right_norm)


def synonym_hit(left: str, right: str) -> float:
    """1.0 when the thesaurus relates the two tokens, otherwise 0.0.

    A hit is a shared token after bounded expansion — `plate` and
    `registration` share `registration`, `mark` and `number` share `number`.
    Binary on purpose: a graded synonym table would be a second set of matcher
    weights, and `D-006` already published the three we are allowed.
    """
    if left == right:
        return 1.0
    if expand((left,)) & expand((right,)):
        return 1.0
    return 0.0


def token_similarity(left: str, right: str) -> float:
    """`max(normalized edit distance, synonym hit)` (`C§4.6` step 4, `§8.2`)."""
    return max(normalized_edit_distance(left, right), synonym_hit(left, right))


def directed_token_set_similarity(left: Set[str], right: Set[str]) -> float:
    """Mean, over tokens of `left`, of the best similarity into `right`.

    Not symmetric, and that is why `token_set_similarity` averages both
    directions. Exported so the asymmetry is a test, not a comment.
    """
    if not left or not right:
        return 0.0
    return sum(max(token_similarity(token, other) for other in right) for token in left) / len(
        left
    )


def token_set_similarity(left: Set[str], right: Set[str]) -> float:
    """Mean of best matches in each direction (`C§4.6` step 4). Symmetric."""
    if not left or not right:
        return 0.0
    return (
        directed_token_set_similarity(left, right) + directed_token_set_similarity(right, left)
    ) / 2


def lsim(left: str, right: str) -> float:
    """Linguistic similarity of two attribute names, in `[0, 1]`.

    Tokenize, expand, drop stops (`SETU-0020`), then token-set similarity.
    Names, not qualified paths: relation context is `C§4.4` evidence for
    blocking and for `Ssim`, not a third copy of the name signal.
    """
    return token_set_similarity(token_set(left), token_set(right))


def shared_key_matrix() -> dict[str, dict[str, float]]:
    """`Lsim` of every shared-key name against every other (`§8.2` step 4)."""
    return {
        left: {right: lsim(left, right) for right in SHARED_KEY_NAMES}
        for left in SHARED_KEY_NAMES
    }


def format_shared_key_matrix() -> str:
    """The matrix as a readable table, for the report and for `python -m match.lsim`."""
    names = SHARED_KEY_NAMES
    matrix = shared_key_matrix()
    header = f"{'':22}" + "".join(f"{name:>20}" for name in names)
    lines = [header]
    for left in names:
        cells = "".join(f"{matrix[left][right]:20.3f}" for right in names)
        lines.append(f"{left:22}{cells}")
    return "\n".join(lines)


if __name__ == "__main__":
    print(format_shared_key_matrix())

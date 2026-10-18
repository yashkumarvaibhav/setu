"""C§14.1-2: unit/weighted edits and deterministic one-to-one Jaro matching."""

from fractions import Fraction

from .config import DEFAULT_CONFIG, MeasureConfig
from .results import EditResult, JaroResult, WinklerResult, missing_sides


def _edit(
    left: str | None, right: str | None, config: MeasureConfig, *, weighted: bool
) -> EditResult:
    missing = missing_sides(left, right)
    distance: float | None = None
    normalizer: int | None = None
    value: float | None = None
    if left is not None and right is not None:
        # Symmetric costs permit a shorter rolling row: O(min(m,n)) auxiliary memory.
        a, b = sorted((left, right), key=len)
        previous = [float(i) for i in range(len(a) + 1)]
        pairs = {frozenset(pair) for pair in config.ocr_pairs} if weighted else set()
        for j, char_b in enumerate(b, 1):
            current = [float(j)]
            for i, char_a in enumerate(a, 1):
                cost = (
                    0.0
                    if char_a == char_b
                    else config.ocr_substitution_cost
                    if frozenset((char_a, char_b)) in pairs
                    else 1.0
                )
                current.append(min(current[-1] + 1, previous[i] + 1, previous[i - 1] + cost))
            previous = current
        distance = previous[-1]
        normalizer = max(len(left), len(right))
        value = 1 - distance / normalizer if normalizer else 1.0
    return EditResult(
        measure="weighted_levenshtein" if weighted else "levenshtein",
        value=value,
        missing=missing,
        config_version=config.version,
        config_digest=config.digest,
        distance=distance,
        normalizer=normalizer,
        ocr_substitution_cost=config.ocr_substitution_cost if weighted else None,
        explanation=(
            "Missing input: no comparison."
            if missing
            else f"Minimum insert/delete/substitute cost={distance}; unit insert/delete; "
            f"{'configured OCR costs, other substitution=1' if weighted else 'substitution=1'}; "
            f"similarity=1-distance/max_length ({normalizer}), both empty=1."
        ),
    )


def levenshtein(
    left: str | None, right: str | None, *, config: MeasureConfig = DEFAULT_CONFIG
) -> EditResult:
    return _edit(left, right, config, weighted=False)


def weighted_levenshtein(
    left: str | None, right: str | None, *, config: MeasureConfig = DEFAULT_CONFIG
) -> EditResult:
    return _edit(left, right, config, weighted=True)


def jaro(
    left: str | None, right: str | None, *, config: MeasureConfig = DEFAULT_CONFIG
) -> JaroResult:
    missing = missing_sides(left, right)
    if left is None or right is None:
        return JaroResult(
            measure="jaro",
            value=None,
            missing=missing,
            config_version=config.version,
            config_digest=config.digest,
            explanation="Missing input: no comparison.",
            window=None,
            matches=None,
            mismatches=None,
            transpositions=None,
            matched_left=None,
            matched_right=None,
        )
    window = max(0, max(len(left), len(right)) // 2 - 1)
    # Canonical scan orientation avoids an argument-order effect in repeated-character ties.
    # Shorter first, then lexicographic on equal lengths; earliest free match in the window.
    a, b = sorted((left, right), key=lambda s: (len(s), s))
    paired_a, paired_b = [False] * len(a), [False] * len(b)
    for i, char in enumerate(a):
        for j in range(max(0, i - window), min(len(b), i + window + 1)):
            if not paired_b[j] and char == b[j]:
                paired_a[i] = paired_b[j] = True
                break
    matched_a = "".join(c for c, matched in zip(a, paired_a, strict=True) if matched)
    matched_b = "".join(c for c, matched in zip(b, paired_b, strict=True) if matched)
    count = len(matched_a)
    h = sum(x != y for x, y in zip(matched_a, matched_b, strict=True))
    # Exact rational arithmetic until the final division also keeps J=0.7 at the strict gate.
    value = (
        float(
            (Fraction(count, len(a)) + Fraction(count, len(b)) + Fraction(2 * count - h, 2 * count))
            / 3
        )
        if count
        else float(left == right)
    )
    ml, mr = (matched_a, matched_b) if a == left else (matched_b, matched_a)
    return JaroResult(
        measure="jaro",
        value=value,
        missing=(),
        config_version=config.version,
        config_digest=config.digest,
        window=window,
        matches=count,
        mismatches=h,
        transpositions=h / 2,
        matched_left=ml,
        matched_right=mr,
        explanation=(
            f"radius={window}; one-to-one matches={count}, ordered mismatches={h}, "
            f"transpositions=h/2={h / 2}; J=(c/m+c/n+(c-h/2)/c)/3; "
            "scan shorter then lexicographic, earliest available position; both empty=1."
        ),
    )


def jaro_winkler(
    left: str | None, right: str | None, *, config: MeasureConfig = DEFAULT_CONFIG
) -> WinklerResult:
    base = jaro(left, right, config=config)
    prefix: int | None = None
    boosted = False
    value = base.value
    if left is not None and right is not None and value is not None:
        prefix = 0
        for a, b in zip(
            left[: config.winkler_prefix_cap], right[: config.winkler_prefix_cap], strict=False
        ):
            if a != b:
                break
            prefix += 1
        boosted = prefix > 0 and value > config.winkler_gate
        if boosted:
            value += prefix * config.winkler_prefix_weight * (1 - value)
    return WinklerResult(
        measure="jaro_winkler",
        value=value,
        missing=base.missing,
        config_version=config.version,
        config_digest=config.digest,
        jaro=base,
        prefix_length=prefix,
        prefix_weight=config.winkler_prefix_weight,
        boosted=boosted,
        explanation=(
            "Missing input: no comparison."
            if base.missing
            else f"JW=J+l*p*(1-J); l={prefix} capped at {config.winkler_prefix_cap}, "
            f"p={config.winkler_prefix_weight}, strict J>{config.winkler_gate}; "
            f"boost applied={boosted}."
        ),
    )

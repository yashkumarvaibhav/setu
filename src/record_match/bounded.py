"""Thresholded integer edit DP: identical eligible distances, less verification work."""

from collections.abc import Mapping


def bounded_edit_tenths(
    left: str,
    right: str,
    budget: int,
    pairs: Mapping[str, str],
    *,
    cheap: int = 3,
) -> int | None:
    """Unit insert/delete/other-sub=10, listed OCR-sub=cheap; None means >budget.

    Any path costing at most budget stays in |i-j| <= floor(budget/10), since
    leaving that band needs too many insertions/deletions. Nonnegative costs mean
    a row whose minimum exceeds budget can never return below it. Rolling rows
    and a sentinel retain exact integer distances for every threshold match.
    Inputs are already comparison strings; this function performs no normalization.
    """
    if budget < 0 or not 0 <= cheap <= 10:
        raise ValueError("nonnegative budget and substitution cost in [0,10] required")
    if left == right:
        return 0
    if abs(len(left) - len(right)) * 10 > budget:
        return None
    if not left or not right:
        score = max(len(left), len(right)) * 10
        return score if score <= budget else None
    # Keep columns short. Costs/pairs used by the caller are symmetric.
    a, b = sorted((left, right), key=len)
    band, outside = budget // 10, budget + 11
    previous = [i * 10 if i <= band else outside for i in range(len(a) + 1)]
    for j, char_b in enumerate(b, 1):
        current = [outside] * (len(a) + 1)
        if j <= band:
            current[0] = j * 10
        lo, hi = max(1, j - band), min(len(a), j + band)
        for i in range(lo, hi + 1):
            char_a = a[i - 1]
            cost = 0 if char_a == char_b else cheap if pairs.get(char_a) == char_b else 10
            current[i] = min(current[i - 1] + 10, previous[i] + 10, previous[i - 1] + cost)
        if min(current) > budget:
            return None
        previous = current
    return previous[-1] if previous[-1] <= budget else None

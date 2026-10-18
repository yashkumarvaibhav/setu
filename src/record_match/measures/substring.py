"""C§14.3: recursive longest common contiguous blocks, no difflib/autojunk."""

from .config import DEFAULT_CONFIG, MeasureConfig
from .results import RatcliffResult, SubstringBlock, missing_sides


def _longest(
    left: str,
    right: str,
    lo_a: int,
    hi_a: int,
    lo_b: int,
    hi_b: int,
) -> SubstringBlock:
    best = SubstringBlock(lo_a, lo_b, 0)
    previous = [0] * (hi_b - lo_b + 1)
    for i in range(lo_a, hi_a):
        current = [0] * (hi_b - lo_b + 1)
        for j in range(lo_b, hi_b):
            if left[i] != right[j]:
                continue
            size = current[j - lo_b + 1] = previous[j - lo_b] + 1
            start_a, start_b = i - size + 1, j - size + 1
            if size > best.length or (
                size == best.length and (start_a, start_b) < (best.left_start, best.right_start)
            ):
                best = SubstringBlock(start_a, start_b, size)
        previous = current
    return best


def ratcliff_obershelp(
    left: str | None,
    right: str | None,
    *,
    config: MeasureConfig = DEFAULT_CONFIG,
) -> RatcliffResult:
    missing = missing_sides(left, right)
    blocks: list[SubstringBlock] = []
    matched: int | None = None
    value: float | None = None
    if left is not None and right is not None:
        # Explicit stack implements the recursive left/right partition without a recursion limit.
        pending = [(0, len(left), 0, len(right))]
        while pending:
            a0, a1, b0, b1 = pending.pop()
            if a0 == a1 or b0 == b1:
                continue
            block = _longest(left, right, a0, a1, b0, b1)
            if not block.length:
                continue
            blocks.append(block)
            i, j, size = block.left_start, block.right_start, block.length
            pending.extend(((i + size, a1, j + size, b1), (a0, i, b0, j)))
        matched = sum(b.length for b in blocks)
        total = len(left) + len(right)
        value = 2 * matched / total if total else 1.0
    return RatcliffResult(
        measure="ratcliff_obershelp",
        value=value,
        missing=missing,
        config_version=config.version,
        config_digest=config.digest,
        matched_characters=matched,
        blocks=tuple(sorted(blocks, key=lambda b: b.left_start)) if not missing else None,
        explanation=(
            "Missing input: no comparison."
            if missing
            else f"2*M/(m+n), M={matched}; longest contiguous blocks, recursively left/right; "
            "ties earliest left then right index, no nonempty-block cutoff; "
            "directional under ties; both empty=1."
        ),
    )

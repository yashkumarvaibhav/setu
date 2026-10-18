"""Named lecture fixtures and independent exhaustive oracles; never runtime truth."""

from itertools import product

W8_X = (
    frozenset(["Block", "Jeevan", "Cinema", "Old", "Agra"]),
    frozenset(["House", "Jeevan", "Vihar", "Delhi"]),
)
W8_Y = tuple(
    frozenset(s.split())
    for s in (
        "Block Jeevan Cinema Agra",
        "Building Ravi Vihar New Delhi",
        "Block Jeevan Vihar New Delhi",
        "Mandir Ravi Vihar Delhi",
    )
)
LAKE_X = tuple(
    frozenset(s.split())
    for s in (
        "Lake Mendota",
        "Lake Monona Area",
        "Lake Mendota Monona Dane",
    )
)
LAKE_Y = tuple(
    frozenset(s.split())
    for s in (
        "Lake Monona University",
        "Monona Research Area",
        "Lake Mendota Monona Area",
    )
)
LAKE_ORDER = ["Dane", "Research", "University", "Area", "Mendota", "Lake", "Monona"]


def small_strings(alphabet: str = "A0O", length: int = 3) -> tuple[str, ...]:
    return tuple("".join(p) for size in range(length + 1) for p in product(alphabet, repeat=size))


def independent_edit(left: str, right: str, cost: float = 1.0) -> float:
    """Full integer-grid oracle (production uses rolling rows). Cost in tenths."""
    grid = [[0] * (len(right) + 1) for _ in range(len(left) + 1)]
    for i in range(len(left) + 1):
        grid[i][0] = 10 * i
    for j in range(len(right) + 1):
        grid[0][j] = 10 * j
    pairs = {frozenset(p) for p in ("O0", "I1", "S5", "B8", "Z2")}
    for i, a in enumerate(left, 1):
        for j, b in enumerate(right, 1):
            substitution = 0 if a == b else round(10 * cost) if frozenset((a, b)) in pairs else 10
            grid[i][j] = min(
                grid[i - 1][j] + 10, grid[i][j - 1] + 10, grid[i - 1][j - 1] + substitution
            )
    return grid[-1][-1] / 10


def set_score(a: frozenset[str], b: frozenset[str], measure: str) -> float:
    common = len(a & b)
    if measure == "overlap":
        return float(common)
    if measure == "jaccard":
        return common / len(a | b) if a or b else 1.0
    if measure == "dice":
        return 2 * common / (len(a) + len(b)) if a or b else 1.0
    raise ValueError(measure)

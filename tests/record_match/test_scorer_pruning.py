"""SETU-0068: exact speedups for similarity-mode combinations must not change any result.

The live search verifies every pair for a combination (no proved index). Two exact
shortcuts: a symmetric cache when every component is symmetric, and rejecting a pair
whose best possible score (unscored components at their upper bound) cannot reach
the threshold. Both are checked against the plain full score on adversarial pairs.
"""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from record_match.rank import load_config
from record_match.scoring import Scorer

ROOT = Path(__file__).resolve().parents[2]
CHOSEN = {
    "plate_measures": "weighted_levenshtein,jaro_winkler,dice",
    "plate_weights": "0.4,0.3,0.3",
    "eligibility": "similarity",
}


def _pairs(seed: int = 68, n: int = 1500) -> list[tuple[str, str]]:
    rng = random.Random(seed)
    alphabet = "ZZ0OAB8S5I1Q"
    base = ["ZZ0AAA0001", "ZZ0ABA0060", "ZZ3SJI4546", "XZ3HWQS0622", "2Z7TGA9172", ""]
    pairs = []
    for _ in range(n):
        a = (
            rng.choice(base)
            if rng.random() < 0.3
            else "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 12)))
        )
        b = list(a)
        for _ in range(rng.randint(0, 4)):
            op = rng.random()
            i = rng.randint(0, len(b))
            if op < 0.4 and b:
                b[min(i, len(b) - 1)] = rng.choice(alphabet)
            elif op < 0.7:
                b.insert(i, rng.choice(alphabet))
            elif b:
                del b[min(i, len(b) - 1)]
        pairs.append((a, "".join(b)))
    return pairs


@pytest.mark.parametrize("threshold", [0.5, 0.75, 0.8, 0.85, 0.95])
@pytest.mark.parametrize(
    "measures,weights",
    [
        ("weighted_levenshtein,jaro_winkler,dice", "0.4,0.3,0.3"),
        ("weighted_levenshtein,jaccard", "0.5,0.5"),
        ("weighted_levenshtein,ratcliff_obershelp", "0.5,0.5"),
        ("levenshtein,jaro", "0.5,0.5"),
    ],
)
def test_pruned_eligibility_equals_full_scoring(threshold, measures, weights) -> None:
    cfg = load_config(ROOT) | {
        "plate_measures": measures,
        "plate_weights": weights,
        "eligibility": "similarity",
        "min_similarity": threshold,
    }
    plates = tuple(p for pair in _pairs() for p in pair)
    fast = Scorer(cfg, plates, ())
    for a, b in _pairs():
        full = Scorer(cfg, plates, ()).score(a, b)
        expected = full if full.similarity >= threshold else None
        for left, right in ((a, b), (b, a)):
            got = fast.eligible(left, right)
            if left == b and right == a and "ratcliff_obershelp" in measures:
                reference = Scorer(cfg, plates, ()).score(left, right)
                expected_here = reference if reference.similarity >= threshold else None
            else:
                expected_here = expected
            assert got == expected_here, (left, right)


def test_shortcut_skips_work_for_far_pairs_and_reports_it() -> None:
    cfg = load_config(ROOT) | CHOSEN | {"min_similarity": 0.8}
    scorer = Scorer(cfg, ("ZZ0AAA0001", "QQ9XYZ7777"), ())
    assert scorer.eligible("ZZ0AAA0001", "QQ9XYZ7777") is None
    assert scorer.pruned == 1
    near = scorer.eligible("ZZ0AAA0001", "ZZ0AAA0011")
    assert near is not None and set(near.components) == {
        "weighted_levenshtein",
        "jaro_winkler",
        "dice",
    }
    # Symmetric components: the reverse pair is a cache hit, not a second computation.
    before = len(scorer.cache)
    assert scorer.eligible("ZZ0AAA0011", "ZZ0AAA0001") == near
    assert len(scorer.cache) == before


def test_directional_ratcliff_is_never_symmetrised() -> None:
    cfg = load_config(ROOT) | {
        "plate_measures": "ratcliff_obershelp",
        "plate_weights": "1",
        "eligibility": "similarity",
        "min_similarity": 0.0,
    }
    scorer = Scorer(cfg, ("tide", "diet"), ())
    left = scorer.eligible("tide", "diet")
    right = scorer.eligible("diet", "tide")
    assert left is not None and right is not None and left.similarity != right.similarity

"""Pin exhaustive outcomes before introducing retrieval pruning (SETU-0066 step 1)."""

import pytest
from blocking_cases import (
    LAKE_X,
    LAKE_Y,
    W8_X,
    W8_Y,
    independent_edit,
    set_score,
    small_strings,
)

from mediator.resolve import confusion_distance


def test_independent_grid_agrees_with_published_weighted_scorer() -> None:
    for a in small_strings():
        for b in small_strings():
            assert independent_edit(a, b, 0.3) == confusion_distance(a, b)


def test_w8_full_overlap_sets_are_distinct_from_candidates() -> None:
    assert {i + 3 for i, y in enumerate(W8_Y) if set_score(W8_X[0], y, "overlap") >= 3} == {3}
    assert {i + 3 for i, y in enumerate(W8_Y) if set_score(W8_X[0], y, "jaccard") >= 0.9} == set()
    assert set_score(W8_X[0], W8_Y[0], "overlap") == 4


@pytest.mark.parametrize("query,expected", [(0, set()), (1, {6}), (2, {6})])
def test_lake_strict_overlap_exhaustive(query: int, expected: set[int]) -> None:
    assert {i + 4 for i, y in enumerate(LAKE_Y) if len(LAKE_X[query] & y) > 2} == expected


def test_w6_page56_prefix_answer_omits_monona_posting() -> None:
    subset = frozenset(("Lake", "Monona"))
    assert {i + 4 for i, y in enumerate(LAKE_Y) if subset & y} == {4, 5, 6}


def test_w6_page65_strict_position_example_has_four_common_tokens() -> None:
    a = frozenset(["Dane", "Research", "Area", "Mendota", "Lake"])
    b = frozenset(["Research", "Area", "Mendota", "Lake", "Monona"])
    assert len(a & b) == 4
    assert not len(a & b) > 4
    assert len(a & b) >= 4

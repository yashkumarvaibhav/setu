"""Lossless filter/verify tests written before the blocking implementation."""

from itertools import combinations
from math import nextafter

import pytest
from blocking_cases import (
    LAKE_ORDER,
    LAKE_X,
    LAKE_Y,
    W8_X,
    W8_Y,
    independent_edit,
    set_score,
    small_strings,
)

from record_match.blocking import EditIndex, SetRule, TokenIndex, position_possible
from record_match.measures import q_grams


def named(ids: frozenset[int], offset: int) -> set[int]:
    return {i + offset for i in ids}


def test_w8_recap_named_candidates() -> None:
    index = TokenIndex(W8_Y, order_documents=(*W8_X, *W8_Y))
    assert named(index.inverted(W8_X[0]), 3) == {3, 5}
    assert named(index.size_candidates(W8_X[0], 0.9), 3) == {4, 5}
    assert named(index.inverted({"Block", "Jeevan", "Cinema"}), 3) == {3, 5}
    assert named(index.prefix_candidates(W8_X[0], 3, indexed=True), 3) == {3}
    assert index.order == (
        "Building",
        "House",
        "Mandir",
        "Old",
        "Agra",
        "Cinema",
        "New",
        "Ravi",
        "Block",
        "Delhi",
        "Jeevan",
        "Vihar",
    )
    # Position bound is strict. The inclusive variant must preserve x3.
    a = ("Old", "Agra", "Cinema", "Block", "Jeevan")
    b = ("Agra", "Cinema", "Block", "Jeevan")
    assert not position_possible(a, b, 5, index.order)
    assert position_possible(a, b, 4, index.order)


def test_lake_mendota_monona_inverted_size_prefix_tables() -> None:
    index = TokenIndex(LAKE_Y, order_documents=(*LAKE_X, *LAKE_Y))
    assert index.order == tuple(LAKE_ORDER)
    assert named(index.inverted(LAKE_X[0]), 4) == {4, 6}
    assert named(index.size_candidates(LAKE_X[0], 0.8), 4) == set()
    # Page 56 incorrectly omits y5 (Monona); y7 in that page has neither prefix token.
    extra = TokenIndex((*LAKE_Y, frozenset(["Dane", "Area", "Mendota"])))
    assert named(extra.inverted({"Lake", "Monona"}), 4) == {4, 5, 6}
    for query, expected in zip(LAKE_X, ({6}, {4, 5, 6}, {4, 6}), strict=True):
        assert named(index.prefix_candidates(query, 2, indexed=True), 4) == expected
    # Pages 61-63 print >2 but use k=2 prefixes; their candidates are conservative.
    assert named(index.candidates(LAKE_X[0], SetRule("overlap", 2, strict=True)).ids, 4) == set()


def test_lake_position_filter_skips_full_verification() -> None:
    a = frozenset(["Dane", "Research", "Area", "Mendota", "Lake"])
    b = frozenset(["Research", "Area", "Mendota", "Lake", "Monona"])
    index = TokenIndex((b,), order_documents=(a, b))
    assert not position_possible(a, b, 5, LAKE_ORDER)
    assert position_possible(a, b, 4, LAKE_ORDER)
    calls = []
    result = index.search(
        a,
        SetRule("overlap", 4, strict=True),
        scorer=lambda x, y: calls.append((x, y)) or len(x & y),
    )
    assert result.ids == frozenset() and not calls
    assert result.trace.verified == 0
    assert index.search(a, SetRule("overlap", 4)).ids == frozenset({0})


@pytest.mark.parametrize("measure", ["overlap", "jaccard", "dice"])
def test_exhaustive_set_alphabet_all_thresholds(measure: str) -> None:
    values = tuple(frozenset(c) for n in range(5) for c in combinations("ABCD", n))
    index = TokenIndex(values)
    thresholds = (0, 1, 2, 3, 4, 5) if measure == "overlap" else (0, 0.2, 0.5, 2 / 3, 0.9, 1)
    for a in values:
        for t in thresholds:
            for strict in (False, True):
                rule = SetRule(measure, t, strict=strict)
                expected = frozenset(
                    i
                    for i, b in enumerate(values)
                    if (set_score(a, b, measure) > t if strict else set_score(a, b, measure) >= t)
                )
                assert index.search(a, rule).ids == expected, (a, t, strict)


def test_qgram_repeated_short_empty_and_float_boundaries() -> None:
    values = ("", "A", "AA", "AAA", "AAAA", "AB", "BA", "ABAB", "BABA")
    for q in (1, 2, 3):
        grams = tuple(q_grams(s, q=q) for s in values)
        index = TokenIndex(grams)
        for a in grams:
            for b in grams:
                boundary = set_score(a, b, "jaccard")
                for t in (boundary, nextafter(boundary, 0), nextafter(boundary, 1)):
                    for strict in (False, True):
                        expected = frozenset(
                            i
                            for i, v in enumerate(grams)
                            if (
                                set_score(a, v, "jaccard") > t
                                if strict
                                else set_score(a, v, "jaccard") >= t
                            )
                        )
                        assert index.search(a, SetRule("jaccard", t, strict=strict)).ids == expected


@pytest.mark.parametrize("q", [1, 2, 3])
def test_unit_and_weighted_edit_exhaustive_with_zero_overlap(q: int) -> None:
    values = small_strings()
    index = EditIndex(values, q=q)
    for query in values:
        for budget in (0, 0.3, 0.6, 1, 1.9, 2):
            for cost in (1, 0.3):
                expected = frozenset(
                    i for i, s in enumerate(values) if independent_edit(query, s, cost) <= budget
                )
                result = index.candidates(query, budget, minimum_cost=cost)
                assert expected <= result.ids, (q, query, budget, cost)
                assert (
                    frozenset(
                        i for i in result.ids if independent_edit(query, values[i], cost) <= budget
                    )
                    == expected
                )
                folded = EditIndex(values, q=q, fold_pairs=("O0", "I1", "S5", "B8", "Z2"))
                assert expected <= folded.candidates(query, budget).ids
    assert EditIndex(("A", "B"), q=3).candidates("C", 1).ids == frozenset({0, 1})


def test_zero_cost_and_rebuild_after_same_count_edit_insert_delete() -> None:
    old = EditIndex(("AAAA", "BBBB"))
    assert old.candidates("AAAA", 0).ids == frozenset({0})
    new = EditIndex(("CCCC", "AAAA", "AAAA"))
    assert new.candidates("AAAA", 0).ids == frozenset({1, 2})
    zero = old.candidates("0000", 0, minimum_cost=0)
    assert zero.ids == frozenset({0, 1}) and zero.trace.fallback_reason
    before = TokenIndex(({"A"}, {"A", "B"}, {"C"}))
    after = TokenIndex(({"C"}, {"C", "B"}, {"A"}))
    assert before.order != after.order
    assert after.search({"A"}, SetRule("overlap", 1)).ids == frozenset({2})


def test_folded_retrieval_reduces_comparisons_without_losing_prefix_noise() -> None:
    values = ("ZZ0AAA0001", "ZZ9XYZ9999", "A" * 20, "ZZ0AAA0001")
    index = EditIndex(values, fold_pairs=("O0", "I1", "S5", "B8", "Z2"))
    result = index.candidates("ZZOAAAOOO1", 2)
    assert result.ids == frozenset({0, 3})
    assert result.trace.reduction > 0
    assert result.trace.fallback_reason is None


def test_invalid_bounds_fail_explicitly() -> None:
    with pytest.raises(ValueError):
        EditIndex(("x",), q=0)
    with pytest.raises(ValueError):
        EditIndex(("x",), fold_pairs=("O0", "0Q"))
    for value in (-1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            EditIndex(("x",)).candidates("x", value)
    with pytest.raises(ValueError):
        SetRule("jaro", 0.8)


def test_position_stage_prunes_surviving_prefix_candidate() -> None:
    a, b = frozenset("ACE"), frozenset("ABD")
    index = TokenIndex((b,), order_documents=tuple(frozenset(c) for c in "ABCDE"))
    result = index.candidates(a, SetRule("overlap", 2))
    assert result.trace.stages[-2].candidates == 1
    assert result.trace.stages[-1].name == "position"
    assert result.trace.stages[-1].candidates == 0


def test_w6_page41_lake_overlap_table_and_page42_jaccard_discrepancy() -> None:
    assert [[len(a & b) for b in LAKE_Y] for a in LAKE_X] == [[1, 0, 2], [2, 2, 3], [2, 1, 3]]
    expected = [[0.25, 0, 0.5], [0.5, 0.5, 0.75], [0.4, 1 / 6, 0.6]]
    for a, scores in zip(LAKE_X, expected, strict=True):
        assert [set_score(a, b, "jaccard") for b in LAKE_Y] == scores
    # The slide prints .2 for (x3,y4); two shared tokens / five union tokens = .4.
    index = TokenIndex(LAKE_Y)
    assert index.search(LAKE_X[2], SetRule("jaccard", 0.3)).ids == frozenset({0, 2})
    assert index.search(LAKE_X[2], SetRule("jaccard", 0.6, strict=True)).ids == frozenset()
    assert index.search(LAKE_X[2], SetRule("jaccard", 0.6)).ids == frozenset({2})


def test_w6_page45_vishwanathan_qgram_bag_bound() -> None:
    from record_match.blocking import unpadded_grams

    left, right = "vishwanathan", "vishvnahtan"
    a, b = unpadded_grams(left, 2), unpadded_grams(right, 2)
    assert (sum(a.values()), sum(b.values())) == (11, 10)
    assert sum((a & b).values()) == 5
    assert max(sum(a.values()), sum(b.values())) - 2 * 4 == 3
    assert independent_edit(left, right) == 4
    assert EditIndex((right,), q=2).candidates(left, 4).ids == frozenset({0})
    assert unpadded_grams("vishvan", 2) - unpadded_grams("vishwan", 2) == {"hv": 1, "va": 1}

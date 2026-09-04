"""Linguistic similarity (`SETU-0021`, `§8.2`, `C§4.5`, `C§4.6`, `D-027`, `D-029`).

`Lsim` is the name signal. It has to do three things that are easy to get wrong
separately and expensive to get wrong together:

* implement the three `C§4.5` lexical measures as themselves, so the report can
  cite the course procedure rather than describe an invention;
* combine them the way `C§4.6` step 4 says — token similarity is the max of
  edit distance and a synonym hit; token-set similarity is the mean of best
  matches **in each direction** — because a one-directional mean scores `name`
  against `owner_full_name` differently depending on argument order;
* refuse to tune away the cases the rest of the matcher exists to carry.
  `Address ↔ Location` staying below 0.8 is `§8.3`. `vehicle_id` staying below
  0.75 against the other shared-key names is `D-027`. Both are tests, not
  comments.
"""

from __future__ import annotations

import itertools
import math

import pytest

from match.lsim import (
    LSIM_REACHABLE_KEYS,
    SHARED_KEY_NAMES,
    cosine,
    directed_token_set_similarity,
    format_shared_key_matrix,
    jaccard,
    lsim,
    normalized_edit_distance,
    shared_key_matrix,
    token_set_similarity,
    token_similarity,
)
from match.tokens import drop_stops, expand, token_set, tokenize

SLIDE_THETA = 0.8
PROPOSE_THETA = 0.75  # D-006 / §8.3


# ── C§4.5: the three lexical measures, as themselves ───────────────────────────


def test_normalized_edit_distance_is_one_on_identity() -> None:
    assert normalized_edit_distance("registration", "registration") == 1.0
    assert normalized_edit_distance("", "") == 1.0


def test_normalized_edit_distance_is_zero_on_total_mismatch() -> None:
    """`kitten`/`sitting` is the textbook pair; `abc`/`xyz` is a complete miss."""
    assert normalized_edit_distance("abc", "xyz") == 0.0
    # 3 edits, longest length 7 → 1 - 3/7.
    assert normalized_edit_distance("kitten", "sitting") == pytest.approx(1 - 3 / 7)


def test_normalized_edit_distance_is_symmetric_and_in_unit_interval() -> None:
    pairs = (("cust", "customer"), ("mark", "number"), ("veh", "vehicle"), ("", "ab"))
    for left, right in pairs:
        score = normalized_edit_distance(left, right)
        assert 0.0 <= score <= 1.0
        assert score == normalized_edit_distance(right, left)


def test_jaccard_over_token_sets() -> None:
    assert jaccard(frozenset(), frozenset()) == 0.0
    assert jaccard({"a"}, frozenset()) == 0.0
    assert jaccard({"registration", "number"}, {"registration", "number"}) == 1.0
    assert jaccard({"registration", "number"}, {"registration", "vehicle"}) == pytest.approx(1 / 3)
    assert jaccard({"a"}, {"a", "b"}) == pytest.approx(1 / 2)


def test_jaccard_is_symmetric() -> None:
    left, right = {"registration", "mark", "text"}, {"number", "vehicle"}
    assert jaccard(left, right) == jaccard(right, left)


def test_cosine_over_token_frequency_vectors() -> None:
    """`C§4.5` — token-level cosine, not character n-grams."""
    assert cosine({}, {}) == 0.0
    assert cosine({"name": 1}, {"name": 1}) == pytest.approx(1.0)
    # Name vs FullName after tokenization: {name} vs {full, name}.
    assert cosine({"name": 1}, {"full": 1, "name": 1}) == pytest.approx(1 / math.sqrt(2))
    assert cosine({"a": 2, "b": 1}, {"a": 2, "b": 1}) == pytest.approx(1.0)


def test_cosine_is_symmetric_and_orthogonal_on_disjoint_tokens() -> None:
    assert cosine({"address": 1}, {"location": 1}) == 0.0
    left, right = {"registration": 1, "number": 1}, {"vehicle": 1, "number": 1}
    assert cosine(left, right) == cosine(right, left)


# ── C§4.6 step 4: token similarity and token-set similarity ────────────────────


def test_token_similarity_is_one_on_a_synonym_hit() -> None:
    """`plate` vs `registration` is zero on edit distance and one on the thesaurus."""
    assert normalized_edit_distance("plate", "registration") < 0.3
    assert token_similarity("plate", "registration") == 1.0
    assert token_similarity("mark", "number") == 1.0
    assert token_similarity("registration", "registration") == 1.0


def test_token_similarity_falls_back_to_edit_distance() -> None:
    assert token_similarity("cust", "customer") == normalized_edit_distance("cust", "customer")
    assert token_similarity("text", "vehicle") == normalized_edit_distance("text", "vehicle")


def test_token_set_similarity_is_symmetric() -> None:
    """Acceptance: a one-directional mean is not this function."""
    names = (
        "name",
        "owner_full_name",
        "plate_text",
        "vehicle_regn",
        "Address",
        "Location",
        "CustID",
        "CustomerNumber",
    )
    for left, right in itertools.combinations(names, 2):
        assert lsim(left, right) == lsim(right, left)
        assert token_set_similarity(token_set(left), token_set(right)) == token_set_similarity(
            token_set(right), token_set(left)
        )


def test_a_one_directional_mean_depends_on_argument_order() -> None:
    """`C§4.6` / SETU-0021 step 2 — `name` vs `owner_full_name` is the worked case.

    The short name is a perfect subset of the long one, so one direction is 1.0
    and the other is pulled down by `owner` and `full`. Averaging both is what
    makes `Lsim` usable as a matrix entry; keeping only the generous direction
    would make every short name a match for every longer one that contains it.
    """
    short = token_set("name")
    long = token_set("owner_full_name")
    assert "name" in short and "name" in long
    forward = directed_token_set_similarity(short, long)
    backward = directed_token_set_similarity(long, short)
    assert forward == pytest.approx(1.0)
    assert backward < 0.6
    assert token_set_similarity(short, long) == pytest.approx((forward + backward) / 2)
    assert lsim("name", "owner_full_name") == lsim("owner_full_name", "name")


def test_lsim_is_one_on_identity_and_in_unit_interval() -> None:
    for name in (*SHARED_KEY_NAMES, "vrn", "owner_full_name", "CustID"):
        assert lsim(name, name) == pytest.approx(1.0)
        assert 0.0 <= lsim(name, "unrelated_column_xyz") <= 1.0


# ── C§4.6 worked example ───────────────────────────────────────────────────────


def _lecture_tokens(name: str) -> frozenset[str]:
    """The lecture's own tiny thesaurus: `cust` → `customer`. Not ours (`D-029`).

    SETU-0020's domain table only contains forms that appear in `§4` or `§7`.
    `cust` does not, and padding the production thesaurus with unused entries
    is how `Lsim` inflates on pairs the gold set never sees.
    """
    rewritten = tuple("customer" if token == "cust" else token for token in tokenize(name))
    return drop_stops(expand(rewritten))


def test_custid_customer_number_clears_the_slide_threshold() -> None:
    """`CustID ↔ CustomerNumber = 0.92 (edit distance)` — within ±0.08 (`D-029`).

    Raw Levenshtein on the untokenized strings is 0.29; the course procedure is
    tokenize, expand, drop stops, then token-set similarity. With the lecture's
    `cust→customer` abbreviation, `id` drops as a conditional stop and the
    remaining comparison is `{customer}` vs `{customer, number}`.
    """
    left = _lecture_tokens("CustID")
    right = _lecture_tokens("CustomerNumber")
    assert left == {"customer"}
    assert right == {"customer", "number"}
    score = token_set_similarity(left, right)
    assert abs(score - 0.92) <= 0.08
    assert score >= SLIDE_THETA


def test_name_fullname_is_the_shared_token_case() -> None:
    """`Name ↔ FullName = 0.88 (cosine)` on the slide (`D-029`).

    Token-level cosine of `{name}` vs `{full, name}` is `1/√2 ≈ 0.707`. Token-set
    `Lsim` averages both directions and lands at 0.75. Neither is 0.88, and
    chasing 0.88 would mean dropping `full` as a stop token, which makes the
    score 1.0 and destroys the reason both directions exist. The test pins the
    computed values so they cannot be quietly tuned toward the slide.
    """
    left, right = token_set("Name"), token_set("FullName")
    assert left == {"name"}
    assert right == {"full", "name"}
    assert cosine({"name": 1}, {"full": 1, "name": 1}) == pytest.approx(1 / math.sqrt(2))
    assert jaccard(left, right) == pytest.approx(0.5)
    score = lsim("Name", "FullName")
    assert score == pytest.approx(0.75)
    # Still a true correspondence the slide accepts at θ = 0.8? No — 0.75 is
    # the review band under D-006, which is the honest reading of a name that
    # is a proper subset of another. The qualitative lesson stands: this pair
    # is much stronger than Address↔Location.
    assert score > lsim("Address", "Location")


def test_address_location_stays_below_threshold() -> None:
    """The known recall failure (`§8.3`, `C§4.6`). Not tuned away (`D-029`).

    They share no token, no synonym, and no letters that edit distance can
    use. A thesaurus entry pairing them would make `Lsim` 1.0 and delete the
    example the slide exists to teach.
    """
    score = lsim("Address", "Location")
    assert score < SLIDE_THETA
    assert score < PROPOSE_THETA
    assert jaccard(token_set("Address"), token_set("Location")) == 0.0
    assert cosine({"address": 1}, {"location": 1}) == 0.0


# ── Shared-key matrix (`§8.2`, `D-027`) ────────────────────────────────────────


def test_the_four_reachable_shared_keys_score_above_theta() -> None:
    """Six pairs, not ten. The four names `D-027` says `Lsim` reaches.

    The original acceptance asked for all ten pairs among the five names.
    Four of those ten include `vehicle_id`, whose token set is `{vehicle}`.
    Forcing those above 0.75 is the same damage `D-027` already refused:
    expanding `id` → `number` so `camera_id` resembles `Vehicle.vrn`.
    """
    matrix = shared_key_matrix()
    pairs = list(itertools.combinations(LSIM_REACHABLE_KEYS, 2))
    assert len(pairs) == 6
    missed = [
        (left, right, matrix[left][right])
        for left, right in pairs
        if matrix[left][right] < PROPOSE_THETA
    ]
    assert missed == [], f"Lsim below {PROPOSE_THETA} on {missed}"


def test_vehicle_id_is_not_carried_by_lsim_alone() -> None:
    """`D-027` — the fifth shared key is `Isim`'s. `Lsim` must not be tuned to take it."""
    matrix = shared_key_matrix()
    for other in LSIM_REACHABLE_KEYS:
        score = matrix["vehicle_id"][other]
        assert score < PROPOSE_THETA, (
            f"vehicle_id vs {other} = {score:.3f}: Lsim was forced to cover "
            "the name D-027 left for Isim"
        )
    # It does share `vehicle` with vehicle_regn / veh_reg_num, so it is not
    # invisible — just not above θ. That is the named distinction in the gold set.
    assert matrix["vehicle_id"]["vehicle_regn"] > matrix["vehicle_id"]["plate_text"]
    assert "number" not in token_set("vehicle_id")
    assert "registration" not in token_set("vehicle_id")


def test_lsim_against_the_global_key_matches_the_four_of_five() -> None:
    """Source-to-global, which is what `SETU-0024` will combine into `Wsim`."""
    reachable = {
        "plate_text": lsim("plate_text", "vrn"),
        "vehicle_regn": lsim("vehicle_regn", "vrn"),
        "registration_mark": lsim("registration_mark", "vrn"),
        "veh_reg_num": lsim("veh_reg_num", "vrn"),
    }
    for name, score in reachable.items():
        assert score >= PROPOSE_THETA, f"{name} → vrn = {score:.3f}"
    assert lsim("vehicle_id", "vrn") < PROPOSE_THETA


def test_the_shared_key_matrix_is_recorded_and_symmetric() -> None:
    """Step 4 — the matrix exists as a value, not only as passing inequalities."""
    matrix = shared_key_matrix()
    assert set(matrix) == set(SHARED_KEY_NAMES)
    for row in matrix.values():
        assert set(row) == set(SHARED_KEY_NAMES)
    for left, right in itertools.product(SHARED_KEY_NAMES, repeat=2):
        assert matrix[left][right] == pytest.approx(matrix[right][left])
        if left == right:
            assert matrix[left][right] == pytest.approx(1.0)
    rendered = format_shared_key_matrix()
    for name in SHARED_KEY_NAMES:
        assert name in rendered
    # A recorded matrix that omitted a name would still have the right shape
    # if we only checked length; the header has to name each column.
    assert rendered.count("vehicle_id") >= 2

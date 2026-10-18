"""Instance-based matching (`SETU-0023`, `§8.2`, `C§4.5`, `C§4.4`, `D-032`).

Profiles are built **offline from the generator**, not from a running source:
`sources.generator.build.generate_corpus` is pure and seeded, and
`wrappers.profiling` is pure functions over value lists. So these are the values the
five sources actually hold, in each source's own spelling (`§4.6`), with no database
and no services — and the numbers below are reproducible rather than captured.

`Isim` is **source-to-source**. The mediated schema is a GAV view (`§9.1`) and holds no
rows, so there is no global-side profile and `Isim(source, global)` is not a computable
quantity; `§8.1` says source-to-source similarity is what makes a group cohere, and
`SETU-0024` aggregates it. `test_the_handoff_setu_0024_depends_on` pins that number.
"""

from __future__ import annotations

import ast
import itertools
import statistics
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

import pytest

from common.profile import AlphabetComposition, AttributeProfile, ProfileScalar
from match.isim import (
    InstanceMatch,
    aligned_overlap,
    best_peer,
    cardinality_similarity,
    character_profile,
    digit_share,
    isim,
    key_versus_nullable,
    length_similarity,
    range_similarity,
    separator_rate,
    uniqueness,
)
from sources.generator.build import generate_corpus
from wrappers.profiling import profile_attribute

ISIM_MODULE = Path(__file__).resolve().parents[2] / "src" / "match" / "isim.py"

REJECT_LINE = 0.45
"""`§8.3` — below this a correspondence is rejected outright, no review."""

# Corpus field name per (source, relation). `morth` is nested (`H8`) and is flattened
# here the way its wrapper flattens it, so the profiled shape matches the descriptor.
LAYOUT: Mapping[str, Mapping[str, str]] = {
    "anpr": {
        "cameras": "cameras",
        "plate_reads": "plate_reads",
        "observed_vehicle": "observed_vehicle",
    },
    "insurance": {"insurer": "insurers", "policy": "policies", "claim": "claims"},
    "rto": {
        "owner": "owners",
        "registration": "registrations",
        "fitness": "fitness",
        "hypothecation": "hypothecation",
    },
    "theft": {"theft_report": "theft_reports", "scrappage": "scrappage"},
    "morth": {"enforcement_case": "enforcement_cases", "challan": "challans"},
}

# The five names `H1` gives one column, one per source (`§4.6`).
FIVE = {
    "anpr": ("anpr", "plate_reads", "plate_text"),
    "insurance": ("insurance", "policy", "vehicle_regn"),
    "rto": ("rto", "registration", "registration_mark"),
    "theft": ("theft", "theft_report", "veh_reg_num"),
    "morth": ("morth", "enforcement_case", "vehicle_id"),
}

# Every column that carries the shared key — `SharedKeyDescriptor.relations` lists
# three relations for `rto` and two each for `theft` and `morth`.
CARRIERS = frozenset(
    {
        *FIVE.values(),
        ("rto", "fitness", "registration_mark"),
        ("rto", "hypothecation", "registration_mark"),
        ("theft", "scrappage", "veh_reg_num"),
        ("morth", "challan", "vehicle_id"),
    }
)


def canon_vrn(value: ProfileScalar) -> str:
    """`D-005`'s canonical form, supplied **locally** to these tests.

    `canon_vrn` is `§11.1`'s and `plan/SETU-0031.md` step 1 owns it, in `P04`. This is
    a `P03` task, so `Isim` takes a normalizer as a parameter and the test provides
    one — the same seam `ssim`'s `name_similarity` uses, and the same call `D-029` made
    for the lecture's own abbreviation. Three partial copies of this already exist in
    the tree (`D-032`); this deliberately is not a fourth in `src/`.
    """
    return "".join(ch for ch in str(value) if ch.isalnum()).upper()


def _flatten(row: Mapping[str, object]) -> dict[str, object]:
    flat: dict[str, object] = {}
    for key, value in row.items():
        if isinstance(value, dict):
            flat.update({f"{key}_{inner}": v for inner, v in value.items()})
        elif not isinstance(value, list):
            flat[key] = value
    return flat


@lru_cache(maxsize=1)
def profiles() -> Mapping[tuple[str, str, str], AttributeProfile]:
    """Every column of all five sources, profiled offline. Seeded, so stable."""
    corpus = generate_corpus()
    built: dict[tuple[str, str, str], AttributeProfile] = {}
    for source, relations in LAYOUT.items():
        for relation, field in relations.items():
            rows = [_flatten(row) for row in getattr(corpus, field)]
            for column in sorted({key for row in rows for key in row}):
                values = [row.get(column) for row in rows]
                built[(source, relation, column)] = profile_attribute(
                    relation,
                    column,
                    values,  # type: ignore[arg-type]
                )
    return built


def _profile(key: tuple[str, str, str]) -> AttributeProfile:
    return profiles()[key]


def test_the_five_shared_key_columns_are_all_profiled() -> None:
    """Guards every number below: a typo in a key would silently skip an assertion."""
    assert set(profiles()) >= CARRIERS
    assert len(profiles()) == 90
    assert {
        ("rto", "registration", "colour"),
        ("anpr", "observed_vehicle", "make_seen"),
        ("anpr", "observed_vehicle", "model_seen"),
    } <= set(profiles())
    for key in FIVE.values():
        assert _profile(key).distinct_count > 0, key


# ── criterion 1: the raw-to-normalized delta (§8.2, step 5) ─────────────────────


def _cross_format_pairs() -> list[tuple[tuple[str, str, str], tuple[str, str, str]]]:
    """The five principal columns pairwise, minus the one the spec excludes.

    `insurance` and `morth` both spell the plate compact-uppercase **by design**
    (`§4.6`), so their raw overlap is already high and `SETU-0023` excludes that pair
    from the raw claim by name. It is asserted separately below rather than dropped.
    """
    return [
        (left, right)
        for left, right in itertools.combinations(sorted(FIVE.values()), 2)
        if {left[0], right[0]} != {"insurance", "morth"}
    ]


def test_overlap_rises_from_near_zero_raw_to_above_the_threshold_normalized() -> None:
    """Acceptance: below 0.30 raw, above 0.95 normalized (`§8.2`, step 5).

    This is the project's clearest single piece of evidence that `§11` and `§8` are
    different problems: the same nine pairs go from **no** measurable agreement to
    almost total agreement, and nothing about the columns changed — only the
    comparison's normalizer.
    """
    raw: list[float] = []
    normalized: list[float] = []
    for left, right in _cross_format_pairs():
        match = isim(_profile(left), _profile(right), normalize=canon_vrn)
        raw.append(match.raw_overlap)
        normalized.append(match.value_overlap)
    assert len(raw) == 9
    assert max(raw) == 0.0, "no cross-format pair shares a single raw value"
    assert min(normalized) > 0.95
    assert min(normalized) == pytest.approx(0.955, abs=5e-4)


def test_the_insurance_morth_pair_is_already_aligned() -> None:
    """The pair `SETU-0023` excludes from the raw claim, asserted rather than dropped.

    Both spell the plate compact-uppercase, so normalization has nothing to do here —
    and the delta being ~0 is the control that makes the other nine meaningful.
    """
    match = isim(_profile(FIVE["insurance"]), _profile(FIVE["morth"]), normalize=canon_vrn)
    assert match.raw_overlap == pytest.approx(0.800, abs=5e-4)
    assert match.normalization_gain == 0.0


def test_the_normalization_gain_separates_the_two_cases() -> None:
    """Step 5's number, as a property of the result rather than a report's arithmetic."""
    across = isim(_profile(FIVE["anpr"]), _profile(FIVE["rto"]), normalize=canon_vrn)
    within = isim(_profile(FIVE["insurance"]), _profile(FIVE["morth"]), normalize=canon_vrn)
    assert across.normalization_gain == pytest.approx(0.977, abs=5e-4)
    assert within.normalization_gain == 0.0


# ── criterion 2: coverage is separate, and a small source is not punished ────────


def test_a_small_source_is_not_depressed_by_being_small() -> None:
    """Acceptance: coverage is its own metric and never enters the score.

    `theft` holds twenty registrations against `rto`'s five hundred — by design
    (`§6.2` cohorts: only some vehicles are stolen). Jaccard would charge that
    difference to similarity and report ~0.04, which reads exactly like a
    normalization failure. Containment of the smaller side reports 1.000, and the
    smallness is published as coverage instead.
    """
    match = isim(_profile(FIVE["theft"]), _profile(FIVE["rto"]), normalize=canon_vrn)
    assert _profile(FIVE["theft"]).distinct_count == 20
    assert _profile(FIVE["rto"]).distinct_count == 500
    assert match.value_overlap == 1.0
    assert match.coverage == pytest.approx(0.040, abs=5e-4)
    assert match.probed == 2
    assert match.score > 0.9


def test_coverage_is_not_a_term_in_the_score() -> None:
    """Asserted structurally, so the separation cannot be lost by a later edit."""
    fields = {
        "character_profile": 0.8,
        "value_overlap": 0.9,
        "cardinality": 0.7,
        "distribution": None,
        "raw_overlap": 0.1,
        "case_agreement": 0.5,
        "probed": 10,
        "key_versus_nullable": False,
    }
    poor = InstanceMatch(**fields, coverage=0.01)  # type: ignore[arg-type]
    rich = InstanceMatch(**fields, coverage=1.00)  # type: ignore[arg-type]
    assert poor.score == rich.score
    assert poor.score == pytest.approx((0.8 + 0.9 + 0.7) / 3)


# ── criterion 3: the character profile, on raw values (D-032) ───────────────────


def test_each_shared_key_columns_nearest_neighbour_is_another_one() -> None:
    """Acceptance criterion 3, in the reading that is true (`D-032`).

    On **raw** values, every one of the nine columns carrying the shared key has
    another shared-key column as its single most similar column, at 1.000 — across
    four spellings and two lengths, with no normalization involved. That is the
    character profile doing the job `§8.2` gives it.
    """
    everything = profiles()
    for column in sorted(CARRIERS):
        best_score, best_column = max(
            (character_profile(_profile(column), profile), other)
            for other, profile in everything.items()
            if other != column
        )
        assert best_column in CARRIERS, (column, best_column, best_score)
        assert best_score == pytest.approx(1.0, abs=1e-3)


def test_shared_key_columns_are_closer_to_each_other_than_to_anything_else() -> None:
    """The same claim in aggregate, which is where the margin is visible."""
    everything = profiles()
    peers = [
        character_profile(_profile(a), _profile(b))
        for a, b in itertools.combinations(sorted(CARRIERS), 2)
    ]
    outsiders = [
        character_profile(_profile(a), profile)
        for a in CARRIERS
        for other, profile in everything.items()
        if other not in CARRIERS
    ]
    assert statistics.mean(peers) == pytest.approx(0.914, abs=5e-3)
    assert statistics.mean(outsiders) == pytest.approx(0.696, abs=5e-3)
    assert statistics.mean(peers) > statistics.mean(outsiders)


def test_the_strict_reading_of_criterion_three_is_false_and_h13_is_why() -> None:
    """`D-032`: three false friends outrank a cross-format peer on raw values.

    Read as "every peer above every outsider" the criterion fails, and it should:
    `insurance.claim.claim_id` (0.959) and `rto`'s `chassis_no`/`engine_no` (0.917)
    beat the 0.846 between the two format groups. They are short alphanumeric
    identifiers — exactly `H13`'s false friends — and the character profile has no way
    to know better on raw values. Closing that gap is what value-set overlap after
    normalization does, which is why `§8.2` has three instance measures and not one.
    Pinned so nobody later reads this as a defect in the character profile.
    """
    everything = profiles()
    worst_peer = min(
        character_profile(_profile(a), _profile(b))
        for a, b in itertools.combinations(sorted(CARRIERS), 2)
    )
    # Each outsider column once, at its best score against any carrier.
    best_per_outsider = {
        other: max(character_profile(_profile(a), profile) for a in CARRIERS)
        for other, profile in everything.items()
        if other not in CARRIERS
    }
    ranked = sorted(best_per_outsider.items(), key=lambda pair: -pair[1])
    assert worst_peer == pytest.approx(0.846, abs=5e-3)
    assert ranked[0][1] > worst_peer
    assert {column[2] for column, _ in ranked[:4]} == {
        "claim_id",
        "image_ref",
        "chassis_no",
        "engine_no",
    }

    # And normalized value overlap is what separates them.
    plate = isim(_profile(FIVE["anpr"]), _profile(FIVE["rto"]), normalize=canon_vrn)
    friend = isim(
        _profile(FIVE["rto"]), _profile(("insurance", "claim", "claim_id")), normalize=canon_vrn
    )
    assert plate.value_overlap > 0.95
    assert friend.value_overlap == 0.0


def test_case_folding_is_what_keeps_theft_in_the_neighbourhood() -> None:
    """`D-032`: `§8.2`'s own example is `DL 8C AB 1234` against `dl8cab1234`.

    `theft` is the one lowercase source (`H2`). Folding case is not cosmetic — without
    it `theft.veh_reg_num` has no shared-key column in its top four at all and looks
    like a date column. The case difference is still reported, because it is precisely
    why `§11` exists.
    """
    theft = _profile(FIVE["theft"])
    insurance = _profile(FIVE["insurance"])
    assert digit_share(theft.alphabet) == pytest.approx(digit_share(insurance.alphabet), abs=1e-3)
    assert theft.alphabet.letters_lower > 0 and theft.alphabet.letters_upper == 0
    assert insurance.alphabet.letters_upper > 0 and insurance.alphabet.letters_lower == 0
    assert character_profile(theft, insurance) == pytest.approx(1.0)
    # Reported, not scored.
    assert isim(theft, insurance, normalize=canon_vrn).case_agreement == 0.0


def test_length_similarity_is_defined_where_kl_divergence_is_not() -> None:
    """`D-032`: `C§4.5` names KL, and KL is infinite on the shared key.

    The two format groups are single-valued at 13 and 10 characters, so their supports
    are disjoint — `KL(p‖q)` diverges and histogram intersection is 0. Earth-mover
    reports 0.769, which is what "three characters apart on a thirteen-character
    value" should mean.
    """
    thirteen, ten = {13: 40}, {10: 40}
    assert length_similarity(thirteen, ten) == pytest.approx(1 - 3 / 13, abs=1e-3)
    assert length_similarity(thirteen, thirteen) == 1.0
    # Intersection — the obvious alternative — cannot tell 10 from 40.
    assert length_similarity(thirteen, {40: 40}) < length_similarity(thirteen, ten)
    assert length_similarity({}, ten) == 0.0


def test_separator_rate_distinguishes_the_two_spellings() -> None:
    spaced = _profile(FIVE["anpr"]).alphabet
    compact = _profile(FIVE["insurance"]).alphabet
    assert separator_rate(spaced) == pytest.approx(3 / 13, abs=1e-3)
    assert separator_rate(compact) == 0.0


# ── criterion 4: cardinality, and the key-versus-nullable gate (C§4.4) ──────────


def _synthetic(
    *,
    relation: str,
    attribute: str,
    values: list[ProfileScalar | None],
) -> AttributeProfile:
    return profile_attribute(relation, attribute, values)


def test_the_generated_corpus_has_no_nulls_at_all() -> None:
    """Stated up front, because it decides how criterion 4 can honestly be tested.

    None of the 90 columns contains a null, though many are *declared* nullable — the
    descriptor flag says what the schema permits, not what the data holds. This is
    consistent with `§5`: its hazard table has no null-heavy-column entry, and `H10`
    is **row**-level absence — a vehicle missing from a source — not column-level
    nulls. (`common/profile.py`'s docstring says `§5` designs in "null-heavy columns";
    `§5` does not.)

    The consequence is that `key_versus_nullable` cannot fire on any real profile
    here, so it is exercised against constructed ones below. Saying so is the point:
    a predicate tested only on synthetic input, where the real data can never reach
    it, looks like coverage and is not.
    """
    assert all(profile.null_rate == 0.0 for profile in profiles().values())
    assert not any(
        key_versus_nullable(_profile(a), _profile(b))
        for a, b in itertools.combinations(sorted(FIVE.values()), 2)
    )


def test_a_candidate_key_is_recognized_from_instances_alone() -> None:
    """`C§4.4`'s key evidence, without reading a descriptor."""
    key = _synthetic(relation="r", attribute="k", values=["a", "b", "c", "d"])
    repeated = _synthetic(relation="r", attribute="s", values=["a", "a", "b", "b"])
    assert uniqueness(key) == 1.0
    assert uniqueness(repeated) == 0.5


def test_the_shared_key_is_a_key_in_seven_of_its_nine_carriers() -> None:
    """A real `Isim` observation, and it must not be read as a mismatch.

    The shared key is unique wherever a source holds one row per vehicle. It is not
    unique in two places, and both are designed in:

    * `anpr.plate_reads.plate_text` — 4,000 sightings over 460 vehicles. A camera sees
      a vehicle many times; the column is the plate, not the row's identity.
    * `insurance.policy.vehicle_regn` — 620 policies over 430 vehicles, which is `H11`
      ("two overlapping policies") showing up in the profile.

    So `cardinality_similarity` reports a genuine difference between `plate_text` and
    `registration_mark` — same domain, different multiplicity — and that difference is
    evidence a reviewer should see on `§19.4`, not noise to be flattened. It is also
    why `anpr`'s best instance agreement is 0.845 rather than ~1.0.
    """
    unique = {c for c in CARRIERS if uniqueness(_profile(c)) == 1.0}
    assert len(unique) == 7
    assert CARRIERS - unique == {FIVE["anpr"], FIVE["insurance"]}
    assert uniqueness(_profile(FIVE["anpr"])) == pytest.approx(0.115, abs=5e-4)
    assert uniqueness(_profile(FIVE["insurance"])) == pytest.approx(0.694, abs=5e-4)
    assert cardinality_similarity(_profile(FIVE["anpr"]), _profile(FIVE["rto"])) == pytest.approx(
        0.557, abs=5e-3
    )


def test_a_declared_key_stays_below_the_reject_line_against_a_nullable_column() -> None:
    """Acceptance: a declared key never scores above the constraint gate (`C§4.4`).

    Constructed profiles, for the reason the previous test states. The key is unique
    and never null; the other column is half null and heavily repeated, which is what
    a nullable free-text column looks like. They disagree on uniqueness and on null
    rate at once, so the pair lands under `§8.3`'s 0.45 reject line without any gate
    having to fire — and `key_versus_nullable` records the reason for the gate anyway,
    because `§8.2` says a demotion is evidence rather than a silent filter.
    """
    key = _synthetic(
        relation="registration",
        attribute="registration_mark",
        values=[f"ZZ-0A-AA-{n:04d}" for n in range(40)],
    )
    nullable = _synthetic(
        relation="owner",
        attribute="father_name",
        values=[None if n % 2 else "Ramesh" for n in range(40)],
    )
    match = isim(key, nullable, normalize=canon_vrn)
    assert nullable.null_rate == 0.5
    assert match.key_versus_nullable is True
    assert match.score < REJECT_LINE
    assert match.cardinality < 0.3


def test_cardinality_agreement_is_uniqueness_and_null_rate() -> None:
    same = _synthetic(relation="r", attribute="a", values=["a", "b", "c"])
    assert cardinality_similarity(same, same) == 1.0
    half_null = _synthetic(relation="r", attribute="b", values=["a", None, "b", None])
    assert cardinality_similarity(same, half_null) == pytest.approx(0.75)


def test_the_range_check_applies_only_to_numeric_columns() -> None:
    """Absent evidence is dropped from the mean, never scored zero (`D-030`, `§14.2`)."""
    text = _profile(FIVE["rto"])
    assert range_similarity(text, text) is None
    speed = _profile(("anpr", "plate_reads", "speed_kmph"))
    lane = _profile(("anpr", "plate_reads", "lane_no"))
    overlap = range_similarity(speed, lane)
    assert overlap is not None and 0.0 <= overlap <= 1.0
    assert range_similarity(speed, speed) == 1.0
    assert isim(text, text).distribution is None
    assert isim(speed, speed).distribution == 1.0


def test_a_boolean_column_is_not_treated_as_a_numeric_range() -> None:
    """`True` is an `int` in Python, and a boolean range is not a distribution."""
    flag = _synthetic(relation="hypothecation", attribute="hp_active", values=[True, False])
    number = _synthetic(relation="plate_reads", attribute="lane_no", values=[1, 2, 3])
    assert range_similarity(flag, number) is None


# ── the aligned probe set, on its own ───────────────────────────────────────────


def test_an_empty_sample_is_no_evidence_rather_than_disagreement() -> None:
    empty = AttributeProfile(
        relation="r",
        attribute="a",
        row_count=0,
        null_count=0,
        distinct_count=0,
        alphabet=AlphabetComposition(
            digits=0.0, letters_upper=0.0, letters_lower=0.0, whitespace=0.0, other=0.0
        ),
    )
    overlap = aligned_overlap(empty, _profile(FIVE["rto"]))
    assert overlap.score == 0.0
    assert overlap.probed == 0


def test_the_horizon_is_what_makes_truncated_samples_comparable() -> None:
    """Why the comparison is restricted rather than taken over both whole samples.

    `wrappers.profiling` samples the first 50 distinct values in sorted order, so a
    500-row column and a 20-row column hand over overlapping *prefixes* of one value
    space. Comparing the full samples measures the truncation instead of the columns:
    the same pair reads 0.04 that way and 1.000 on the range both prefixes cover.
    """
    small, large = _profile(FIVE["theft"]), _profile(FIVE["rto"])
    assert len(small.sample_values) < small.distinct_count + 1
    assert len(large.sample_values) == 50 < large.distinct_count

    aligned = aligned_overlap(small, large, canon_vrn)
    naive_left = {canon_vrn(v) for v in small.sample_values}
    naive_right = {canon_vrn(v) for v in large.sample_values}
    naive = len(naive_left & naive_right) / len(naive_left | naive_right)
    assert aligned.score == 1.0
    assert naive < 0.05


# ── the handoff SETU-0024 depends on ───────────────────────────────────────────


def test_the_handoff_setu_0024_depends_on() -> None:
    """`D-027`'s claim, finally measured: `Isim` is what reaches `morth.vehicle_id`.

    `D-027` took `vehicle_id` out of `Lsim`'s reach on purpose and said the instance
    signal would identify it. `SETU-0022` then made the requirement exact: with
    `Lsim = 0.694` and `Ssim = 0.691`, `Wsim` clears `θ = 0.75` under `D-006`'s
    weights only if `Isim ≥ 0.855`.

    It reaches **1.000** against `theft.veh_reg_num` and 0.908 averaged over all four
    peers, so the pair clears `θ` on either aggregation — 0.800 and 0.768. Both are
    asserted, because which one `SETU-0024` picks is its decision and neither must be
    a surprise.
    """
    peers = {name: _profile(key) for name, key in FIVE.items() if name != "morth"}
    name, match = best_peer(_profile(FIVE["morth"]), peers, normalize=canon_vrn)
    assert name == "theft"
    assert match.score == pytest.approx(1.0)

    every = {
        peer: isim(_profile(FIVE["morth"]), profile, normalize=canon_vrn).score
        for peer, profile in peers.items()
    }
    assert min(every.values()) > 0.80
    mean_agreement = statistics.mean(every.values())
    assert mean_agreement == pytest.approx(0.908, abs=5e-3)

    lsim_vehicle_id, ssim_vehicle_id = 0.694, 0.691
    for instance in (match.score, mean_agreement):
        wsim = 0.45 * lsim_vehicle_id + 0.20 * ssim_vehicle_id + 0.35 * instance
        assert wsim > 0.75, instance


def test_anpr_plate_text_also_clears_on_the_instance_signal() -> None:
    """The second-tightest pair from `SETU-0022`'s table: it needs `Isim ≥ 0.767`."""
    peers = {name: _profile(key) for name, key in FIVE.items() if name != "anpr"}
    _, match = best_peer(_profile(FIVE["anpr"]), peers, normalize=canon_vrn)
    assert match.score == pytest.approx(0.845, abs=5e-3)
    assert match.score > 0.767


def test_best_peer_needs_a_peer_and_breaks_ties_by_name() -> None:
    with pytest.raises(ValueError, match="no peers"):
        best_peer(_profile(FIVE["rto"]), {})
    twins = {
        "b": _profile(("rto", "fitness", "registration_mark")),
        "a": _profile(("rto", "hypothecation", "registration_mark")),
    }
    scores = {
        name: isim(_profile(FIVE["anpr"]), profile, normalize=canon_vrn).score
        for name, profile in twins.items()
    }
    if scores["a"] == scores["b"]:
        assert best_peer(_profile(FIVE["anpr"]), twins, normalize=canon_vrn)[0] == "a"


# ── the invariant, asserted over the import graph ──────────────────────────────


def test_isim_reads_only_profiles() -> None:
    """Acceptance: no bulk data is pulled — asserted, not intended.

    `§4.7` says the matcher never pulls bulk data and `MAX_SAMPLE_VALUES` is what
    makes that a fact. This checks the other half: nothing in the module can reach a
    database, a wrapper, an HTTP client or the snapshot, and it does not read a
    descriptor either — the constraint evidence `C§4.4` wants is derived from the
    profile, which is why `Isim` needs no schema at all.
    """
    tree = ast.parse(ISIM_MODULE.read_text(encoding="utf-8"), filename=str(ISIM_MODULE))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    forbidden = (
        "descriptor",
        "snapshot",
        "sqlite3",
        "psycopg",
        "pymysql",
        "httpx",
        "requests",
        "sources",
        "wrappers",
        "mediator",
    )
    assert not [name for name in imported if any(bad in name for bad in forbidden)], imported


def test_a_date_distribution_is_not_computable_from_a_profile() -> None:
    """`SETU-0023` step 4 asks for dates too. It cannot be done here, and this is why.

    `§4` stores dates four ways (`H3`), three of them as text. A profile carries
    lexicographic bounds, and on `DD-MM-YYYY` lexicographic order sorts by day of
    month — so `insurance.policy.start_dt` reports a `min_value` that is
    chronologically **later** than its `max_value`. That is not a range, and no
    distribution can be built from it.

    Making it one needs the declared `date_format`, which is descriptor evidence, and
    `Isim` reads profiles only. Inferring the format from the values instead is what
    `§11.2` explicitly forbids: `03-09-2026` and `09-03-2026` are both valid and mean
    different days. So the comparable date distribution belongs **after** `§11`
    normalization (`SETU-0031`), not inside the instance matcher.

    What the character profile does see is that all four formats are ten characters
    with one separator every few characters — which is correct: they are the same
    *kind* of value, differently spelled, and that is `H3` rather than a mismatch.
    """
    start = _profile(("insurance", "policy", "start_dt"))
    reported = _profile(("theft", "theft_report", "reported_on"))

    # The bound that proves the point: min is chronologically after max.
    assert str(start.min_value) == "06-05-2026"
    assert str(start.max_value) == "30-07-2025"
    assert range_similarity(start, reported) is None
    assert isim(start, reported).distribution is None

    # And the two spellings are the same kind of value to the character profile.
    assert sorted(start.length_histogram) == sorted(reported.length_histogram) == [10]
    assert character_profile(start, reported) > 0.9

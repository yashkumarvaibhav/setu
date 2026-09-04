"""The matcher's inputs (`SETU-0020`, `§8.1`, `§8.2`, `C§4.6`, `D-010`, `D-027`).

Four things have to be true before any score is computed, and each is asserted here
against something that would otherwise pass review:

* the `§7` mediated schema exists **in the descriptor shape**, so the matcher has a
  target side and `§9`'s `source → global` rules have somewhere to land (`D-010`);
* tokenization plus the thesaurus makes four of the five shared-key names comparable —
  and does **not** force the fifth, because forcing it was measured to damage three
  unrelated identifier columns (`D-027`);
* blocking cuts the pair count without losing a true correspondence, which is asserted
  against a hand-listed set rather than assumed;
* the gold set is sixty pairs, includes every `H13` false friend as a non-match, and
  contains no pair the matcher could satisfy trivially.
"""

from __future__ import annotations

import pytest

from common.descriptor import SourceDescriptor
from common.profile import SourceProfile
from common.vocabulary import AttributeType, PlateFormat, WireFormat
from match.cluster import candidate_pairs, keyword_blocked, type_compatible
from match.global_schema import GLOBAL_ATTRIBUTES, GLOBAL_ID, MEDIATED_SCHEMA
from match.gold import FALSE_FRIENDS, GOLD_SET, MATCHES, NON_MATCHES
from match.tokens import (
    ACRONYMS,
    CONDITIONAL_STOP,
    expand,
    qualified_token_set,
    token_set,
    tokenize,
)
from mediator.wire import payload_of
from wrappers.anpr import DESCRIPTOR as ANPR
from wrappers.insurance import DESCRIPTOR as INSURANCE
from wrappers.morth import DESCRIPTOR as MORTH
from wrappers.rto import DESCRIPTOR as RTO
from wrappers.serialize import SERIALIZERS, Envelope
from wrappers.theft import DESCRIPTOR as THEFT

FIVE = (ANPR, INSURANCE, RTO, THEFT, MORTH)
SHARED_KEYS = {
    "anpr": "plate_text",
    "insurance": "vehicle_regn",
    "rto": "registration_mark",
    "theft": "veh_reg_num",
    "morth": "vehicle_id",
}
ENVELOPE = Envelope("test", "1", "2026-09-04T00:00:00Z")


# ── D-010: the target side exists ───────────────────────────────────────────────


def test_the_mediated_schema_loads_as_a_descriptor() -> None:
    """`D-010` — without this the matcher can only relate sources to each other."""
    assert isinstance(MEDIATED_SCHEMA, SourceDescriptor)
    assert {r.name for r in MEDIATED_SCHEMA.relations} == {
        "Vehicle",
        "Owner",
        "InsuranceCover",
        "Sighting",
        "Legal",
        "Adverse",
        "Enforcement",
    }
    assert MEDIATED_SCHEMA.shared_key.attribute == "vrn"
    assert MEDIATED_SCHEMA.shared_key.plate_format is PlateFormat.COMPACT_UPPER
    assert len(GLOBAL_ATTRIBUTES) > 40


def test_every_global_relation_carries_the_canonical_key() -> None:
    """`§7` — `vrn` is on all seven, and it is what every source's spelling maps into."""
    for relation in MEDIATED_SCHEMA.relations:
        assert "vrn" in relation.attribute_names, relation.name
    assert set(MEDIATED_SCHEMA.shared_key.relations) == {
        r.name for r in MEDIATED_SCHEMA.relations
    }


def test_the_global_schema_stores_no_verdict() -> None:
    """`§7` — a verdict is a computation, never a column. A stored one goes stale silently."""
    names = {attribute for _relation, attribute in GLOBAL_ATTRIBUTES}
    for forbidden in ("verdict", "is_insured", "insured", "uninsured", "suspicion"):
        assert forbidden not in names


def test_insurance_cover_is_one_row_per_policy() -> None:
    """`§7` — collapsing to one per vehicle hides the overlapping-policy conflict (`§13`)."""
    cover = MEDIATED_SCHEMA.relation("InsuranceCover")
    assert cover.primary_key == ("policy_no",)
    assert "vrn" in cover.attribute_names
    vrn = next(a for a in cover.attributes if a.name == "vrn")
    assert vrn.is_key is False, "keying on vrn would permit only one policy per vehicle"


def test_the_global_schema_is_not_a_dispatchable_source() -> None:
    """It has no wrapper and no store. Nothing may route a query to it."""
    from pathlib import Path

    from mediator.catalog import load_registrations

    app_root = Path(__file__).resolve().parents[2]
    assert GLOBAL_ID not in {r.source_id for r in load_registrations(app_root)}
    assert MEDIATED_SCHEMA.serves_candidates is False


@pytest.mark.parametrize("wire_format", (WireFormat.JSON, WireFormat.XML, WireFormat.CSV))
def test_the_mediated_schema_is_the_same_shape_as_a_source(
    wire_format: WireFormat,
) -> None:
    """`§8.1` — "expressed in the same descriptor shape". Provable by serializing it."""
    from mediator.wire import parse_descriptor

    text = SERIALIZERS[wire_format].render(ENVELOPE, MEDIATED_SCHEMA)
    assert parse_descriptor(text, wire_format) == MEDIATED_SCHEMA


# ── C§4.6: tokenization and the thesaurus ───────────────────────────────────────


def test_tokenization_splits_on_separators_case_and_digits() -> None:
    assert tokenize("registration_mark") == ("registration", "mark")
    assert tokenize("veh_reg_num") == ("veh", "reg", "num")
    assert tokenize("ocrConfidence") == ("ocr", "confidence")
    assert tokenize("address_line1") == ("address", "line", "1")


def test_four_of_the_five_shared_keys_reduce_to_registration_and_number() -> None:
    """`D-027` — four, and the criterion was corrected from five for a measured reason."""
    reduced = {
        source: {"registration", "number"} <= token_set(attribute)
        for source, attribute in SHARED_KEYS.items()
    }
    assert reduced == {
        "anpr": True,
        "insurance": True,
        "rto": True,
        "theft": True,
        "morth": False,
    }


def test_forcing_the_fifth_would_damage_three_unrelated_columns() -> None:
    """The measurement behind `D-027`, kept so the decision cannot be quietly reversed.

    `id` is a conditional stop token (`C§4.6` step 3). Expanding it to `number` instead
    would give every identifier column in the federation linguistic similarity with
    `Vehicle.vrn` — the false-friend inflation `H13` exists to test against.
    """
    assert "id" in CONDITIONAL_STOP
    for identifier in ("camera_id", "read_id", "owner_id"):
        assert "number" not in token_set(identifier), (
            f"{identifier} gained 'number' — every identifier column now resembles vrn"
        )
    assert token_set("vehicle_id") == {"vehicle"}


def test_the_acronyms_h5_names_are_expanded() -> None:
    """`H5` — `puc` against `pollution_under_control` is zero on edit distance."""
    for acronym in ("puc", "rto", "fir", "hp", "irdai"):
        assert acronym in ACRONYMS
    assert {"pollution", "under", "control"} <= expand(["puc"])
    assert "hypothecation" in expand(["hp"])
    assert {"first", "information", "report"} <= expand(["fir"])


def test_a_bare_id_does_not_reduce_to_nothing() -> None:
    """`C§4.6` step 3 — an empty token set is equally similar to everything."""
    assert token_set("id")
    assert token_set("code")


def test_the_relation_name_is_context_not_noise() -> None:
    """`C§4.4` — a policy date and a sighting timestamp differ by their relation."""
    assert "policy" in qualified_token_set("policy", "start_dt")
    assert "policy" not in qualified_token_set("plate_reads", "captured_at")


# ── C§4.6 step 5: blocking ──────────────────────────────────────────────────────


def test_blocking_cuts_the_pair_count_by_more_than_half() -> None:
    """`SETU-0020` acceptance: at least half against the naive product."""
    blocking = candidate_pairs(FIVE)
    assert blocking.naive_count > 4000
    assert blocking.reduction >= 0.5, blocking.describe()


TRUE_CORRESPONDENCES = tuple(
    (p.source_id, p.source_relation, p.source_attribute, p.global_relation, p.global_attribute)
    for p in MATCHES
)


def test_blocking_loses_no_true_correspondence() -> None:
    """The failure that matters: a blocked pair never reaches the review queue.

    Recall lost here is invisible — it looks like a scoring problem for as long as
    anyone cares to look — so every match in the gold set is asserted to survive.
    """
    kept = {
        (p.source_id, p.source_relation, p.source_attribute, p.global_relation, p.global_attribute)
        for p in candidate_pairs(FIVE).pairs
    }
    lost = [pair for pair in TRUE_CORRESPONDENCES if pair not in kept]
    assert not lost, f"blocking dropped {len(lost)} true correspondence(s): {lost[:3]}"


def test_the_stricter_keyword_only_block_would_lose_real_pairs() -> None:
    """Why the date signal exists, pinned so a "simplification" fails loudly.

    Keyword-only blocking drops `start_dt -> valid_from`, `end_dt -> valid_to` and
    `recovery_status -> resolution`: three true correspondences, none of which shares a
    single token with its target.
    """
    kept = {
        (p.source_id, p.source_relation, p.source_attribute, p.global_relation, p.global_attribute)
        for p in keyword_blocked(FIVE).pairs
    }
    assert ("insurance", "policy", "start_dt", "InsuranceCover", "valid_from") not in kept
    assert ("insurance", "policy", "end_dt", "InsuranceCover", "valid_to") not in kept


def test_type_compatibility_is_permissive_where_the_project_needs_it() -> None:
    """`H3` and `H9` — a strict type test would block the two designed-in conflicts."""
    assert type_compatible(AttributeType.STRING, AttributeType.DATE), "H3: VARCHAR dates"
    assert type_compatible(AttributeType.STRING, AttributeType.FLOAT), "H9: untyped CSV"
    assert type_compatible(AttributeType.DATE, AttributeType.TIMESTAMP)
    assert not type_compatible(AttributeType.BOOLEAN, AttributeType.DATE)


def test_all_five_shared_keys_survive_blocking_to_the_global_key() -> None:
    """The federation's central correspondence group has to be reachable at all."""
    kept = {
        (p.source_id, p.source_attribute)
        for p in candidate_pairs(FIVE).pairs
        if p.global_relation == "Vehicle" and p.global_attribute == "vrn"
    }
    for source, attribute in SHARED_KEYS.items():
        assert (source, attribute) in kept, f"{source}.{attribute} was blocked out"


# ── the gold set ────────────────────────────────────────────────────────────────


def test_the_gold_set_has_sixty_labelled_pairs() -> None:
    """`§8.3` publishes precision and recall against sixty pairs."""
    assert len(GOLD_SET) == 60
    assert len(MATCHES) + len(NON_MATCHES) == 60
    keys = [p.key for p in GOLD_SET]
    assert len(set(keys)) == 60, "a duplicated pair would be counted twice"


def test_every_h13_false_friend_is_labelled_a_non_match() -> None:
    """`H13` exists so the matcher can be shown saying no. Six pairings of three columns."""
    assert len(FALSE_FRIENDS) == 6
    assert all(not pair.is_match for pair in FALSE_FRIENDS)
    involved = {(p.source_id, p.source_attribute) for p in FALSE_FRIENDS}
    assert ("insurance", "pol_status") in involved
    assert ("theft", "recovery_status") in involved
    assert ("morth", "status") in involved


def test_the_three_status_columns_each_have_a_true_target_too() -> None:
    """Each is a real correspondence to *something* — they are false friends of each
    other, not of everything. A gold set that only said no would be measuring nothing."""
    true_targets = {
        (p.source_id, p.source_attribute): (p.global_relation, p.global_attribute)
        for p in MATCHES
    }
    assert true_targets[("insurance", "pol_status")] == ("InsuranceCover", "cover_status")
    assert true_targets[("theft", "recovery_status")] == ("Adverse", "resolution")
    assert true_targets[("morth", "status")] == ("Enforcement", "case_status")


def test_the_gold_set_names_only_attributes_that_exist() -> None:
    """A pair naming a column nobody has would score as a miss forever."""
    source_attributes = {
        (d.source_id, r.name, a.name)
        for d in FIVE
        for r in d.relations
        for a in r.attributes
    }
    global_attributes = set(GLOBAL_ATTRIBUTES)
    for pair in GOLD_SET:
        assert (
            pair.source_id,
            pair.source_relation,
            pair.source_attribute,
        ) in source_attributes, pair.describe()
        assert (pair.global_relation, pair.global_attribute) in global_attributes, (
            pair.describe()
        )


def test_the_gold_set_is_hard_in_both_directions() -> None:
    """A set of obvious pairs reports a number that means nothing."""
    assert len(NON_MATCHES) >= 15, "too few negatives to measure precision"
    assert len(MATCHES) >= 35, "too few positives to measure recall"
    # Pairs with identical names on both sides are the easy ones; they must not dominate.
    identical = [p for p in MATCHES if p.source_attribute == p.global_attribute]
    assert len(identical) < len(MATCHES) / 2, (
        f"{len(identical)} of {len(MATCHES)} matches have identical names on both sides"
    )


def test_the_gold_set_includes_matches_lsim_cannot_carry_alone() -> None:
    """The pairs the linguistic signal cannot decide, which is what `Isim` and `Ssim`
    are measured on. A gold set without them tests only `Lsim`.

    `morth.vehicle_id -> Vehicle.vrn` is the named case (`D-027`). It is not *invisible*
    to `Lsim` — it shares the token `vehicle` — but it shares neither `registration` nor
    `number`, which is what separates a registration column from any other identifier,
    so `Lsim` alone cannot tell it from `camera_id`.
    """
    vehicle_id = next(
        p for p in MATCHES if (p.source_id, p.source_attribute) == ("morth", "vehicle_id")
    )
    assert (p := vehicle_id).global_attribute == "vrn"
    assert not ({"registration", "number"} & token_set(p.source_attribute)), (
        "D-027: vehicle_id must not carry the distinguishing tokens"
    )
    assert {"registration", "number"} <= token_set("vrn")

    # And the pairs with no attribute-name overlap at all. Named rather than counted:
    # a threshold would be satisfied by any three pairs, and these two are the ones
    # that exist because `insurance` keeps its dates in VARCHAR (`H3`).
    silent = {
        (p.source_attribute, p.global_attribute)
        for p in MATCHES
        if not (token_set(p.source_attribute) & token_set(p.global_attribute))
    }
    assert ("start_dt", "valid_from") in silent
    assert ("end_dt", "valid_to") in silent


def test_half_a_name_is_not_a_correspondence() -> None:
    """`H4`, `§9.7` — the derived mapping concatenates two fields; neither half is it."""
    halves = [
        p
        for p in NON_MATCHES
        if p.source_attribute.startswith("reported_by_")
        and p.global_attribute == "owner_name"
    ]
    assert len(halves) == 2


# ── every payload round-trips, in every format ──────────────────────────────────


def test_a_profile_round_trips_in_json_and_xml() -> None:
    """The bug this catches: `length_histogram` is keyed by integers, and `<5>` is not a
    legal XML element name — so every `/profile` response was malformed XML until
    something parsed one. `SETU-0018`'s round-trip test covered descriptors only."""
    profile = SourceProfile.model_validate_json(

            '{"source_id":"x","schema_version":"1","generated_at":"2026-09-04T00:00:00Z",'
            '"attributes":[{"relation":"r","attribute":"a","row_count":5,"null_count":1,'
            '"distinct_count":4,"min_value":"AA","max_value":"ZZ",'
            '"length_histogram":{"5":3,"6":1},'
            '"alphabet":{"digits":0.0,"letters_upper":1.0,"letters_lower":0.0,'
            '"whitespace":0.0,"other":0.0},"sample_values":["AA","ZZ"]}]}'

    )
    for wire_format in (WireFormat.JSON, WireFormat.XML):
        text = SERIALIZERS[wire_format].render(ENVELOPE, profile)
        parsed = SourceProfile.model_validate(payload_of(text, wire_format))
        assert parsed == profile, wire_format

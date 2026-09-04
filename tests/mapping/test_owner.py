"""Bidirectional Owner mapping (`SETU-0026`, `§9.7`, `C§5.4`, `H4`)."""

from __future__ import annotations

from mapping.owner import FORWARD_RULE_ID, OWNER_MAP, REVERSE_RULE_ID, owner_forward_rule_id
from mapping.views import OWNER


def test_forward_is_identity_from_rto_one_column() -> None:
    assert OWNER_MAP.forward("Asha Devi") == "Asha Devi"
    assert owner_forward_rule_id() == FORWARD_RULE_ID
    rule = next(item for item in OWNER.rules if item.rule_id == FORWARD_RULE_ID)
    assert rule.source == "rto"
    assert rule.source_relation == "owner"
    assert rule.source_attribute == "owner_full_name"
    assert rule.target_attribute == "owner_name"
    assert rule.transform.describe() == "identity"


def test_reverse_splits_for_the_morth_write_path() -> None:
    written = OWNER_MAP.reverse("Asha Devi")
    assert written == {
        "reported_by_first_name": "Asha",
        "reported_by_last_name": "Devi",
    }
    assert REVERSE_RULE_ID == "MR-049"
    # concat then split then concat is the C§5.4 round trip
    assert OWNER_MAP.concat_morth("Asha", "Devi") == "Asha Devi"
    assert OWNER_MAP.forward(OWNER_MAP.concat_morth("Asha", "Devi")) == "Asha Devi"
    round_trip = OWNER_MAP.reverse(OWNER_MAP.forward("Asha Devi"))
    assert OWNER_MAP.concat_morth(
        round_trip["reported_by_first_name"],
        round_trip["reported_by_last_name"],
    ) == "Asha Devi"


def test_a_single_token_does_not_invent_a_surname() -> None:
    written = OWNER_MAP.reverse("Nirmala")
    assert written["reported_by_first_name"] == "Nirmala"
    assert written["reported_by_last_name"] == ""

"""`§9.2` lossy-mediation table as a test (`SETU-0026`, `D-004`, `C§5.2.1`, `F32`).

The assertion would fail if a source spanning several global relations lost the
key in a split. That is the decision's stated trigger, not a comment on it.
"""

from __future__ import annotations

from dataclasses import replace

from mapping.lossy import assert_not_lossy, lossy_table
from mapping.views import GAV_VIEWS, OWNER
from wrappers.anpr import DESCRIPTOR as ANPR
from wrappers.insurance import DESCRIPTOR as INSURANCE
from wrappers.morth import DESCRIPTOR as MORTH
from wrappers.rto import DESCRIPTOR as RTO
from wrappers.theft import DESCRIPTOR as THEFT

FIVE = (ANPR, INSURANCE, RTO, THEFT, MORTH)


def test_section_92_table_no_source_is_lossy() -> None:
    rows = assert_not_lossy(FIVE)
    by_id = {row.source_id: row for row in rows}
    assert by_id["anpr"].spans_several is False
    assert by_id["anpr"].global_relations == ("Sighting",)
    assert by_id["insurance"].spans_several is False
    assert by_id["insurance"].global_relations == ("InsuranceCover",)
    assert by_id["theft"].spans_several is False
    assert by_id["theft"].global_relations == ("Adverse",)
    assert by_id["morth"].spans_several is False
    assert by_id["morth"].global_relations == ("Enforcement",)
    rto = by_id["rto"]
    assert rto.spans_several is True
    assert set(rto.global_relations) == {"Vehicle", "Owner", "Legal"}
    assert rto.carries_key_in_each is True
    assert rto.lossy is False
    assert all(row.lossy is False for row in rows)


def test_would_fail_if_rto_owner_lost_the_join_to_the_key() -> None:
    """F32's shape: a split that cannot reconstruct vrn. Owner without registration."""
    stripped = replace(
        OWNER,
        fetches=tuple(fetch for fetch in OWNER.fetches if fetch.relation != "registration"),
        rules=tuple(replace(rule, join_path=()) for rule in OWNER.rules),
    )
    broken = tuple(stripped if view.relation == "Owner" else view for view in GAV_VIEWS)
    rows = {row.source_id: row for row in lossy_table(FIVE, broken)}
    assert rows["rto"].spans_several is True
    assert rows["rto"].carries_key_in_each is False
    assert rows["rto"].lossy is True
    try:
        assert_not_lossy(FIVE, broken)
    except AssertionError as exc:
        assert "lossy mediation" in str(exc)
        assert "rto" in str(exc)
    else:
        raise AssertionError("expected the stripped Owner view to be lossy")


def test_rto_owner_relation_does_not_itself_carry_the_shared_key() -> None:
    """The join, not the table, is what answers F32 — pin that so a tidy 'fix' is caught."""
    assert "owner" not in RTO.shared_key.relations
    assert "registration" in RTO.shared_key.relations
    assert "fitness" in RTO.shared_key.relations
    assert "hypothecation" in RTO.shared_key.relations
    assert RTO.shared_key.attribute not in RTO.relation("owner").attribute_names

"""Reading the three wire formats back (`SETU-0018`, `D-003`, `D-026`, `§16.3`).

The guard this file exists to be: **every payload a wrapper can serialize, the mediator
can parse back, in every format.** `SETU-0012`'s CSV descriptor passed its own tests and
was unusable — it dropped `plate_format`, the value `§10.2` inverts predicates through, so
the one source speaking CSV was the one the planner could not plan against. Nothing caught
it until something had to read a descriptor rather than serve one.

A round-trip test is what makes that class of defect impossible to repeat.
"""

from __future__ import annotations

import pytest

from common.query import QueryResponse
from common.vocabulary import PlateFormat, WireFormat
from mediator.wire import WireError, parse_descriptor, parse_query, payload_of
from wrappers.anpr import DESCRIPTOR as ANPR
from wrappers.insurance import DESCRIPTOR as INSURANCE
from wrappers.morth import DESCRIPTOR as MORTH
from wrappers.rto import DESCRIPTOR as RTO
from wrappers.serialize import SERIALIZERS, Envelope
from wrappers.theft import DESCRIPTOR as THEFT

ALL_FORMATS = (WireFormat.JSON, WireFormat.XML, WireFormat.CSV)
FIVE = (ANPR, INSURANCE, RTO, THEFT, MORTH)
ENVELOPE = Envelope("test", "1", "2026-09-04T00:00:00Z")


@pytest.mark.parametrize("descriptor", FIVE, ids=lambda d: d.source_id)
@pytest.mark.parametrize("wire_format", ALL_FORMATS)
def test_every_descriptor_round_trips_in_every_format(
    descriptor: object, wire_format: WireFormat
) -> None:
    text = SERIALIZERS[wire_format].render(ENVELOPE, descriptor)  # type: ignore[arg-type]
    assert parse_descriptor(text, wire_format) == descriptor


def test_the_csv_descriptor_keeps_the_plate_format(
) -> None:
    """`D-026` — the specific field whose loss made `theft` unplannable."""
    text = SERIALIZERS[WireFormat.CSV].render(ENVELOPE, THEFT)
    parsed = parse_descriptor(text, WireFormat.CSV)
    assert parsed.shared_key.plate_format is PlateFormat.COMPACT_LOWER
    assert parsed.shared_key.attribute == "veh_reg_num"
    assert parsed.shared_key.relations == THEFT.shared_key.relations
    assert parsed.engine is THEFT.engine
    assert parsed.serves_candidates is False


def test_the_csv_descriptor_keeps_the_document_projection() -> None:
    """`H8` — `morth`'s nested paths must survive a flat format, or `§9` cannot see `H4`."""
    parsed = parse_descriptor(SERIALIZERS[WireFormat.CSV].render(ENVELOPE, MORTH), WireFormat.CSV)
    cases = parsed.relation("enforcement_case")
    first = next(a for a in cases.attributes if a.name == "reported_by_first_name")
    assert first.document_path == "reported_by.first_name"
    assert cases.document_path == "enforcement_case"


@pytest.mark.parametrize("wire_format", ALL_FORMATS)
def test_a_query_response_round_trips(wire_format: WireFormat) -> None:
    response = QueryResponse(
        relation="policy",
        rows=(
            {"policy_no": "P1", "premium_inr": "1500.00", "pol_status": "A"},
            {"policy_no": "P2", "premium_inr": "900.50", "pol_status": "L"},
        ),
        matched_row_count=2,
    )
    text = SERIALIZERS[wire_format].render(ENVELOPE, response)
    parsed = parse_query(text, wire_format, relation="policy")
    assert parsed.relation == "policy"
    assert len(parsed.rows) == 2
    assert parsed.rows[0]["policy_no"] == "P1"


@pytest.mark.parametrize("wire_format", ALL_FORMATS)
def test_an_empty_query_response_round_trips(wire_format: WireFormat) -> None:
    """`<rows />` is answered-empty, not PROTOCOL (`§14.2`)."""
    response = QueryResponse(
        relation="policy",
        rows=(),
        matched_row_count=0,
        truncated=False,
    )
    text = SERIALIZERS[wire_format].render(ENVELOPE, response)
    parsed = parse_query(text, wire_format, relation="policy")
    assert parsed.relation == "policy"
    assert parsed.rows == ()
    assert parsed.matched_row_count == 0
    assert parsed.truncated is False


def test_csv_values_stay_strings_and_are_not_guessed_at() -> None:
    """`H9` — `§11.4` coerces against the descriptor, not against what the wire looked like."""
    response = QueryResponse(
        relation="scrappage",
        rows=({"cert_no": "C1", "hulk_weight_kg": 902.2, "paid": True},),
        matched_row_count=1,
    )
    text = SERIALIZERS[WireFormat.CSV].render(ENVELOPE, response)
    parsed = parse_query(text, WireFormat.CSV, relation="scrappage")
    row = parsed.rows[0]
    assert row["hulk_weight_kg"] == "902.2"
    assert isinstance(row["hulk_weight_kg"], str)
    assert row["paid"] == "true"


def test_xml_distinguishes_a_null_from_an_empty_string() -> None:
    """Without the attribute, a missing value arrives as a value."""
    response = QueryResponse(
        relation="claim",
        rows=({"claim_id": "C1", "claim_status": None, "note": ""},),
        matched_row_count=1,
    )
    text = SERIALIZERS[WireFormat.XML].render(ENVELOPE, response)
    row = parse_query(text, WireFormat.XML, relation="claim").rows[0]
    assert row["claim_status"] is None
    assert row["note"] == ""


@pytest.mark.parametrize("wire_format", (WireFormat.JSON, WireFormat.XML))
def test_an_unreadable_body_raises_rather_than_reading_as_empty(
    wire_format: WireFormat,
) -> None:
    """`§14.2`, `common.result` — a body nobody understood is PROTOCOL, never nothing."""
    for junk in ("", "not a document", "{", "<response>"):
        with pytest.raises(WireError):
            parse_descriptor(junk, wire_format)


def test_a_body_with_no_payload_is_an_error_not_an_empty_payload() -> None:
    with pytest.raises(WireError, match="payload"):
        payload_of('{"source_id": "anpr"}', WireFormat.JSON)
    with pytest.raises(WireError, match="payload"):
        payload_of("<response/>", WireFormat.XML)


def test_a_csv_descriptor_missing_a_column_says_which() -> None:
    with pytest.raises(WireError, match="shared_key_format"):
        parse_descriptor("source_id,relation,attribute\nanpr,r,a\n", WireFormat.CSV)


def test_an_empty_csv_descriptor_is_an_error() -> None:
    with pytest.raises(WireError):
        parse_descriptor("", WireFormat.CSV)

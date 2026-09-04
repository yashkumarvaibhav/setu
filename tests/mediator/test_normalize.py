"""Value normalization (`SETU-0031`, `§11`, `C§7.1` step 2, `C§4.3`).

Five claims, each against a case that would otherwise pass review:

* five source spellings of a named fixture plate become one `vrn`, and the
  function is total and idempotent;
* four date formats parse from the wrapper descriptor, never by guessing, and
  changing the declared format changes the result;
* an unmapped status is an error naming the source and the value, not a
  pass-through;
* a failed coercion is a typed null with a reason, not a silent `None`;
* `canon_vrn` does not repair OCR damage, and a source that did not answer is
  still a source that did not answer after normalization (`§14.2`).
"""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from common.descriptor import AttributeDescriptor, SourceDescriptor
from common.query import QueryResponse
from common.result import Answered, AnsweredEmpty, FailureReason, NoResponse
from common.vocabulary import AttributeType, DateFormat
from mapping.transforms import canon_vrn as mapping_canon_vrn
from mapping.transforms import parse_date as mapping_parse_date
from mapping.vocabs import VOCAB_VERSION
from mediator.normalize import (
    NormalizedValue,
    TypedNull,
    UnmappedValue,
    UnmappedValueError,
    canon_vrn,
    map_status,
    normalize_cell,
    normalize_result,
    parse_date,
)
from sources.generator.catalog import (
    FIXTURE_CLEAN_INSURED,
    FIXTURE_OCR_CORRUPTED,
    FIXTURE_STOLEN_RECOVERED,
)
from sources.generator.plates import Plate
from wrappers.anpr import DESCRIPTOR as ANPR
from wrappers.insurance import DESCRIPTOR as INSURANCE
from wrappers.morth import DESCRIPTOR as MORTH
from wrappers.rto import DESCRIPTOR as RTO
from wrappers.theft import DESCRIPTOR as THEFT

APP = Path(__file__).resolve().parents[2]
AT = datetime(2026, 9, 3, tzinfo=UTC)


def _attr(descriptor: SourceDescriptor, relation: str, name: str) -> AttributeDescriptor:
    for attribute in descriptor.relation(relation).attributes:
        if attribute.name == name:
            return attribute
    raise AssertionError(f"{relation}.{name} is not declared")


def _cell(
    descriptor: SourceDescriptor, relation: str, name: str, value: object
) -> NormalizedValue:
    return normalize_cell(
        value, descriptor=descriptor, relation=relation, attribute=name
    )


# ── §11.1 canon_vrn ─────────────────────────────────────────────────────────────


class TestCanonVrn:
    def test_five_source_spellings_of_clean_insured_are_one_vrn(self) -> None:
        """H2. Named fixture, five spellings — not a count of rows."""
        plate = Plate(FIXTURE_CLEAN_INSURED)
        mixed = f"{plate.state} {plate.rto}-{plate.series}{plate.number}"
        spellings = (
            plate.spaced,
            plate.hyphenated,
            plate.compact,
            plate.lower,
            mixed,
        )
        assert len(set(spellings)) == 5
        for spelling in spellings:
            assert canon_vrn(spelling) == FIXTURE_CLEAN_INSURED

    def test_is_total_and_idempotent(self) -> None:
        samples: tuple[object, ...] = (
            "",
            " ",
            "*",
            "DL 8C AB 1234",
            "dl-8c-ab-1234",
            FIXTURE_CLEAN_INSURED,
            FIXTURE_OCR_CORRUPTED,
            "a.b_c/d",
            8,
        )
        for raw in samples:
            out = canon_vrn(raw)
            assert isinstance(out, str)
            assert canon_vrn(out) == out
            assert out == out.upper()
            assert all(ch.isalnum() for ch in out)

    def test_ocr_damage_is_left_damaged(self) -> None:
        """`D-005`: OCR is `§12`. A formatter that 'fixed' I/1 would change identity."""
        assert canon_vrn(FIXTURE_OCR_CORRUPTED) == FIXTURE_OCR_CORRUPTED
        assert canon_vrn("DL8CA81234") == "DL8CA81234"
        assert canon_vrn("DL 8C AB I234") == "DL8CABI234"
        assert "1" not in canon_vrn("DL 8C AB I234")

    def test_mapping_compiler_delegates_to_the_production_function(self) -> None:
        assert mapping_canon_vrn("dl 8c-ab1234") == canon_vrn("dl 8c-ab1234") == "DL8CAB1234"

    def test_shared_key_cell_records_canon_vrn_in_the_chain(self) -> None:
        plate = Plate(FIXTURE_CLEAN_INSURED)
        cell = _cell(THEFT, "theft_report", "veh_reg_num", plate.lower)
        assert cell.value == FIXTURE_CLEAN_INSURED
        assert cell.chain[0].op == "canon_vrn"
        assert cell.raw == plate.lower


# ── §11.2 dates ─────────────────────────────────────────────────────────────────


class TestDates:
    def test_four_h3_formats_normalize_to_the_same_iso_day(self) -> None:
        expected = date(2026, 9, 3)
        assert parse_date("2026-09-03", DateFormat.ISO_DATE) == expected
        assert parse_date("03-09-2026", DateFormat.DMY_DASH) == expected
        assert parse_date("2026/09/03", DateFormat.YMD_SLASH) == expected
        assert parse_date("03/09/2026", DateFormat.DMY_SLASH) == expected

    def test_dmy_dash_does_not_guess_month_and_day(self) -> None:
        """`03-09-2026` and `09-03-2026` are both valid and mean different days."""
        assert parse_date("03-09-2026", DateFormat.DMY_DASH) == date(2026, 9, 3)
        assert parse_date("09-03-2026", DateFormat.DMY_DASH) == date(2026, 3, 9)

    def test_formats_are_read_from_the_wrapper_descriptor(self) -> None:
        start = _attr(INSURANCE, "policy", "start_dt")
        assert start.date_format is DateFormat.DMY_DASH
        got = _cell(INSURANCE, "policy", "start_dt", "03-09-2026")
        assert got.value == date(2026, 9, 3)
        assert got.chain[0].op == "to_date"
        assert got.chain[0].detail == "DMY_DASH"
        assert got.chain[0].output == "2026-09-03"

        flipped = start.model_copy(update={"date_format": DateFormat.ISO_DATE})
        other = normalize_cell(
            "03-09-2026",
            descriptor=INSURANCE,
            relation="policy",
            attribute=flipped,
        )
        assert other.is_typed_null
        assert isinstance(other.value, TypedNull)

    def test_each_source_date_column_uses_its_own_declared_format(self) -> None:
        rto = _cell(RTO, "registration", "registered_on", "2026-09-03")
        theft = _cell(THEFT, "theft_report", "reported_on", "2026/09/03")
        morth = _cell(MORTH, "enforcement_case", "opened_on", "03/09/2026")
        anpr = _cell(ANPR, "plate_reads", "captured_at", "2026-09-03T08:15:00Z")
        assert rto.value == date(2026, 9, 3)
        assert theft.value == date(2026, 9, 3)
        assert morth.value == date(2026, 9, 3)
        assert anpr.value == datetime(2026, 9, 3, 8, 15, tzinfo=UTC)

    def test_mapping_to_date_delegates_and_still_refuses_to_guess(self) -> None:
        assert mapping_parse_date("03-09-2026", DateFormat.DMY_DASH) == date(2026, 9, 3)
        with pytest.raises(ValueError):
            mapping_parse_date("03-09-2026", DateFormat.YMD_SLASH)


# ── §11.3 vocabularies ──────────────────────────────────────────────────────────


class TestVocabularies:
    def test_three_h6_tables_map_their_own_tokens(self) -> None:
        assert map_status("insurance", "A") == "ACTIVE"
        assert map_status("insurance", "L") == "LAPSED"
        assert map_status("insurance", "C") == "CANCELLED"
        assert map_status("insurance", "X") == "EXPIRED"
        assert map_status("theft", "NOT_RECOVERED") == "OPEN"
        assert map_status("theft", "RECOVERED") == "CLOSED"
        assert map_status("theft", "PARTIAL") == "OPEN"
        assert map_status("morth", "OPEN") == "OPEN"
        assert map_status("morth", "UNDER_REVIEW") == "OPEN"
        assert map_status("morth", "CLOSED") == "CLOSED"

    def test_stolen_recovered_fixture_maps_to_closed(self) -> None:
        """FIXTURE_STOLEN_RECOVERED is stored as RECOVERED; §11.3 maps that to CLOSED."""
        assert FIXTURE_STOLEN_RECOVERED.startswith("ZZ")
        assert map_status("theft", "RECOVERED") == "CLOSED"

    def test_unmapped_status_is_an_error_naming_source_and_value(self) -> None:
        with pytest.raises(UnmappedValueError, match=r"unmapped insurance.*'Q'") as caught:
            map_status("insurance", "Q")
        assert caught.value.source_id == "insurance"
        assert caught.value.value == "Q"

    def test_h13_false_friends_are_not_interchangeable(self) -> None:
        with pytest.raises(UnmappedValueError):
            map_status("insurance", "OPEN")
        with pytest.raises(UnmappedValueError):
            map_status("theft", "A")
        with pytest.raises(UnmappedValueError):
            map_status("morth", "RECOVERED")

    def test_unmapped_cell_is_not_passed_through(self) -> None:
        cell = _cell(INSURANCE, "policy", "pol_status", "Q")
        assert cell.is_unmapped
        assert isinstance(cell.value, UnmappedValue)
        assert cell.value.raw == "Q"
        assert cell.value.table_version == VOCAB_VERSION
        assert cell.value != "Q"

    def test_mapped_status_records_the_lookup_in_the_chain(self) -> None:
        cell = _cell(INSURANCE, "policy", "pol_status", "A")
        assert cell.value == "ACTIVE"
        assert cell.chain[-1].op == "lookup"
        assert VOCAB_VERSION in cell.chain[-1].detail


# ── §11.4 types ─────────────────────────────────────────────────────────────────


class TestCoercion:
    def test_theft_csv_float_is_coerced_against_the_descriptor(self) -> None:
        cell = _cell(THEFT, "scrappage", "hulk_weight_kg", "412.5")
        assert cell.value == pytest.approx(412.5)
        assert isinstance(cell.value, float)
        assert cell.chain[0].op == "coerce"
        assert cell.chain[0].detail == "FLOAT"

    def test_failed_coercion_is_a_typed_null_with_a_reason(self) -> None:
        cell = _cell(THEFT, "scrappage", "hulk_weight_kg", "heavy")
        assert cell.is_typed_null
        assert isinstance(cell.value, TypedNull)
        assert cell.value.declared_type is AttributeType.FLOAT
        assert cell.value.raw == "heavy"
        assert "FLOAT" in cell.value.reason

    def test_typed_null_is_not_a_silent_none(self) -> None:
        failed = _cell(THEFT, "scrappage", "hulk_weight_kg", "heavy")
        absent = _cell(THEFT, "scrappage", "facility_name", "")
        assert failed.is_typed_null
        assert absent.value is None
        assert not absent.is_typed_null

    def test_insurance_decimal_text_becomes_decimal_not_float(self) -> None:
        cell = _cell(INSURANCE, "policy", "premium_inr", "1234.50")
        assert cell.value == Decimal("1234.50")
        assert isinstance(cell.value, Decimal)


# ── §14.2 tri-state preserved ───────────────────────────────────────────────────


class TestTriState:
    def test_no_response_is_not_normalized_into_an_empty_answer(self) -> None:
        silent = NoResponse(
            source_id="insurance",
            retrieved_at=AT,
            latency_ms=80.0,
            reason=FailureReason.TIMEOUT,
            detail="budget exhausted",
        )
        out = normalize_result(silent, INSURANCE)
        assert isinstance(out, NoResponse)
        assert out.reason is FailureReason.TIMEOUT
        assert not isinstance(out, Answered)
        assert not isinstance(out, AnsweredEmpty)

    def test_answered_empty_stays_answered_empty(self) -> None:
        empty = AnsweredEmpty(
            source_id="theft", retrieved_at=AT, latency_ms=5.0
        )
        out = normalize_result(empty, THEFT)
        assert isinstance(out, AnsweredEmpty)

    def test_answered_rows_are_normalized(self) -> None:
        plate = Plate(FIXTURE_CLEAN_INSURED)
        answered = Answered(
            source_id="theft",
            retrieved_at=AT,
            latency_ms=5.0,
            payload=QueryResponse(
                relation="theft_report",
                rows=({"veh_reg_num": plate.lower, "recovery_status": "RECOVERED"},),
                matched_row_count=1,
            ),
        )
        out = normalize_result(answered, THEFT)
        assert isinstance(out, Answered)
        row = out.payload[0]
        assert row["veh_reg_num"].value == FIXTURE_CLEAN_INSURED
        assert row["recovery_status"].value == "CLOSED"


# ── Owner check CLI ─────────────────────────────────────────────────────────────


class TestOwnerCheckCli:
    def test_mixed_spelling_prints_canonical_form(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "src.mediator.normalize", "dl 8c-ab1234"],
            cwd=APP,
            check=True,
            capture_output=True,
            text=True,
        )
        assert proc.stdout.strip() == "DL8CAB1234"

    def test_ocr_damaged_plate_prints_unchanged(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "src.mediator.normalize", "DL8CA81234"],
            cwd=APP,
            check=True,
            capture_output=True,
            text=True,
        )
        assert proc.stdout.strip() == "DL8CA81234"

    def test_unmapped_status_names_the_source_and_value(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "src.mediator.normalize", "--status", "insurance:Q"],
            cwd=APP,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 1
        assert "insurance" in proc.stderr
        assert "Q" in proc.stderr

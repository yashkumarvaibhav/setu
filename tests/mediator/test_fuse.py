"""Data fusion and conflict flags (`SETU-0033`, `§13`, `C§7.1` step 4, `C§8.1`).

Fusion may choose a value to display but never destroys the alternatives (`§3.3`,
`§13.3`). Assertions are against named `§6.2` fixtures, never a magic row count.

Load-bearing cases:

* overlapping active policies stay two rows; cover is contested;
* timeline anomaly keeps registration date and the earlier sighting;
* scrapped-on-road is HIGH and does not drop the sighting;
* a recovered theft reaches the output still marked recovered (`D-013`);
* precedence describes the vehicle, never insurance standing or adverse events;
* a source that did not answer is not a source that answered nothing (`§14.2`);
* `SOURCE_INTEGRITY_ERROR` uses neither conflicting value.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from common.descriptor import SourceDescriptor
from common.query import Cell, QueryResponse
from common.result import (
    Answered,
    AnsweredEmpty,
    FailureReason,
    NoResponse,
    Outcome,
    SourceResult,
)
from mediator.fuse import (
    ConflictClass,
    ConflictSeverity,
    FusionInput,
    PrecedenceRejected,
    ValueCandidate,
    apply_precedence,
    format_fusion_json,
    fuse,
    fusion_document,
)
from mediator.normalize import NormalizedRows, canon_vrn, normalize_result
from sources.generator import (
    ASOF,
    FIXTURE_CLEAN_INSURED,
    FIXTURE_NEVER_INSURED,
    FIXTURE_OVERLAPPING_POLICIES,
    FIXTURE_SCRAPPED_STILL_SIGHTED,
    FIXTURE_STOLEN_RECOVERED,
    FIXTURE_STOLEN_UNRECOVERED,
    generate_corpus,
)
from sources.generator.build import Corpus
from wrappers.anpr import DESCRIPTOR as ANPR
from wrappers.insurance import DESCRIPTOR as INSURANCE
from wrappers.morth import DESCRIPTOR as MORTH
from wrappers.rto import DESCRIPTOR as RTO
from wrappers.theft import DESCRIPTOR as THEFT

APP = Path(__file__).resolve().parents[2]
AT = datetime(2026, 9, 3, tzinfo=UTC)
DESCRIPTORS: dict[str, SourceDescriptor] = {
    "anpr": ANPR,
    "insurance": INSURANCE,
    "morth": MORTH,
    "rto": RTO,
    "theft": THEFT,
}

# Seeded SETU-0005 members that the generator does not promote to FIXTURE_* names.
# Each test also asserts the generating property, so a corpus change fails there.
SEEDED_TIMELINE_ANOMALY = "ZZ0AAA0020"
SEEDED_BODY_TYPE_MISMATCH = "ZZ0AAA0159"


def _flatten_case(row: Mapping[str, Any]) -> dict[str, Cell]:
    """Wrapper projection: nested `reported_by` becomes two columns (`H4`, `H8`)."""
    reported = row.get("reported_by")
    first = last = None
    if isinstance(reported, dict):
        first = reported.get("first_name")
        last = reported.get("last_name")
    opened = row.get("opened_on")
    return {
        "case_ref": _cell(row.get("case_ref")),
        "vehicle_id": _cell(row.get("vehicle_id")),
        "opened_on": _cell(opened),
        "category": _cell(row.get("category")),
        "severity": _cell(row.get("severity")),
        "status": _cell(row.get("status")),
        "reported_by_first_name": _cell(first),
        "reported_by_last_name": _cell(last),
    }


def _cell(value: object) -> Cell:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _answered(
    source_id: str,
    descriptor: SourceDescriptor,
    relation: str,
    rows: list[dict[str, Any]],
) -> SourceResult[NormalizedRows]:
    if not rows:
        return AnsweredEmpty(source_id=source_id, retrieved_at=AT, latency_ms=1.0)
    clean = tuple({key: _cell(value) for key, value in row.items()} for row in rows)
    payload = QueryResponse(
        relation=relation,
        rows=clean,
        matched_row_count=len(clean),
        truncated=False,
    )
    raw = Answered(
        source_id=source_id, retrieved_at=AT, latency_ms=1.0, payload=payload
    )
    out = normalize_result(raw, descriptor)
    assert isinstance(out, Answered)
    return out


def _silent(source_id: str) -> NoResponse:
    return NoResponse(
        source_id=source_id,
        retrieved_at=AT,
        latency_ms=80.0,
        reason=FailureReason.TIMEOUT,
        detail="budget exhausted",
    )


def _empty(source_id: str) -> AnsweredEmpty:
    return AnsweredEmpty(source_id=source_id, retrieved_at=AT, latency_ms=1.0)


def _plate_rows(corpus: Corpus, vrn: str) -> list[dict[str, Any]]:
    return [row for row in corpus.plate_reads if canon_vrn(row["plate_text"]) == vrn]


def _observed_for(corpus: Corpus, reads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ids = {row["read_id"] for row in reads}
    return [row for row in corpus.observed_vehicle if row["read_id"] in ids]


def _cameras_for(corpus: Corpus, reads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ids = {row["camera_id"] for row in reads}
    return [row for row in corpus.cameras if row["camera_id"] in ids]


def input_for(
    corpus: Corpus,
    vrn: str,
    *,
    overrides: Mapping[tuple[str, str], SourceResult[NormalizedRows]] | None = None,
) -> FusionInput:
    """Normalized per-source rows for one named vehicle. Overrides replace a key."""
    reads = _plate_rows(corpus, vrn)
    registrations = [
        row
        for row in corpus.registrations
        if canon_vrn(row["registration_mark"]) == vrn
    ]
    owner_ids = {row["owner_id"] for row in registrations}
    owners = [row for row in corpus.owners if row["owner_id"] in owner_ids]
    policies = [
        row for row in corpus.policies if canon_vrn(row["vehicle_regn"]) == vrn
    ]
    insurer_codes = {row["insurer_code"] for row in policies}
    insurers = [row for row in corpus.insurers if row["insurer_code"] in insurer_codes]
    thefts = [
        row for row in corpus.theft_reports if canon_vrn(row["veh_reg_num"]) == vrn
    ]
    scraps = [row for row in corpus.scrappage if canon_vrn(row["veh_reg_num"]) == vrn]
    cases = [
        _flatten_case(row)
        for row in corpus.enforcement_cases
        if canon_vrn(row["vehicle_id"]) == vrn
    ]

    results: dict[tuple[str, str], SourceResult[NormalizedRows]] = {
        ("rto", "registration"): _answered("rto", RTO, "registration", registrations),
        ("rto", "owner"): _answered("rto", RTO, "owner", owners),
        ("insurance", "policy"): _answered("insurance", INSURANCE, "policy", policies),
        ("insurance", "insurer"): _answered("insurance", INSURANCE, "insurer", insurers),
        ("anpr", "plate_reads"): _answered("anpr", ANPR, "plate_reads", reads),
        ("anpr", "observed_vehicle"): _answered(
            "anpr", ANPR, "observed_vehicle", _observed_for(corpus, reads)
        ),
        ("anpr", "cameras"): _answered("anpr", ANPR, "cameras", _cameras_for(corpus, reads)),
        ("theft", "theft_report"): _answered("theft", THEFT, "theft_report", thefts),
        ("theft", "scrappage"): _answered("theft", THEFT, "scrappage", scraps),
        ("morth", "enforcement_case"): _answered(
            "morth", MORTH, "enforcement_case", cases
        ),
    }
    if overrides:
        results.update(overrides)
    return FusionInput(
        vrn=vrn,
        asof=ASOF,
        results=results,
        descriptors=DESCRIPTORS,
    )


@pytest.fixture(scope="module")
def corpus() -> Corpus:
    return generate_corpus()


def _kinds(record: object) -> set[ConflictClass]:
    return {flag.kind for flag in record.conflicts}  # type: ignore[attr-defined]


# ── overlapping policies (`§13.1`) ─────────────────────────────────────────────


class TestOverlappingPolicies:
    def test_named_fixture_lists_both_policies_and_contests_cover(
        self, corpus: Corpus
    ) -> None:
        record = fuse(input_for(corpus, FIXTURE_OVERLAPPING_POLICIES))
        numbers = {policy.policy_no for policy in record.policies}
        assert numbers == {"SYNCO20260000346", "QORIN20260000347"}
        assert all(policy.cover_status == "ACTIVE" for policy in record.policies)
        assert record.cover.contested
        assert record.cover.value == "ACTIVE"
        sources = {candidate.source_id for candidate in record.cover.candidates}
        assert sources == {"insurance"}
        assert len(record.cover.candidates) == 2
        assert ConflictClass.OVERLAPPING_POLICIES in _kinds(record)
        # Latest valid_to determines cover for §14, but both rows remain.
        by_no = {policy.policy_no: policy for policy in record.policies}
        assert by_no["QORIN20260000347"].valid_to == date(2027, 6, 30)
        assert by_no["SYNCO20260000346"].valid_to == date(2026, 12, 2)
        assert record.cover.record_id == "QORIN20260000347"

    def test_every_overlapping_cohort_vehicle_keeps_both_policies(
        self, corpus: Corpus
    ) -> None:
        plates = corpus.fixtures["cohorts"]["overlapping_policies"]
        assert FIXTURE_OVERLAPPING_POLICIES in plates
        for vrn in plates:
            record = fuse(input_for(corpus, vrn))
            assert {policy.source_id for policy in record.policies} == {"insurance"}
            assert len({policy.policy_no for policy in record.policies}) == 2
            assert record.cover.contested
            assert ConflictClass.OVERLAPPING_POLICIES in _kinds(record)

    def test_clean_insured_is_not_overlapping(self, corpus: Corpus) -> None:
        record = fuse(input_for(corpus, FIXTURE_CLEAN_INSURED))
        assert any(policy.cover_status == "ACTIVE" for policy in record.policies)
        assert not record.cover.contested
        assert record.cover.value == "ACTIVE"
        assert ConflictClass.OVERLAPPING_POLICIES not in _kinds(record)


# ── timeline anomaly ───────────────────────────────────────────────────────────


class TestTimelineAnomaly:
    def test_seeded_vehicle_keeps_both_dates(self, corpus: Corpus) -> None:
        vrn = SEEDED_TIMELINE_ANOMALY
        registration = next(
            row
            for row in corpus.registrations
            if canon_vrn(row["registration_mark"]) == vrn
        )
        reads = _plate_rows(corpus, vrn)
        first = min(row["captured_at"] for row in reads)
        registered = date.fromisoformat(str(registration["registered_on"]))
        first_day = datetime.fromisoformat(first.replace("Z", "+00:00")).date()
        assert registered > first_day

        record = fuse(input_for(corpus, vrn))
        assert ConflictClass.TIMELINE_ANOMALY in _kinds(record)
        assert record.vehicle["registered_on"].value == registered
        seen = [sighting.seen_at for sighting in record.sightings]
        assert min(seen).date() == first_day
        assert record.vehicle["registered_on"].value is not None
        assert record.sightings


# ── scrapped on road ───────────────────────────────────────────────────────────


class TestScrappedOnRoad:
    def test_named_fixture_is_high_and_keeps_the_sighting(self, corpus: Corpus) -> None:
        record = fuse(input_for(corpus, FIXTURE_SCRAPPED_STILL_SIGHTED))
        flag = next(
            item for item in record.conflicts if item.kind is ConflictClass.SCRAPPED_ON_ROAD
        )
        assert flag.severity is ConflictSeverity.HIGH
        scraps = [row for row in record.adverse if row.kind == "SCRAPPAGE"]
        assert scraps
        assert scraps[0].occurred_on == date(2026, 7, 26)
        assert record.sightings
        assert any(item.seen_at.date() > date(2026, 7, 26) for item in record.sightings)
        assert scraps[0].resolution == "OPEN"


# ── theft with later policy ────────────────────────────────────────────────────


class TestTheftWithLaterPolicy:
    def test_unrecovered_keeps_both_the_fir_and_the_live_policy(
        self, corpus: Corpus
    ) -> None:
        record = fuse(input_for(corpus, FIXTURE_STOLEN_UNRECOVERED))
        assert ConflictClass.THEFT_WITH_LATER_POLICY in _kinds(record)
        thefts = [row for row in record.adverse if row.kind == "THEFT"]
        assert thefts
        assert thefts[0].occurred_on == date(2026, 7, 16)
        assert any(
            policy.valid_to is not None and policy.valid_to > date(2026, 7, 16)
            for policy in record.policies
        )
        # Precedence must not drop the FIR in favour of the later policy.
        assert thefts[0].resolution == "OPEN"

    def test_recovered_theft_is_still_marked_recovered(self, corpus: Corpus) -> None:
        record = fuse(input_for(corpus, FIXTURE_STOLEN_RECOVERED))
        thefts = [row for row in record.adverse if row.kind == "THEFT"]
        assert len(thefts) == 1
        assert thefts[0].resolution == "RECOVERED"
        assert thefts[0].recovery_raw == "RECOVERED"
        # Normalized vocab maps RECOVERED → CLOSED; that must not replace the
        # global-schema word the verdict engine looks for (`D-013`, `§14.1`).
        assert thefts[0].resolution != "CLOSED"


# ── body-type mismatch ─────────────────────────────────────────────────────────


class TestBodyTypeMismatch:
    def test_seeded_mismatch_is_a_weak_flag_not_a_winner(self, corpus: Corpus) -> None:
        vrn = SEEDED_BODY_TYPE_MISMATCH
        registration = next(
            row
            for row in corpus.registrations
            if canon_vrn(row["registration_mark"]) == vrn
        )
        assert registration["vehicle_class"] == "LMV-TR"
        record = fuse(input_for(corpus, vrn))
        assert ConflictClass.BODY_TYPE_MISMATCH in _kinds(record)
        flag = next(
            item for item in record.conflicts if item.kind is ConflictClass.BODY_TYPE_MISMATCH
        )
        assert flag.severity is ConflictSeverity.LOW
        assert record.vehicle["vehicle_class"].value == "LMV-TR"
        seen = {sighting.body_type for sighting in record.sightings}
        assert "SUV" in seen

    def test_clean_insured_body_agrees(self, corpus: Corpus) -> None:
        record = fuse(input_for(corpus, FIXTURE_CLEAN_INSURED))
        assert ConflictClass.BODY_TYPE_MISMATCH not in _kinds(record)


# ── source integrity ───────────────────────────────────────────────────────────


class TestSourceIntegrity:
    def test_duplicate_primary_key_uses_neither_value(self, corpus: Corpus) -> None:
        base = input_for(corpus, FIXTURE_CLEAN_INSURED)
        row = next(
            item
            for item in corpus.registrations
            if canon_vrn(item["registration_mark"]) == FIXTURE_CLEAN_INSURED
        )
        twin = dict(row)
        twin["make"] = "OtherMake"
        twin["model"] = "OtherModel"
        corrupted = _answered("rto", RTO, "registration", [row, twin])
        record = fuse(
            FusionInput(
                vrn=FIXTURE_CLEAN_INSURED,
                asof=ASOF,
                results={**base.results, ("rto", "registration"): corrupted},
                descriptors=DESCRIPTORS,
            )
        )
        assert ConflictClass.SOURCE_INTEGRITY_ERROR in _kinds(record)
        make = record.vehicle["make"]
        assert make.integrity_error
        assert make.value is None
        assert {candidate.value for candidate in make.candidates} == {row["make"], "OtherMake"}


# ── precedence (`§13.2`) ───────────────────────────────────────────────────────


class TestPrecedence:
    def test_rto_wins_an_identity_disagreement_and_keeps_the_alternative(self) -> None:
        rto = ValueCandidate(
            value="Vahan",
            source_id="rto",
            relation="registration",
            attribute="make",
            raw="Vahan",
        )
        insurance = ValueCandidate(
            value="Other",
            source_id="insurance",
            relation="policy",
            attribute="make",
            raw="Other",
        )
        fused = apply_precedence("make", (insurance, rto))
        assert fused.value == "Vahan"
        assert fused.contested
        assert [c.source_id for c in fused.candidates] == ["rto", "insurance"]

    def test_precedence_refuses_insurance_standing(self) -> None:
        insurance = ValueCandidate(
            value="ACTIVE",
            source_id="insurance",
            relation="policy",
            attribute="cover_status",
            raw="A",
        )
        theft = ValueCandidate(
            value="OPEN",
            source_id="theft",
            relation="theft_report",
            attribute="cover_status",
            raw="NOT_RECOVERED",
        )
        with pytest.raises(PrecedenceRejected, match="insurance"):
            apply_precedence("cover_status", (insurance, theft))

    def test_precedence_refuses_adverse_resolution(self) -> None:
        theft = ValueCandidate(
            value="RECOVERED",
            source_id="theft",
            relation="theft_report",
            attribute="resolution",
            raw="RECOVERED",
        )
        insurance = ValueCandidate(
            value="ACTIVE",
            source_id="insurance",
            relation="policy",
            attribute="resolution",
            raw="A",
        )
        with pytest.raises(PrecedenceRejected, match="adverse"):
            apply_precedence("resolution", (theft, insurance))

    def test_fuse_does_not_let_rto_decide_cover_or_theft_resolution(
        self, corpus: Corpus
    ) -> None:
        record = fuse(input_for(corpus, FIXTURE_STOLEN_RECOVERED))
        assert all(policy.source_id == "insurance" for policy in record.policies)
        assert all(row.source_id == "theft" for row in record.adverse)
        assert record.cover.candidates
        assert all(candidate.source_id == "insurance" for candidate in record.cover.candidates)


# ── §14.2 tri-state through fusion ─────────────────────────────────────────────


class TestTriState:
    def test_silent_insurance_is_not_an_empty_policy_list(self, corpus: Corpus) -> None:
        record = fuse(
            input_for(
                corpus,
                FIXTURE_NEVER_INSURED,
                overrides={
                    ("insurance", "policy"): _silent("insurance"),
                    ("insurance", "insurer"): _silent("insurance"),
                },
            )
        )
        insurance = record.source_outcome("insurance")
        assert insurance is Outcome.NO_RESPONSE
        assert record.policies == ()
        assert not record.insurance_answered
        # An empty policy tuple plus ANSWERED_EMPTY is "no policy". Silence is not that.
        assert record.cover.value is None
        assert not record.cover.contested
        assert ConflictClass.OVERLAPPING_POLICIES not in _kinds(record)

    def test_answered_empty_insurance_is_evidence_of_absence(self, corpus: Corpus) -> None:
        record = fuse(
            input_for(
                corpus,
                FIXTURE_NEVER_INSURED,
                overrides={
                    ("insurance", "policy"): _empty("insurance"),
                    ("insurance", "insurer"): _empty("insurance"),
                },
            )
        )
        assert record.source_outcome("insurance") is Outcome.ANSWERED_EMPTY
        assert record.insurance_answered
        assert record.policies == ()

    def test_silent_theft_does_not_become_no_adverse_events(self, corpus: Corpus) -> None:
        record = fuse(
            input_for(
                corpus,
                FIXTURE_SCRAPPED_STILL_SIGHTED,
                overrides={
                    ("theft", "theft_report"): _silent("theft"),
                    ("theft", "scrappage"): _silent("theft"),
                },
            )
        )
        assert record.source_outcome("theft") is Outcome.NO_RESPONSE
        assert record.adverse == ()
        assert ConflictClass.SCRAPPED_ON_ROAD not in _kinds(record)

    def test_silent_anpr_is_not_a_failed_body_match(self, corpus: Corpus) -> None:
        record = fuse(
            input_for(
                corpus,
                FIXTURE_CLEAN_INSURED,
                overrides={
                    ("anpr", "plate_reads"): _silent("anpr"),
                    ("anpr", "observed_vehicle"): _silent("anpr"),
                    ("anpr", "cameras"): _silent("anpr"),
                },
            )
        )
        assert record.source_outcome("anpr") is Outcome.NO_RESPONSE
        assert record.sightings == ()
        assert ConflictClass.BODY_TYPE_MISMATCH not in _kinds(record)
        assert ConflictClass.TIMELINE_ANOMALY not in _kinds(record)

    def test_derived_cover_status_reads_the_raw_letter(self, corpus: Corpus) -> None:
        """`§9.8` CASE uses A/L/C/X, not the §11.3 word (`SETU-0031` handoff)."""
        record = fuse(input_for(corpus, FIXTURE_CLEAN_INSURED))
        active = next(policy for policy in record.policies if policy.cover_status == "ACTIVE")
        assert active.pol_status_raw == "A"
        assert active.cover_status == "ACTIVE"
        assert active.pol_status_normalized == "ACTIVE"
        for policy in record.policies:
            if policy.pol_status_raw == "X":
                assert policy.cover_status == "INACTIVE"


# ── owner-check JSON ───────────────────────────────────────────────────────────


class TestOwnerCheckJson:
    def test_overlapping_document_matches_the_owner_check(self, corpus: Corpus) -> None:
        record = fuse(input_for(corpus, FIXTURE_OVERLAPPING_POLICIES))
        doc = fusion_document(record)
        cover = doc["InsuranceCover"]["cover"]
        assert cover["contested"] is True
        assert len(cover["candidates"]) == 2
        assert {item["source"] for item in cover["candidates"]} == {"insurance"}
        numbers = {item["policy_no"] for item in doc["InsuranceCover"]["policies"]}
        assert numbers == {"SYNCO20260000346", "QORIN20260000347"}
        payload = json.loads(format_fusion_json(record))
        assert payload["vrn"] == FIXTURE_OVERLAPPING_POLICIES

    def test_scrapped_document_carries_high_flag(self, corpus: Corpus) -> None:
        record = fuse(input_for(corpus, FIXTURE_SCRAPPED_STILL_SIGHTED))
        kinds = {item["class"]: item for item in fusion_document(record)["conflicts"]}
        assert kinds["SCRAPPED_ON_ROAD"]["severity"] == "HIGH"

    def test_timeline_document_keeps_both_timestamps(self, corpus: Corpus) -> None:
        record = fuse(input_for(corpus, SEEDED_TIMELINE_ANOMALY))
        doc = fusion_document(record)
        assert doc["Vehicle"]["registered_on"]["value"] == "2026-08-29"
        first = min(item["seen_at"] for item in doc["Sighting"])
        assert first.startswith("2026-07-06")

    def test_explain_json_flag_exists(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "src.mediator.explain", "--help"],
            cwd=APP,
            check=True,
            capture_output=True,
            text=True,
        )
        assert "--json" in proc.stdout

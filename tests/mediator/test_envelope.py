"""Evidence envelope (`SETU-0034`, `§15`, `§13.3`, `C§8.3`).

Every Q1 attribute carries source, mapping rule, correspondence, retrieved-at
and the transform chain that actually ran. Contested values keep alternatives.
A source that did not answer is not a source that answered nothing (`§14.2`)
— that distinction is on the response envelope, not in a comment.

Assertions use named `§6.2` fixtures, never a magic row count.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, get_type_hints

import pytest
from pydantic import ValidationError

from common.descriptor import SourceDescriptor
from common.envelope import AttributeEnvelope, Q1Response
from common.query import Cell, QueryResponse
from common.result import (
    Answered,
    AnsweredEmpty,
    FailureReason,
    NoResponse,
    Outcome,
    SourceResult,
)
from mediator.envelope import assemble_from_fusion, envelop_identity, require_envelope
from mediator.normalize import NormalizedRows, canon_vrn, normalize_result
from mediator.resolve import IdentityOutcome, resolve_identity
from sources.generator import (
    ASOF,
    FIXTURE_CLEAN_INSURED,
    FIXTURE_NEVER_INSURED,
    FIXTURE_OCR_CORRUPTED,
    FIXTURE_OVERLAPPING_POLICIES,
    FIXTURE_STOLEN_RECOVERED,
    generate_corpus,
)
from sources.generator.build import Corpus
from sources.generator.plates import Plate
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


def _flatten_case(row: Mapping[str, Any]) -> dict[str, Cell]:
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


def input_for(
    corpus: Corpus,
    vrn: str,
    *,
    overrides: Mapping[tuple[str, str], SourceResult[NormalizedRows]] | None = None,
) -> Any:
    from mediator.fuse import FusionInput

    reads = [row for row in corpus.plate_reads if canon_vrn(row["plate_text"]) == vrn]
    registrations = [
        row for row in corpus.registrations if canon_vrn(row["registration_mark"]) == vrn
    ]
    owner_ids = {row["owner_id"] for row in registrations}
    owners = [row for row in corpus.owners if row["owner_id"] in owner_ids]
    policies = [row for row in corpus.policies if canon_vrn(row["vehicle_regn"]) == vrn]
    insurer_codes = {row["insurer_code"] for row in policies}
    insurers = [row for row in corpus.insurers if row["insurer_code"] in insurer_codes]
    thefts = [row for row in corpus.theft_reports if canon_vrn(row["veh_reg_num"]) == vrn]
    scraps = [row for row in corpus.scrappage if canon_vrn(row["veh_reg_num"]) == vrn]
    cases = [
        _flatten_case(row)
        for row in corpus.enforcement_cases
        if canon_vrn(row["vehicle_id"]) == vrn
    ]
    obs_ids = {row["read_id"] for row in reads}
    observed = [row for row in corpus.observed_vehicle if row["read_id"] in obs_ids]
    cam_ids = {row["camera_id"] for row in reads}
    cameras = [row for row in corpus.cameras if row["camera_id"] in cam_ids]
    results: dict[tuple[str, str], SourceResult[NormalizedRows]] = {
        ("rto", "registration"): _answered("rto", RTO, "registration", registrations),
        ("rto", "owner"): _answered("rto", RTO, "owner", owners),
        ("insurance", "policy"): _answered("insurance", INSURANCE, "policy", policies),
        ("insurance", "insurer"): _answered("insurance", INSURANCE, "insurer", insurers),
        ("anpr", "plate_reads"): _answered("anpr", ANPR, "plate_reads", reads),
        ("anpr", "observed_vehicle"): _answered(
            "anpr", ANPR, "observed_vehicle", observed
        ),
        ("anpr", "cameras"): _answered("anpr", ANPR, "cameras", cameras),
        ("theft", "theft_report"): _answered("theft", THEFT, "theft_report", thefts),
        ("theft", "scrappage"): _answered("theft", THEFT, "scrappage", scraps),
        ("morth", "enforcement_case"): _answered(
            "morth", MORTH, "enforcement_case", cases
        ),
    }
    if overrides:
        results.update(overrides)
    return FusionInput(vrn=vrn, asof=ASOF, results=results, descriptors=DESCRIPTORS)


@pytest.fixture(scope="module")
def corpus() -> Corpus:
    return generate_corpus()


def _q1(corpus: Corpus, vrn: str, **kwargs: Any) -> Q1Response:
    return assemble_from_fusion(
        input_for(corpus, vrn), mapping_set_version="test-set", **kwargs
    )


def _complete(env: AttributeEnvelope) -> None:
    assert env.source_id
    assert env.source_relation
    assert env.mapping_rule_id
    assert env.correspondence_id
    assert env.retrieved_at is not None
    assert env.transform_chain is not None
    require_envelope(env)


class TestAttributeEnvelope:
    def test_clean_insured_make_carries_a_complete_envelope(self, corpus: Corpus) -> None:
        response = _q1(corpus, FIXTURE_CLEAN_INSURED)
        make = response.attribute("Vehicle", "make")
        _complete(make)
        assert make.source_id == "rto"
        assert make.source_relation == "registration"
        assert make.source_attribute == "make"
        assert make.mapping_rule_id == "MR-004"
        assert "rto.registration.make" in make.correspondence_id
        assert "Vehicle.make" in make.correspondence_id
        assert make.retrieved_at == AT
        assert make.contested is False
        assert make.value
        for env in response.iter_envelopes():
            _complete(env)

    def test_vrn_chain_records_canon_vrn(self, corpus: Corpus) -> None:
        response = _q1(corpus, FIXTURE_CLEAN_INSURED)
        vrn = response.vehicle["vrn"]
        assert vrn.value == FIXTURE_CLEAN_INSURED
        assert vrn.mapping_rule_id == "MR-005"
        assert any(step.op == "canon_vrn" for step in vrn.transform_chain)

    def test_insurance_date_chain_records_to_date(self, corpus: Corpus) -> None:
        response = _q1(corpus, FIXTURE_CLEAN_INSURED)
        assert response.policies
        start = response.policies[0].valid_from
        assert start.mapping_rule_id == "MR-013"
        assert any(step.op == "to_date" for step in start.transform_chain)
        assert start.transform_chain[0].detail == "DMY_DASH"

    def test_pol_status_chain_records_lookup_and_cover_status(
        self, corpus: Corpus
    ) -> None:
        response = _q1(corpus, FIXTURE_CLEAN_INSURED)
        cover = response.policies[0].cover_status
        ops = [step.op for step in cover.transform_chain]
        assert "lookup" in ops
        assert "cover_status" in ops
        assert cover.mapping_rule_id == "MR-011"
        raw = next(
            step.input for step in cover.transform_chain if step.op == "cover_status"
        )
        assert raw in {"A", "L", "C", "X"}

    def test_overlapping_cover_keeps_both_alternatives(self, corpus: Corpus) -> None:
        response = _q1(corpus, FIXTURE_OVERLAPPING_POLICIES)
        assert response.cover is not None
        _complete(response.cover)
        assert response.cover.contested is True
        assert len(response.cover.alternatives) == 2
        assert {item.source_id for item in response.cover.alternatives} == {"insurance"}
        assert len(response.policies) == 2
        numbers = {item.policy_no.value for item in response.policies}
        assert numbers == {"SYNCO20260000346", "QORIN20260000347"}

    def test_recovered_theft_keeps_vocab_closed_on_the_chain(
        self, corpus: Corpus
    ) -> None:
        response = _q1(corpus, FIXTURE_STOLEN_RECOVERED)
        assert response.adverse
        theft = next(row for row in response.adverse if row.kind.value == "THEFT")
        assert theft.resolution.value == "RECOVERED"
        ops = [step.op for step in theft.resolution.transform_chain]
        assert "lookup" in ops
        assert "global_resolution" in ops
        lookup = next(
            step for step in theft.resolution.transform_chain if step.op == "lookup"
        )
        assert lookup.output == "CLOSED"
        assert lookup.input == "RECOVERED"


class TestResponseEnvelope:
    def test_mapping_set_version_and_asof_travel_with_the_response(
        self, corpus: Corpus
    ) -> None:
        response = _q1(corpus, FIXTURE_CLEAN_INSURED)
        assert response.response.mapping_set_version == "test-set"
        assert response.response.asof == ASOF
        assert "rto" in response.response.sources_called
        assert "rto" in response.response.sources_answered
        latency = {item.source_id: item.latency_ms for item in response.response.latency}
        assert latency["rto"] == 1.0

    def test_silent_insurance_is_failed_not_answered_empty(self, corpus: Corpus) -> None:
        fusion = input_for(
            corpus,
            FIXTURE_NEVER_INSURED,
            overrides={
                ("insurance", "policy"): _silent("insurance"),
                ("insurance", "insurer"): _silent("insurance"),
            },
        )
        response = assemble_from_fusion(fusion, mapping_set_version="test-set")
        env = response.response
        assert env.did_not_answer("insurance")
        assert not env.answered_nothing("insurance")
        assert "insurance" not in env.sources_answered
        assert "insurance" in env.sources_called
        assert response.cover is None
        assert response.policies == ()
        failed = next(
            item for item in env.sources_failed if item.source_id == "insurance"
        )
        assert failed.reason == "TIMEOUT"

    def test_empty_insurance_is_answered_nothing_not_failed(self, corpus: Corpus) -> None:
        fusion = input_for(
            corpus,
            FIXTURE_NEVER_INSURED,
            overrides={
                ("insurance", "policy"): _empty("insurance"),
                ("insurance", "insurer"): _empty("insurance"),
            },
        )
        response = assemble_from_fusion(fusion, mapping_set_version="test-set")
        env = response.response
        assert env.answered_nothing("insurance")
        assert not env.did_not_answer("insurance")
        assert "insurance" in env.sources_answered
        assert response.cover is not None
        assert response.cover.value is None
        assert response.cover.source_id == "insurance"
        assert response.cover.mapping_rule_id == "MR-011"
        assert response.policies == ()

    def test_pruned_insurance_is_neither_failed_nor_empty(self, corpus: Corpus) -> None:
        fusion = input_for(corpus, FIXTURE_CLEAN_INSURED)
        results = {
            key: value for key, value in fusion.results.items() if key[0] != "insurance"
        }
        pruned_fusion = type(fusion)(
            vrn=fusion.vrn,
            asof=fusion.asof,
            results=results,
            descriptors=fusion.descriptors,
        )
        response = assemble_from_fusion(
            pruned_fusion,
            mapping_set_version="test-set",
            pruned={"insurance": "not asked — Q3 has no InsuranceCover (§14.2)"},
        )
        env = response.response
        assert env.was_pruned("insurance")
        assert not env.did_not_answer("insurance")
        assert not env.answered_nothing("insurance")
        assert "insurance" not in env.sources_called
        reason = next(
            item.reason for item in env.sources_pruned if item.source_id == "insurance"
        )
        assert "not asked" in reason
        assert response.cover is None

    def test_failed_and_answered_empty_are_disjoint(self, corpus: Corpus) -> None:
        response = _q1(corpus, FIXTURE_CLEAN_INSURED)
        env = response.response
        failed_ids = {item.source_id for item in env.sources_failed}
        assert failed_ids.isdisjoint(set(env.sources_answered_empty))
        assert failed_ids.isdisjoint(set(env.sources_answered))


class TestThreading:
    def test_normalize_stamps_origin_on_the_cell(self) -> None:
        plate = Plate(FIXTURE_CLEAN_INSURED)
        payload = QueryResponse(
            relation="registration",
            rows=({"registration_mark": plate.lower, "make": "Tata"},),
            matched_row_count=1,
            truncated=False,
        )
        raw = Answered(source_id="rto", retrieved_at=AT, latency_ms=1.0, payload=payload)
        out = normalize_result(raw, RTO)
        assert isinstance(out, Answered)
        make = out.payload[0]["make"]
        assert make.source_id == "rto"
        assert make.relation == "registration"
        assert make.attribute == "make"
        assert make.retrieved_at == AT
        mark = out.payload[0]["registration_mark"]
        assert mark.chain[0].op == "canon_vrn"
        assert mark.value == FIXTURE_CLEAN_INSURED

    def test_exact_identity_chain_is_canon_vrn(self, corpus: Corpus) -> None:
        response = _q1(corpus, FIXTURE_CLEAN_INSURED)
        assert response.identity.outcome == IdentityOutcome.RESOLVED.value
        assert response.identity.resolved_vrn == FIXTURE_CLEAN_INSURED
        assert response.identity.transform_chain[0].op == "canon_vrn"

    def test_ocr_observed_plate_keeps_damage_on_the_chain(self) -> None:
        damaged = Plate(FIXTURE_OCR_CORRUPTED).hyphenated
        resolution = resolve_identity(
            damaged, candidates=(Plate(FIXTURE_OCR_CORRUPTED).hyphenated,)
        )
        env = envelop_identity(resolution)
        assert env.transform_chain[0].op == "canon_vrn"
        assert env.transform_chain[0].input == damaged
        assert env.observed_canon == FIXTURE_OCR_CORRUPTED

    def test_silent_rto_anchor_is_not_an_empty_candidate_set(self) -> None:
        # A string `§10.2` cannot invert. Exact plates never reach the rto probe,
        # so silence has to be shown on the blocked path (`ZZ0AAA000X` is the
        # SETU-0032 ambiguous observation).
        resolution = resolve_identity(
            "ZZ0AAA000X",
            candidates=(),
            anchor_outcome=Outcome.NO_RESPONSE,
            anchor_failure=FailureReason.TIMEOUT,
        )
        env = envelop_identity(resolution)
        assert env.anchor_outcome == Outcome.NO_RESPONSE.value
        assert env.candidates == ()
        assert env.outcome == IdentityOutcome.UNRESOLVED.value


class TestSerializableAndTyped:
    def test_json_roundtrip_survives_for_a_filed_case(self, corpus: Corpus) -> None:
        response = _q1(corpus, FIXTURE_OVERLAPPING_POLICIES)
        bundle = response.as_evidence_bundle()
        raw = json.dumps(bundle)
        loaded = json.loads(raw)
        again = Q1Response.model_validate(loaded)
        assert again.vrn == FIXTURE_OVERLAPPING_POLICIES
        assert again.cover is not None
        assert again.cover.contested is True
        assert again.vehicle["make"].mapping_rule_id == "MR-004"
        assert again.response.mapping_set_version == "test-set"

    def test_q1_vehicle_values_are_envelopes_not_strings(self) -> None:
        hints = get_type_hints(Q1Response)
        assert hints["vehicle"] == dict[str, AttributeEnvelope]
        assert hints["cover"] == AttributeEnvelope | None

    def test_pydantic_rejects_a_bare_string_in_an_attribute_slot(self) -> None:
        with pytest.raises(ValidationError):
            AttributeEnvelope.model_validate("MARUTI")

    def test_envelope_has_no_truth_value(self, corpus: Corpus) -> None:
        make = _q1(corpus, FIXTURE_CLEAN_INSURED).vehicle["make"]
        with pytest.raises(TypeError, match=re.escape("§14.2")):
            bool(make)

    def test_mypy_rejects_returning_a_bare_value(self, tmp_path: Path) -> None:
        probe = tmp_path / "bare_value_probe.py"
        probe.write_text(
            "from common.envelope import AttributeEnvelope\n"
            "from mediator.envelope import require_envelope\n"
            "def _bad() -> AttributeEnvelope:\n"
            "    return 'MARUTI'\n"
            "def _good(env: AttributeEnvelope) -> AttributeEnvelope:\n"
            "    return require_envelope(env)\n"
        )
        proc = subprocess.run(
            [
                "uv",
                "run",
                "mypy",
                "--strict",
                "--follow-imports=silent",
                "--explicit-package-bases",
                "--namespace-packages",
                str(probe),
            ],
            cwd=APP,
            capture_output=True,
            text=True,
            env={**os.environ, "MYPYPATH": str(APP / "src")},
            check=False,
        )
        assert proc.returncode != 0, proc.stdout + proc.stderr
        combined = proc.stdout + proc.stderr
        assert "AttributeEnvelope" in combined or "incompatible" in combined.lower()

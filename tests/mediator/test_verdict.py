"""Verdict engine (`SETU-0035`, `§14`, `C§1.4`, `C§2.4`).

The load-bearing test: insurance silence on a known-uninsured vehicle is
`INSUFFICIENT_EVIDENCE`, not `UNINSURED`. A `LEFT JOIN … WHERE policy IS NULL`
collapses those two and turns a timeout into a fine (`§14.2`).

Assertions use named `§6.2` fixtures, never a magic row count.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from common.descriptor import SourceDescriptor
from common.query import Cell, QueryResponse
from common.result import (
    Answered,
    AnsweredEmpty,
    FailureReason,
    NoResponse,
    SourceResult,
)
from common.verdict import (
    REQUIRED_SOURCE_MATRIX,
    OutageEffect,
    VehicleVerdict,
    VerdictDocument,
    effect_of_outage,
)
from mediator.envelope import assemble_from_fusion
from mediator.fuse import FusionInput
from mediator.normalize import NormalizedRows, canon_vrn, normalize_result
from mediator.resolve import (
    CandidateAttributes,
    IdentityOutcome,
    SightingEvidence,
    resolve_identity,
)
from mediator.verdict import decide, decide_from_fusion, format_verdict
from sources.generator import (
    ASOF,
    FIXTURE_CANCELLED_ONLY,
    FIXTURE_CLEAN_INSURED,
    FIXTURE_EXPIRED_GT_1Y,
    FIXTURE_EXPIRED_LT_30,
    FIXTURE_FUTURE_ONLY,
    FIXTURE_INSUFFICIENT_EVIDENCE,
    FIXTURE_INSURED_NO_ANPR,
    FIXTURE_NEVER_INSURED,
    FIXTURE_OVERLAPPING_POLICIES,
    FIXTURE_SCRAPPED_STILL_SIGHTED,
    FIXTURE_STOLEN_RECOVERED,
    FIXTURE_STOLEN_UNRECOVERED,
    VERDICTS,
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
_RELATIONS: Mapping[str, tuple[str, ...]] = {
    "rto": ("registration", "owner"),
    "insurance": ("policy", "insurer"),
    "anpr": ("plate_reads", "observed_vehicle", "cameras"),
    "theft": ("theft_report", "scrappage"),
    "morth": ("enforcement_case",),
}


def _flatten_case(row: Mapping[str, Any]) -> dict[str, Cell]:
    reported = row.get("reported_by")
    first = last = None
    if isinstance(reported, dict):
        first = reported.get("first_name")
        last = reported.get("last_name")
    return {
        "case_ref": _cell(row.get("case_ref")),
        "vehicle_id": _cell(row.get("vehicle_id")),
        "opened_on": _cell(row.get("opened_on")),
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
    asof: date = ASOF,
    overrides: Mapping[tuple[str, str], SourceResult[NormalizedRows]] | None = None,
) -> FusionInput:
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
    return FusionInput(vrn=vrn, asof=asof, results=results, descriptors=DESCRIPTORS)


def _silence(
    corpus: Corpus, vrn: str, source_id: str, *, asof: date = ASOF
) -> FusionInput:
    overrides = {(source_id, rel): _silent(source_id) for rel in _RELATIONS[source_id]}
    return input_for(corpus, vrn, asof=asof, overrides=overrides)


def _q1(corpus: Corpus, vrn: str, **kwargs: Any) -> Any:
    fusion = kwargs.pop("fusion", None)
    if fusion is None:
        fusion = input_for(corpus, vrn, asof=kwargs.pop("asof", ASOF))
    return assemble_from_fusion(fusion, mapping_set_version="test-set", **kwargs)


@pytest.fixture(scope="module")
def corpus() -> Corpus:
    return generate_corpus()


def _letter(policy: Any) -> str:
    for step in policy.cover_status.transform_chain:
        if step.op == "cover_status":
            return step.input
    return ""


class TestSilentInsuranceIsNotUninsured:
    def test_known_uninsured_with_insurance_stopped_is_insufficient_evidence(
        self, corpus: Corpus
    ) -> None:
        live = decide_from_fusion(input_for(corpus, FIXTURE_NEVER_INSURED))
        assert live.verdict is VehicleVerdict.UNINSURED
        dead = decide_from_fusion(_silence(corpus, FIXTURE_NEVER_INSURED, "insurance"))
        assert dead.verdict is VehicleVerdict.INSUFFICIENT_EVIDENCE
        assert dead.verdict is not VehicleVerdict.UNINSURED
        assert "insurance" in dead.reason
        assert "TIMEOUT" in dead.reason
        assert "insurance" in dead.resolution_hint
        assert "insurance" in dead.missing_required
        response = assemble_from_fusion(
            _silence(corpus, FIXTURE_NEVER_INSURED, "insurance"),
            mapping_set_version="test-set",
        )
        assert response.cover is None
        assert response.policies == ()
        assert response.response.did_not_answer("insurance")
        assert not response.response.answered_nothing("insurance")

    def test_answered_empty_on_the_same_vehicle_is_uninsured(self, corpus: Corpus) -> None:
        fusion = input_for(
            corpus,
            FIXTURE_NEVER_INSURED,
            overrides={
                ("insurance", "policy"): _empty("insurance"),
                ("insurance", "insurer"): _empty("insurance"),
            },
        )
        document = decide_from_fusion(fusion)
        assert document.verdict is VehicleVerdict.UNINSURED
        response = assemble_from_fusion(fusion, mapping_set_version="test-set")
        assert response.cover is not None
        assert response.cover.value is None
        assert response.response.answered_nothing("insurance")
        assert not response.response.did_not_answer("insurance")

    def test_pruned_insurance_on_scrapped_is_stolen_not_insufficient(
        self, corpus: Corpus
    ) -> None:
        fusion = input_for(corpus, FIXTURE_SCRAPPED_STILL_SIGHTED)
        results = {
            key: value for key, value in fusion.results.items() if key[0] != "insurance"
        }
        pruned = FusionInput(
            vrn=fusion.vrn,
            asof=fusion.asof,
            results=results,
            descriptors=fusion.descriptors,
        )
        document = decide_from_fusion(
            pruned,
            pruned={"insurance": "not asked — Q3 has no InsuranceCover (§14.4)"},
        )
        assert document.verdict is VehicleVerdict.STOLEN_OR_SCRAPPED
        assert document.verdict is not VehicleVerdict.INSUFFICIENT_EVIDENCE
        assert document.verdict is not VehicleVerdict.UNINSURED
        assert "insurance" not in document.missing_required


class TestNamedFixtures:
    @pytest.mark.parametrize(
        ("fixture", "expected"),
        [
            (FIXTURE_CLEAN_INSURED, VehicleVerdict.INSURED),
            (FIXTURE_EXPIRED_LT_30, VehicleVerdict.EXPIRED),
            (FIXTURE_EXPIRED_GT_1Y, VehicleVerdict.EXPIRED),
            (FIXTURE_NEVER_INSURED, VehicleVerdict.UNINSURED),
            (FIXTURE_STOLEN_UNRECOVERED, VehicleVerdict.STOLEN_OR_SCRAPPED),
            (FIXTURE_CANCELLED_ONLY, VehicleVerdict.NOT_COVERED),
            (FIXTURE_FUTURE_ONLY, VehicleVerdict.NOT_COVERED),
            (FIXTURE_SCRAPPED_STILL_SIGHTED, VehicleVerdict.STOLEN_OR_SCRAPPED),
            (FIXTURE_OVERLAPPING_POLICIES, VehicleVerdict.INSURED),
            (FIXTURE_INSURED_NO_ANPR, VehicleVerdict.INSURED),
        ],
    )
    def test_cohort_lands_on_its_verdict(
        self, corpus: Corpus, fixture: str, expected: VehicleVerdict
    ) -> None:
        document = decide_from_fusion(input_for(corpus, fixture))
        assert document.verdict is expected
        assert document.vrn == fixture
        assert document.asof == ASOF
        assert document.identity_outcome == IdentityOutcome.RESOLVED.value
        assert document.confidence == min(
            document.identity_confidence, document.completeness
        )

    def test_the_six_verdict_names_match_the_fixture_manifest(self) -> None:
        names = {item.value for item in VehicleVerdict}
        assert names == set(VERDICTS)


class TestRecoveryAndCancellation:
    def test_recovered_theft_does_not_override_insurance_standing(
        self, corpus: Corpus
    ) -> None:
        response = _q1(corpus, FIXTURE_STOLEN_RECOVERED)
        theft = next(row for row in response.adverse if row.kind.value == "THEFT")
        assert theft.resolution.value == "RECOVERED"
        document = decide(response)
        assert document.verdict is VehicleVerdict.INSURED
        assert document.verdict is not VehicleVerdict.STOLEN_OR_SCRAPPED

    def test_unrecovered_theft_overrides_an_active_policy(self, corpus: Corpus) -> None:
        response = _q1(corpus, FIXTURE_STOLEN_UNRECOVERED)
        assert any(policy.cover_status.value == "ACTIVE" for policy in response.policies)
        document = decide(response)
        assert document.verdict is VehicleVerdict.STOLEN_OR_SCRAPPED

    def test_cancelled_only_is_not_covered_not_expired(self, corpus: Corpus) -> None:
        response = _q1(corpus, FIXTURE_CANCELLED_ONLY)
        assert response.policies
        assert all(
            policy.cover_status.value == "INACTIVE" for policy in response.policies
        )
        assert all(_letter(policy) == "C" for policy in response.policies)
        document = decide(response)
        assert document.verdict is VehicleVerdict.NOT_COVERED
        assert document.verdict is not VehicleVerdict.EXPIRED
        assert document.partially_reconstructed is True

    def test_future_only_is_not_covered_not_expired(self, corpus: Corpus) -> None:
        response = _q1(corpus, FIXTURE_FUTURE_ONLY)
        assert response.policies
        assert all(
            policy.cover_status.value == "NOT_STARTED" for policy in response.policies
        )
        assert all(_letter(policy) == "A" for policy in response.policies)
        document = decide(response)
        assert document.verdict is VehicleVerdict.NOT_COVERED
        assert document.verdict is not VehicleVerdict.EXPIRED

    def test_expired_carries_days_since_lapse(self, corpus: Corpus) -> None:
        recent = decide_from_fusion(input_for(corpus, FIXTURE_EXPIRED_LT_30))
        long = decide_from_fusion(input_for(corpus, FIXTURE_EXPIRED_GT_1Y))
        assert recent.verdict is VehicleVerdict.EXPIRED
        assert long.verdict is VehicleVerdict.EXPIRED
        assert recent.days_since_lapse == 12
        assert long.days_since_lapse == 400
        assert recent.days_since_lapse < long.days_since_lapse


class TestRequiredSourceMatrix:
    def test_matrix_is_defined_once_and_covers_five_sources(self) -> None:
        assert set(REQUIRED_SOURCE_MATRIX) == {
            "rto",
            "insurance",
            "anpr",
            "theft",
            "morth",
        }
        assert effect_of_outage("rto") is OutageEffect.INSUFFICIENT_EVIDENCE
        assert effect_of_outage("insurance") is OutageEffect.INSUFFICIENT_EVIDENCE
        assert effect_of_outage("theft") is OutageEffect.INSUFFICIENT_EVIDENCE
        assert effect_of_outage("anpr") is OutageEffect.COMPLETENESS_ONLY
        assert effect_of_outage("morth") is OutageEffect.ACTION_BLOCKED

    @pytest.mark.parametrize("source_id", ["rto", "insurance", "theft"])
    def test_critical_outage_is_insufficient_evidence(
        self, corpus: Corpus, source_id: str
    ) -> None:
        live = decide_from_fusion(input_for(corpus, FIXTURE_CLEAN_INSURED))
        assert live.verdict is VehicleVerdict.INSURED
        dead = decide_from_fusion(_silence(corpus, FIXTURE_CLEAN_INSURED, source_id))
        assert dead.verdict is VehicleVerdict.INSUFFICIENT_EVIDENCE
        assert source_id in dead.reason
        assert source_id in dead.missing_required
        assert dead.reason
        assert dead.resolution_hint

    def test_anpr_outage_lowers_completeness_only(self, corpus: Corpus) -> None:
        live = decide_from_fusion(input_for(corpus, FIXTURE_CLEAN_INSURED))
        dead = decide_from_fusion(_silence(corpus, FIXTURE_CLEAN_INSURED, "anpr"))
        assert dead.verdict is live.verdict is VehicleVerdict.INSURED
        assert dead.completeness < live.completeness
        assert dead.action_blocked is False
        assert "anpr" not in dead.missing_required

    def test_morth_outage_blocks_action_and_leaves_the_verdict(
        self, corpus: Corpus
    ) -> None:
        live = decide_from_fusion(input_for(corpus, FIXTURE_NEVER_INSURED))
        dead = decide_from_fusion(_silence(corpus, FIXTURE_NEVER_INSURED, "morth"))
        assert live.verdict is VehicleVerdict.UNINSURED
        assert dead.verdict is VehicleVerdict.UNINSURED
        assert dead.action_blocked is True
        assert live.action_blocked is False
        assert dead.completeness < live.completeness

    def test_theft_outage_does_not_issue_uninsured(self, corpus: Corpus) -> None:
        dead = decide_from_fusion(_silence(corpus, FIXTURE_NEVER_INSURED, "theft"))
        assert dead.verdict is VehicleVerdict.INSUFFICIENT_EVIDENCE
        assert dead.verdict is not VehicleVerdict.UNINSURED
        assert "theft" in dead.reason
        assert "victim" in dead.resolution_hint


class TestIdentityShortCircuit:
    def test_ambiguous_identity_is_insufficient_evidence(self, corpus: Corpus) -> None:
        identity = resolve_identity(
            "ZZ0AAA000X",
            candidates=("ZZ-0A-AA-0001", "ZZ-0A-AA-0007"),
            attributes={
                "ZZ0AAA0001": CandidateAttributes(vehicle_class="LMV"),
                "ZZ0AAA0007": CandidateAttributes(vehicle_class="LMV"),
            },
            sighting=SightingEvidence(body_type="SEDAN"),
        )
        assert identity.outcome is IdentityOutcome.AMBIGUOUS
        document = decide_from_fusion(
            input_for(corpus, FIXTURE_CLEAN_INSURED), identity=identity
        )
        assert document.verdict is VehicleVerdict.INSUFFICIENT_EVIDENCE
        assert "AMBIGUOUS" in document.reason
        assert document.identity_confidence == 0.0
        assert document.confidence == 0.0
        assert "candidates" in document.resolution_hint

    def test_unresolved_named_fixture_is_insufficient_evidence(
        self, corpus: Corpus
    ) -> None:
        identity = resolve_identity("ZZ0AAA000I")
        assert identity.outcome is IdentityOutcome.UNRESOLVED
        document = decide_from_fusion(
            input_for(corpus, FIXTURE_INSUFFICIENT_EVIDENCE), identity=identity
        )
        assert document.verdict is VehicleVerdict.INSUFFICIENT_EVIDENCE
        assert "UNRESOLVED" in document.reason
        assert document.resolution_hint


class TestAsofDateArithmetic:
    def test_future_only_becomes_insured_once_the_window_opens(
        self, corpus: Corpus
    ) -> None:
        before = decide_from_fusion(input_for(corpus, FIXTURE_FUTURE_ONLY, asof=ASOF))
        after = decide_from_fusion(
            input_for(corpus, FIXTURE_FUTURE_ONLY, asof=ASOF + timedelta(days=60))
        )
        assert before.verdict is VehicleVerdict.NOT_COVERED
        assert after.verdict is VehicleVerdict.INSURED
        assert after.partially_reconstructed is False

    def test_cancelled_status_is_not_rewound_by_a_past_asof(self, corpus: Corpus) -> None:
        past = decide_from_fusion(
            input_for(corpus, FIXTURE_CANCELLED_ONLY, asof=ASOF - timedelta(days=400))
        )
        present = decide_from_fusion(input_for(corpus, FIXTURE_CANCELLED_ONLY, asof=ASOF))
        assert past.verdict is VehicleVerdict.NOT_COVERED
        assert present.verdict is VehicleVerdict.NOT_COVERED
        assert past.verdict is not VehicleVerdict.INSURED
        assert past.partially_reconstructed is True
        rendered = format_verdict(past)
        assert "partial" in rendered
        assert "pol_status is current state" in rendered


class TestConfidenceAndCompleteness:
    def test_confidence_is_not_the_verdict(self, corpus: Corpus) -> None:
        document = decide_from_fusion(input_for(corpus, FIXTURE_CLEAN_INSURED))
        assert document.verdict is VehicleVerdict.INSURED
        assert document.identity_confidence == 1.0
        assert document.completeness == 1.0
        assert document.confidence == 1.0
        dumped = document.model_dump()
        assert dumped["verdict"] == "INSURED"
        assert "confidence" in dumped
        assert dumped["confidence"] != dumped["verdict"]

    def test_ie_document_refuses_a_blank_reason(self) -> None:
        with pytest.raises(ValidationError):
            VerdictDocument(
                vrn=FIXTURE_NEVER_INSURED,
                asof=ASOF,
                verdict=VehicleVerdict.INSUFFICIENT_EVIDENCE,
                confidence=0.0,
                completeness=0.8,
                identity_confidence=1.0,
                identity_outcome="RESOLVED",
                reason="",
                resolution_hint="restore insurance",
            )


class TestCli:
    def test_explain_help_names_the_verdict_flag(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "src.mediator.explain", "--help"],
            cwd=APP,
            check=True,
            capture_output=True,
            text=True,
        )
        assert "--verdict" in proc.stdout

    def test_format_names_the_verdict_word(self, corpus: Corpus) -> None:
        document = decide_from_fusion(input_for(corpus, FIXTURE_NEVER_INSURED))
        text = format_verdict(document)
        assert FIXTURE_NEVER_INSURED in text
        assert "UNINSURED" in text
        silent = decide_from_fusion(_silence(corpus, FIXTURE_NEVER_INSURED, "insurance"))
        ie = format_verdict(silent)
        assert "INSUFFICIENT_EVIDENCE" in ie
        assert "insurance" in ie
        assert "UNINSURED" not in ie.split("\n")[0]
        payload = json.loads(json.dumps(silent.model_dump(mode="json")))
        assert payload["verdict"] == "INSUFFICIENT_EVIDENCE"

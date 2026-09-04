"""Entity resolution (`SETU-0032`, `§12`, `C§8.1`, `C§8.2`, `C§1.4`).

Assertions are against named `§6.2` fixtures and against the two-stage flow,
never against a row count. The load-bearing cases:

* exact `vrn` after normalization is the primary path;
* OCR-plausible substitutions cost 0.3, anything else 1.0;
* the 35 seeded OCR-damaged plates resolve or are correctly marked ambiguous,
  and `FIXTURE_INSUFFICIENT_EVIDENCE` is `UNRESOLVED`;
* two equally-close candidates stay `AMBIGUOUS` — never a silent pick;
* blocking is capped by the wrapper, and a truncated set is `AMBIGUOUS`;
* `AMBIGUOUS` / `UNRESOLVED` never fan out to the other four sources;
* a silent `rto` is not an empty candidate set (`§14.2`).
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest

from common.query import (
    CandidateResponse,
    EqualityPredicate,
    MembershipPredicate,
    Predicate,
    QueryRequest,
    QueryResponse,
)
from common.result import FailureReason, Outcome
from common.vocabulary import WireFormat
from mediator.catalog import SourceCatalog, SourceRegistration
from mediator.execute import candidates_params
from mediator.normalize import canon_vrn
from mediator.plan import identity_source_id
from mediator.resolve import (
    OCR_SUBSTITUTIONS,
    STAGE_TWO_SOURCES,
    CandidateAttributes,
    IdentityOutcome,
    ResolutionPath,
    SightingEvidence,
    blocking_key,
    body_type_agrees,
    confusion_distance,
    format_resolution,
    is_exact_identity,
    resolve_and_fetch,
    resolve_identity,
    resolve_owner_by_concat_name,
    resolve_owner_by_id,
    should_fan_out,
)
from mediator.wire import parse_candidates
from sources.generator import (
    FIXTURE_CLEAN_INSURED,
    FIXTURE_INSUFFICIENT_EVIDENCE,
    FIXTURE_OCR_CORRUPTED,
    FIXTURE_OWNER_WITH_TWO_VEHICLES,
    FIXTURE_OWNER_WITH_TWO_VEHICLES_B,
    FIXTURE_SCRAPPED_STILL_SIGHTED,
    generate_corpus,
)
from sources.generator.build import KINDS
from sources.generator.plates import OCR_CONFUSIONS, Plate
from wrappers.anpr import DESCRIPTOR as ANPR
from wrappers.insurance import DESCRIPTOR as INSURANCE
from wrappers.morth import DESCRIPTOR as MORTH
from wrappers.rto import DESCRIPTOR as RTO
from wrappers.rto import K_CAP
from wrappers.serialize import SERIALIZERS, Envelope
from wrappers.theft import DESCRIPTOR as THEFT

APP = Path(__file__).resolve().parents[2]
DESCRIPTORS = {
    "anpr": ANPR,
    "insurance": INSURANCE,
    "morth": MORTH,
    "rto": RTO,
    "theft": THEFT,
}
ENVELOPE = Envelope("test", "1", "2026-09-04T00:00:00Z")
BUDGET_MS = 250
HANG_S = 5.0


@dataclass(frozen=True)
class OcrCase:
    canon: str
    damaged: str
    body_type: str
    jurisdiction: str
    vehicle_class: str
    rto_code: str
    ocr_subs: int


@pytest.fixture(scope="module")
def corpus() -> object:
    return generate_corpus()


@pytest.fixture(scope="module")
def ocr_cases(corpus: object) -> dict[str, OcrCase]:
    """Pair each OCR vehicle with its own damaged read — the low-confidence
    read nearest in confusion-distance. Hamming against the whole ANPR table
    also matches neighbours' clean or damaged plates (one-character apart).
    """
    cameras = {str(row["camera_id"]): row for row in corpus.cameras}  # type: ignore[attr-defined]
    observed = {int(row["read_id"]): row for row in corpus.observed_vehicle}  # type: ignore[attr-defined]
    by_canon = {vehicle.canon: vehicle for vehicle in corpus.vehicles if vehicle.ocr_subs}  # type: ignore[attr-defined]
    damaged_reads = [
        read
        for read in corpus.plate_reads  # type: ignore[attr-defined]
        if float(read["ocr_confidence"]) < 0.75
    ]
    found: dict[str, OcrCase] = {}
    for vehicle in by_canon.values():
        best = min(
            damaged_reads,
            key=lambda read, canon=vehicle.canon: confusion_distance(
                str(read["plate_text"]), canon
            ),
        )
        camera = cameras[str(best["camera_id"])]
        seen = observed[int(best["read_id"])]
        found[vehicle.canon] = OcrCase(
            canon=vehicle.canon,
            damaged=str(best["plate_text"]),
            body_type=str(seen["body_type"]),
            jurisdiction=str(camera["jurisdiction"]),
            vehicle_class=vehicle.vehicle_class,
            rto_code=vehicle.rto_code,
            ocr_subs=vehicle.ocr_subs,
        )
    return found


def _rto_universe(corpus: object) -> tuple[tuple[str, ...], dict[str, CandidateAttributes]]:
    marks = tuple(str(row["registration_mark"]) for row in corpus.registrations)  # type: ignore[attr-defined]
    attrs = {
        canon_vrn(str(row["registration_mark"])): CandidateAttributes(
            vehicle_class=str(row["vehicle_class"]),
            rto_code=str(row["rto_code"]),
        )
        for row in corpus.registrations  # type: ignore[attr-defined]
    }
    return marks, attrs


def _sighting(case: OcrCase) -> SightingEvidence:
    return SightingEvidence(body_type=case.body_type, jurisdiction=case.jurisdiction)


def _registrations(*, budget_ms: int = 2000) -> tuple[SourceRegistration, ...]:
    specs = (
        ("anpr", 7101, WireFormat.JSON),
        ("insurance", 7102, WireFormat.XML),
        ("rto", 7103, WireFormat.JSON),
        ("theft", 7104, WireFormat.CSV),
        ("morth", 7105, WireFormat.JSON),
    )
    return tuple(
        SourceRegistration(
            source_id=name,
            base_url=f"http://127.0.0.1:{port}",
            wire_format=wire,
            budget_ms=budget_ms,
        )
        for name, port, wire in specs
    )


def _catalog(*, budget_ms: int = 2000) -> SourceCatalog:
    return SourceCatalog(registrations=_registrations(budget_ms=budget_ms))


def _from_params(params: httpx.QueryParams) -> QueryRequest:
    relation = params["relation"]
    predicates: list[Predicate] = []
    for key, value in params.multi_items():
        if key == "relation":
            continue
        if value.startswith("in:"):
            predicates.append(
                MembershipPredicate(attribute=key, values=tuple(value[3:].split(",")))
            )
        elif value.startswith("range:"):
            continue
        else:
            predicates.append(EqualityPredicate(attribute=key, value=value))
    return QueryRequest(relation=relation, predicates=tuple(predicates))


def _row_matches(row: dict[str, object], request: QueryRequest) -> bool:
    for pred in request.predicates:
        if isinstance(pred, EqualityPredicate):
            if str(row.get(pred.attribute)) != str(pred.value):
                return False
        elif isinstance(pred, MembershipPredicate) and str(
            row.get(pred.attribute)
        ) not in {str(v) for v in pred.values}:
            return False
    return True


class ResolveFleet:
    """Five wrappers, plus `/candidates` on `rto`, without engines."""

    def __init__(
        self,
        catalog: SourceCatalog,
        *,
        candidates: tuple[str, ...] = (),
        k_cap: int = K_CAP,
        truncated: bool = False,
        rows: dict[tuple[str, str], tuple[dict[str, object], ...]] | None = None,
        hang_candidates: bool = False,
    ) -> None:
        self.catalog = catalog
        self.by_port = {
            int(item.base_url.rsplit(":", 1)[1]): item for item in catalog.registrations
        }
        self.candidate_values = candidates
        self.k_cap = k_cap
        self.truncated = truncated
        self.rows = rows or {}
        self.hang_candidates = hang_candidates
        self.seen_query: list[tuple[str, QueryRequest]] = []
        self.seen_candidates: list[str] = []
        self.candidate_params: list[dict[str, str]] = []

    async def handle(self, request: httpx.Request) -> httpx.Response:
        port = request.url.port
        if port is None or port not in self.by_port:
            return httpx.Response(404, text="unknown port")
        registration = self.by_port[port]
        source_id = registration.source_id
        path = request.url.path.rstrip("/")
        if path.endswith("/candidates"):
            if self.hang_candidates:
                await asyncio.sleep(HANG_S)
            self.seen_candidates.append(source_id)
            self.candidate_params.append(dict(request.url.params))
            payload = CandidateResponse(
                candidates=self.candidate_values[: self.k_cap],
                k_cap=self.k_cap,
                truncated=self.truncated,
            )
            body = SERIALIZERS[registration.wire_format].render(ENVELOPE, payload)
            return httpx.Response(
                200,
                text=body,
                headers={
                    "X-Setu-K-Cap": str(payload.k_cap),
                    "X-Setu-Truncated": "true" if payload.truncated else "false",
                },
            )
        parsed = _from_params(request.url.params)
        self.seen_query.append((source_id, parsed))
        stored = self.rows.get((source_id, parsed.relation), ())
        matched = tuple(row for row in stored if _row_matches(dict(row), parsed))
        payload_q = QueryResponse(
            relation=parsed.relation,
            rows=tuple(dict(row) for row in matched),
            matched_row_count=len(matched),
        )
        body = SERIALIZERS[registration.wire_format].render(ENVELOPE, payload_q)
        return httpx.Response(
            200,
            text=body,
            headers={
                "X-Setu-Matched-Rows": str(payload_q.matched_row_count),
                "X-Setu-Truncated": "false",
            },
        )

    def queried_sources(self) -> frozenset[str]:
        return frozenset(sid for sid, _ in self.seen_query)

    def candidate_sources(self) -> frozenset[str]:
        return frozenset(self.seen_candidates)


# ── Distance and blocking ───────────────────────────────────────────────────────


class TestConfusionDistance:
    def test_ocr_pairs_match_the_generator(self) -> None:
        assert OCR_SUBSTITUTIONS == OCR_CONFUSIONS

    def test_one_ocr_substitution_costs_zero_point_three(self) -> None:
        assert confusion_distance("ZZ0AAA0001", "ZZ0AAA000I") == pytest.approx(0.3)

    def test_a_non_ocr_substitution_costs_one(self) -> None:
        assert confusion_distance("ZZ0AAA0001", "ZZ0AAA0003") == pytest.approx(1.0)

    def test_four_ocr_substitutions_cost_one_point_two(self) -> None:
        """O/0, I/1, S/5, B/8 — four published pairs, 4 * 0.3 = 1.2 (`§12.1`)."""
        assert confusion_distance("OISBXXXXXX", "0158XXXXXX") == pytest.approx(1.2)

    def test_identical_canonical_forms_are_zero(self) -> None:
        assert confusion_distance("ZZ-0A-AA-0001", "zz 0a aa 0001") == 0.0

    def test_separators_do_not_count_as_edits(self) -> None:
        """`D-025`: distance is on `canon_vrn`, or every hyphen is an edit."""
        assert confusion_distance("ZZ0AAA0001", "ZZ-0A-AA-0001") == 0.0


class TestBlockingKey:
    def test_length_is_canonical_and_state_is_leading_letters(self) -> None:
        request = blocking_key("ZZ 0A OI 15O8")
        assert request is not None
        assert request.plate_length == 10
        assert request.state_code == "ZZ"
        assert set(candidates_params(request)) == {"plate_length", "state_code"}

    def test_ocr_damage_does_not_change_the_block(self) -> None:
        clean = blocking_key(FIXTURE_OCR_CORRUPTED)
        damaged = blocking_key("ZZ0AOI15O8")
        assert clean is not None and damaged is not None
        assert (clean.plate_length, clean.state_code) == (
            damaged.plate_length,
            damaged.state_code,
        )

    def test_a_plate_without_a_state_code_cannot_block(self) -> None:
        assert blocking_key("12") is None


class TestExactPath:
    def test_clean_insured_is_exact_and_does_not_rank(self) -> None:
        assert is_exact_identity(FIXTURE_CLEAN_INSURED)
        result = resolve_identity(FIXTURE_CLEAN_INSURED, candidates=("ZZ-9Z-ZZ-9999",))
        assert result.outcome is IdentityOutcome.RESOLVED
        assert result.path is ResolutionPath.EXACT
        assert result.resolved_vrn == FIXTURE_CLEAN_INSURED
        assert result.fan_out is True
        assert result.candidates[0].distance == 0.0

    def test_an_ocr_damaged_plate_is_not_exact(self, ocr_cases: dict[str, OcrCase]) -> None:
        damaged = ocr_cases[FIXTURE_OCR_CORRUPTED].damaged
        assert not is_exact_identity(damaged)
        assert is_exact_identity(FIXTURE_OCR_CORRUPTED)


class TestCorroboration:
    def test_kinds_pairs_agree(self) -> None:
        for kind in KINDS:
            _make, _model, _variant, _fuel, vehicle_class, body_type, _axles = kind
            assert body_type_agrees(body_type, vehicle_class), kind

    def test_a_unique_close_candidate_without_signals_is_unresolved(self) -> None:
        result = resolve_identity(
            "ZZ0AAA000I",
            candidates=(Plate(FIXTURE_CLEAN_INSURED).hyphenated,),
        )
        assert result.outcome is IdentityOutcome.UNRESOLVED
        assert result.resolved_vrn is None
        assert result.candidates[0].vrn == FIXTURE_CLEAN_INSURED
        assert result.candidates[0].distance == pytest.approx(0.3)

    def test_body_type_alone_is_enough_to_resolve(self) -> None:
        result = resolve_identity(
            "ZZ0AAA000I",
            candidates=(Plate(FIXTURE_CLEAN_INSURED).hyphenated,),
            attributes={
                FIXTURE_CLEAN_INSURED: CandidateAttributes(vehicle_class="LMV")
            },
            sighting=SightingEvidence(body_type="SEDAN"),
        )
        assert result.outcome is IdentityOutcome.RESOLVED
        assert result.resolved_vrn == FIXTURE_CLEAN_INSURED
        assert result.candidates[0].corroboration.fired == ("body_type",)


# ── Named OCR fixtures ──────────────────────────────────────────────────────────


class TestSeededOcrPlates:
    def test_named_ocr_fixture_resolves_to_itself(
        self, corpus: object, ocr_cases: dict[str, OcrCase]
    ) -> None:
        case = ocr_cases[FIXTURE_OCR_CORRUPTED]
        marks, attrs = _rto_universe(corpus)
        result = resolve_identity(
            case.damaged,
            candidates=marks,
            attributes=attrs,
            sighting=_sighting(case),
        )
        assert result.outcome is IdentityOutcome.RESOLVED
        assert result.resolved_vrn == FIXTURE_OCR_CORRUPTED
        assert result.path is ResolutionPath.BLOCKED
        winner = result.candidates[0]
        assert winner.vrn == FIXTURE_OCR_CORRUPTED
        assert winner.distance == pytest.approx(0.3)
        assert winner.corroboration.any_fired
        assert result.fan_out is True

    def test_insufficient_evidence_fixture_is_unresolved(
        self, corpus: object, ocr_cases: dict[str, OcrCase]
    ) -> None:
        case = ocr_cases[FIXTURE_INSUFFICIENT_EVIDENCE]
        assert confusion_distance(case.damaged, case.canon) == pytest.approx(1.2)
        marks, attrs = _rto_universe(corpus)
        result = resolve_identity(
            case.damaged,
            candidates=marks,
            attributes=attrs,
            sighting=_sighting(case),
        )
        assert case.ocr_subs == 4
        assert result.outcome is IdentityOutcome.UNRESOLVED
        assert result.resolved_vrn is None
        assert result.fan_out is False
        nearest = result.candidates[0]
        assert nearest.vrn == FIXTURE_INSUFFICIENT_EVIDENCE
        assert nearest.distance == pytest.approx(1.2)

    def test_every_seeded_ocr_plate_resolves_or_is_ambiguous(
        self, corpus: object, ocr_cases: dict[str, OcrCase]
    ) -> None:
        """Each `ocr_corrupted` cohort plate, named, not counted."""
        marks, attrs = _rto_universe(corpus)
        cohort = list(corpus.fixtures["cohorts"]["ocr_corrupted"])  # type: ignore[attr-defined,index]
        assert FIXTURE_OCR_CORRUPTED in cohort
        assert FIXTURE_INSUFFICIENT_EVIDENCE in cohort
        for canon in cohort:
            case = ocr_cases[canon]
            result = resolve_identity(
                case.damaged,
                candidates=marks,
                attributes=attrs,
                sighting=_sighting(case),
            )
            if canon == FIXTURE_INSUFFICIENT_EVIDENCE:
                assert result.outcome is IdentityOutcome.UNRESOLVED, canon
                continue
            assert result.outcome in {
                IdentityOutcome.RESOLVED,
                IdentityOutcome.AMBIGUOUS,
            }, canon
            held = {row.vrn for row in result.candidates}
            assert canon in held, canon
            if result.outcome is IdentityOutcome.RESOLVED:
                assert result.resolved_vrn == canon
            else:
                assert result.resolved_vrn is None


class TestAmbiguousNeverPicks:
    def test_two_equally_close_candidates_are_both_retained(self) -> None:
        # Observed is not an exact canonical plate, so the blocked path runs.
        # X is not an OCR pair of 1 or 7, so both candidates sit at distance 1.0.
        result = resolve_identity(
            "ZZ0AAA000X",
            candidates=(
                Plate("ZZ0AAA0001").hyphenated,
                Plate("ZZ0AAA0007").hyphenated,
            ),
            attributes={
                "ZZ0AAA0001": CandidateAttributes(vehicle_class="LMV", rto_code="ZZ0A"),
                "ZZ0AAA0007": CandidateAttributes(vehicle_class="LMV", rto_code="ZZ0A"),
            },
            sighting=SightingEvidence(body_type="SEDAN", jurisdiction="ZZ0A"),
        )
        assert result.outcome is IdentityOutcome.AMBIGUOUS
        assert result.resolved_vrn is None
        assert result.fan_out is False
        held = {row.vrn: row.distance for row in result.candidates}
        assert held["ZZ0AAA0001"] == pytest.approx(1.0)
        assert held["ZZ0AAA0007"] == pytest.approx(1.0)
        assert "C§1.4" in result.reason or "never auto-resolves" in result.reason

    def test_outcomes_are_distinct_to_branch_on(self) -> None:
        resolved = resolve_identity(FIXTURE_CLEAN_INSURED)
        ambiguous = resolve_identity(
            "ZZ0AAA000X",
            candidates=("ZZ-0A-AA-0001", "ZZ-0A-AA-0007"),
            attributes={
                "ZZ0AAA0001": CandidateAttributes(vehicle_class="LMV"),
                "ZZ0AAA0007": CandidateAttributes(vehicle_class="LMV"),
            },
            sighting=SightingEvidence(body_type="SEDAN"),
        )
        unresolved = resolve_identity("ZZ0AAA000I")
        assert resolved.outcome is IdentityOutcome.RESOLVED
        assert ambiguous.outcome is IdentityOutcome.AMBIGUOUS
        assert unresolved.outcome is IdentityOutcome.UNRESOLVED
        assert len({resolved.outcome, ambiguous.outcome, unresolved.outcome}) == 3


class TestTruncationIsAmbiguous:
    def test_a_truncated_set_is_ambiguous_even_with_a_unique_best(self) -> None:
        result = resolve_identity(
            "ZZ0AAA000I",
            candidates=(Plate(FIXTURE_CLEAN_INSURED).hyphenated, "ZZ-0A-AA-0099"),
            truncated=True,
            k_cap=25,
            attributes={
                FIXTURE_CLEAN_INSURED: CandidateAttributes(vehicle_class="LMV")
            },
            sighting=SightingEvidence(body_type="SEDAN"),
        )
        assert result.truncated is True
        assert result.outcome is IdentityOutcome.AMBIGUOUS
        assert result.resolved_vrn is None
        assert len(result.candidates) <= 25
        assert result.k_cap == 25


# ── Two-stage fan-out ───────────────────────────────────────────────────────────


class TestTwoStageFanOut:
    def test_ambiguous_identity_does_not_call_the_other_four_sources(self) -> None:
        catalog = _catalog(budget_ms=BUDGET_MS)
        fleet = ResolveFleet(
            catalog,
            candidates=(
                Plate("ZZ0AAA0001").hyphenated,
                Plate("ZZ0AAA0007").hyphenated,
            ),
            rows={
                ("rto", "registration"): (
                    {
                        "registration_mark": Plate("ZZ0AAA0001").hyphenated,
                        "vehicle_class": "LMV",
                        "rto_code": "ZZ0A",
                    },
                    {
                        "registration_mark": Plate("ZZ0AAA0007").hyphenated,
                        "vehicle_class": "LMV",
                        "rto_code": "ZZ0A",
                    },
                )
            },
        )
        fetched = resolve_and_fetch(
            "ZZ0AAA000X",
            catalog,
            DESCRIPTORS,
            transport=httpx.MockTransport(fleet.handle),
            sighting=SightingEvidence(body_type="SEDAN", jurisdiction="ZZ0A"),
        )
        assert fetched.resolution.outcome is IdentityOutcome.AMBIGUOUS
        assert fetched.executed is None
        assert not should_fan_out(fetched.resolution)
        assert fleet.candidate_sources() == {identity_source_id()}
        assert fleet.queried_sources() <= {identity_source_id()}
        assert fetched.sources_called <= {identity_source_id()}
        assert fetched.sources_called.isdisjoint(STAGE_TWO_SOURCES)

    def test_unresolved_identity_does_not_fan_out(self) -> None:
        catalog = _catalog(budget_ms=BUDGET_MS)
        fleet = ResolveFleet(catalog, candidates=())
        fetched = resolve_and_fetch(
            "ZZ0AAA000I",
            catalog,
            DESCRIPTORS,
            transport=httpx.MockTransport(fleet.handle),
        )
        assert fetched.resolution.outcome is IdentityOutcome.UNRESOLVED
        assert fetched.executed is None
        assert fleet.queried_sources().isdisjoint(STAGE_TWO_SOURCES)

    def test_exact_identity_never_calls_candidates(self) -> None:
        catalog = _catalog()
        plate = Plate(FIXTURE_CLEAN_INSURED)
        rows: dict[tuple[str, str], tuple[dict[str, object], ...]] = {}
        for source_id, descriptor in DESCRIPTORS.items():
            spelling = {
                "anpr": plate.spaced,
                "insurance": plate.compact,
                "rto": plate.hyphenated,
                "theft": plate.lower,
                "morth": plate.compact,
            }[source_id]
            for relation in descriptor.shared_key.relations:
                rows[(source_id, relation)] = (
                    {descriptor.shared_key.attribute: spelling},
                )
        fleet = ResolveFleet(catalog, candidates=("should-not-be-asked",), rows=rows)
        fetched = resolve_and_fetch(
            FIXTURE_CLEAN_INSURED,
            catalog,
            DESCRIPTORS,
            transport=httpx.MockTransport(fleet.handle),
        )
        assert fetched.resolution.path is ResolutionPath.EXACT
        assert fetched.resolution.outcome is IdentityOutcome.RESOLVED
        assert fleet.candidate_sources() == frozenset()
        assert fetched.executed is not None
        assert "insurance" in fleet.queried_sources()

    def test_resolved_blocked_identity_fans_out_on_the_canonical_plate(
        self, ocr_cases: dict[str, OcrCase]
    ) -> None:
        case = ocr_cases[FIXTURE_OCR_CORRUPTED]
        catalog = _catalog()
        plate = Plate(case.canon)
        rows: dict[tuple[str, str], tuple[dict[str, object], ...]] = {
            ("rto", "registration"): (
                {
                    "registration_mark": plate.hyphenated,
                    "vehicle_class": case.vehicle_class,
                    "rto_code": case.rto_code,
                },
            )
        }
        for source_id, descriptor in DESCRIPTORS.items():
            spelling = {
                "anpr": plate.spaced,
                "insurance": plate.compact,
                "rto": plate.hyphenated,
                "theft": plate.lower,
                "morth": plate.compact,
            }[source_id]
            key = descriptor.shared_key.attribute
            for relation in descriptor.shared_key.relations:
                existing = dict(rows.get((source_id, relation), ({},))[0])
                existing[key] = spelling
                if source_id == "rto" and relation == "registration":
                    existing["vehicle_class"] = case.vehicle_class
                    existing["rto_code"] = case.rto_code
                rows[(source_id, relation)] = (existing,)
        fleet = ResolveFleet(
            catalog, candidates=(plate.hyphenated,), rows=rows
        )
        fetched = resolve_and_fetch(
            case.damaged,
            catalog,
            DESCRIPTORS,
            transport=httpx.MockTransport(fleet.handle),
            sighting=_sighting(case),
        )
        assert fetched.resolution.outcome is IdentityOutcome.RESOLVED
        assert fetched.resolution.resolved_vrn == FIXTURE_OCR_CORRUPTED
        assert fetched.executed is not None
        assert "insurance" in fleet.queried_sources()
        insurance_reqs = [req for sid, req in fleet.seen_query if sid == "insurance"]
        assert insurance_reqs
        literals = []
        for req in insurance_reqs:
            for pred in req.predicates:
                if isinstance(pred, EqualityPredicate):
                    literals.append(str(pred.value))
                elif isinstance(pred, MembershipPredicate):
                    literals.extend(str(v) for v in pred.values)
        assert plate.compact in literals


class TestSilenceIsNotEmptiness:
    def test_a_silent_rto_is_unresolved_not_an_empty_block(self) -> None:
        catalog = _catalog(budget_ms=BUDGET_MS)
        fleet = ResolveFleet(
            catalog,
            candidates=(Plate(FIXTURE_CLEAN_INSURED).hyphenated,),
            hang_candidates=True,
        )
        fetched = resolve_and_fetch(
            "ZZ0AAA000I",
            catalog,
            DESCRIPTORS,
            transport=httpx.MockTransport(fleet.handle),
            sighting=SightingEvidence(body_type="SEDAN"),
        )
        assert fetched.resolution.outcome is IdentityOutcome.UNRESOLVED
        assert fetched.resolution.anchor_outcome is Outcome.NO_RESPONSE
        assert fetched.resolution.anchor_failure is FailureReason.TIMEOUT
        assert "did not answer" in fetched.resolution.reason
        assert "not an empty" in fetched.resolution.reason
        assert fetched.executed is None
        assert fleet.queried_sources().isdisjoint(STAGE_TWO_SOURCES)

    def test_an_empty_candidate_set_is_answered_nothing(self) -> None:
        result = resolve_identity(
            "ZZ0AAA000I",
            candidates=(),
            anchor_outcome=Outcome.ANSWERED,
        )
        assert result.outcome is IdentityOutcome.UNRESOLVED
        assert result.anchor_outcome is Outcome.ANSWERED
        assert "answered nothing" in result.reason or "no identities" in result.reason

    def test_a_silent_sighting_is_not_a_failed_corroboration(self) -> None:
        result = resolve_identity(
            "ZZ0AAA000I",
            candidates=(Plate(FIXTURE_CLEAN_INSURED).hyphenated,),
            attributes={
                FIXTURE_CLEAN_INSURED: CandidateAttributes(vehicle_class="LMV")
            },
            sighting=SightingEvidence.silent(),
        )
        assert result.outcome is IdentityOutcome.UNRESOLVED
        assert "did not answer" in result.reason
        assert "non-match" in result.reason


class TestCandidateWire:
    def test_json_candidates_round_trip(self) -> None:
        payload = CandidateResponse(
            candidates=(Plate(FIXTURE_OCR_CORRUPTED).hyphenated,),
            k_cap=K_CAP,
            truncated=False,
        )
        text = SERIALIZERS[WireFormat.JSON].render(ENVELOPE, payload)
        parsed = parse_candidates(text, WireFormat.JSON)
        assert parsed == payload

    def test_csv_candidates_read_k_cap_from_outside_the_body(self) -> None:
        payload = CandidateResponse(
            candidates=("zz0aaa0001", "zz0aaa0002"),
            k_cap=25,
            truncated=True,
        )
        text = SERIALIZERS[WireFormat.CSV].render(ENVELOPE, payload)
        parsed = parse_candidates(text, WireFormat.CSV, k_cap=25, truncated=True)
        assert parsed.candidates == payload.candidates
        assert parsed.k_cap == 25
        assert parsed.truncated is True


# ── Owner identity `§12.2` ──────────────────────────────────────────────────────


class TestOwnerIdentity:
    def test_dual_owner_vehicles_match_on_owner_id(self, corpus: object) -> None:
        by_canon = {v.canon: v for v in corpus.vehicles}  # type: ignore[attr-defined]
        left = by_canon[FIXTURE_OWNER_WITH_TWO_VEHICLES]
        right = by_canon[FIXTURE_OWNER_WITH_TWO_VEHICLES_B]
        match = resolve_owner_by_id(left.owner_id, right.owner_id)
        assert match.matched
        assert match.method == "owner_id"
        assert match.owner_id == left.owner_id

    def test_scrapped_fixture_matches_morth_on_concat_name(self, corpus: object) -> None:
        vehicle = next(
            v
            for v in corpus.vehicles  # type: ignore[attr-defined]
            if v.canon == FIXTURE_SCRAPPED_STILL_SIGHTED
        )
        match = resolve_owner_by_concat_name(
            vehicle.full_name, vehicle.first_name, vehicle.last_name
        )
        assert match.matched
        assert match.method == "concat_name"
        assert match.morth_concat == vehicle.full_name

    def test_concat_name_is_case_and_space_insensitive(self) -> None:
        match = resolve_owner_by_concat_name("Rahul Sharma", "  rahul", "SHARMA")
        assert match.matched

    def test_a_different_person_does_not_match(self) -> None:
        match = resolve_owner_by_concat_name("Rahul Sharma", "Anita", "Verma")
        assert not match.matched


# ── Owner check CLI ─────────────────────────────────────────────────────────────


class TestOwnerCheckCli:
    def test_named_ocr_plate_resolves_with_distance_and_signals(
        self, ocr_cases: dict[str, OcrCase]
    ) -> None:
        case = ocr_cases[FIXTURE_OCR_CORRUPTED]
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "src.mediator.resolve",
                case.damaged,
                "--against",
                Plate(case.canon).hyphenated,
                "--body-type",
                case.body_type,
                "--vehicle-class",
                case.vehicle_class,
                "--jurisdiction",
                case.jurisdiction,
                "--rto-code",
                case.rto_code,
            ],
            cwd=APP,
            check=True,
            capture_output=True,
            text=True,
        )
        out = proc.stdout
        assert "RESOLVED" in out
        assert FIXTURE_OCR_CORRUPTED in out
        assert "d=0.3" in out
        assert "body_type" in out or "jurisdiction" in out
        assert "fan_out     true" in out

    def test_two_equal_candidates_print_ambiguous_and_both_plates(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "src.mediator.resolve",
                "ZZ0AAA000X",
                "--against",
                "ZZ-0A-AA-0001",
                "--against",
                "ZZ-0A-AA-0007",
                "--body-type",
                "SEDAN",
                "--vehicle-class",
                "LMV",
            ],
            cwd=APP,
            capture_output=True,
            text=True,
        )
        out = proc.stdout
        assert "identity    AMBIGUOUS" in out
        assert "ZZ0AAA0001" in out
        assert "ZZ0AAA0007" in out
        assert "resolved    (none)" in out
        assert "fan_out     false" in out
        rendered = format_resolution(
            resolve_identity(
                "ZZ0AAA000X",
                candidates=("ZZ-0A-AA-0001", "ZZ-0A-AA-0007"),
            )
        )
        assert "AMBIGUOUS" in rendered

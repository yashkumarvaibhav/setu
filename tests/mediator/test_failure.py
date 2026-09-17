"""Source failure, completeness, and degraded answers (`SETU-0036`, `§16`, `§14.4`).

The failure matrix is the acceptance criterion `§14.4` wrote down: each of the five
sources stopped independently, with the verdict, completeness and named-missing-source
that the matrix requires. Pruning is not an outage. Blocked is not empty.

Assertions use named `§6.2` fixtures, never a row count.
"""

from __future__ import annotations

import ast
import asyncio
import importlib.util
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from common.descriptor import SourceDescriptor
from common.query import (
    Cell,
    EqualityPredicate,
    MembershipPredicate,
    Predicate,
    QueryRequest,
    QueryResponse,
    RangePredicate,
)
from common.result import Answered, FailureReason, NoResponse, Outcome
from common.verdict import REQUIRED_SOURCE_MATRIX, OutageEffect, VehicleVerdict, effect_of_outage
from common.vocabulary import WireFormat
from mediator.catalog import SourceCatalog, SourceRegistration
from mediator.drift import (
    ChangeKind,
    SchemaDriftError,
    inspect_source,
    report,
    rules_from_views,
)
from mediator.envelope import assemble_from_fusion
from mediator.evaluate import evaluate_query
from mediator.execute import SourceState
from mediator.normalize import canon_vrn
from mediator.plan import Disposition, plan_query
from mediator.query import Q2_UNINSURED_SIGHTED, Q3_ADVERSE_ON_ROAD
from mediator.reformulate import q1_for_vrn
from mediator.session import open_session, session_from_results
from mediator.verdict import completeness_of, decide_from_fusion, format_verdict
from sources.generator import (
    FIXTURE_CLEAN_INSURED,
    FIXTURE_NEVER_INSURED,
    FIXTURE_SCRAPPED_STILL_SIGHTED,
    generate_corpus,
)
from sources.generator.build import Corpus
from wrappers.anpr import DESCRIPTOR as ANPR
from wrappers.insurance import DESCRIPTOR as INSURANCE
from wrappers.morth import DESCRIPTOR as MORTH
from wrappers.rto import DESCRIPTOR as RTO
from wrappers.serialize import SERIALIZERS, Envelope
from wrappers.theft import DESCRIPTOR as THEFT

APP = Path(__file__).resolve().parents[2]
AT = datetime(2026, 9, 3, tzinfo=UTC)
ENVELOPE = Envelope("test", "1", "2026-09-04T00:00:00Z")
HANG_S = 5.0
BUDGET_MS = 250

_spec = importlib.util.spec_from_file_location(
    "setu_test_verdict", Path(__file__).with_name("test_verdict.py")
)
assert _spec is not None and _spec.loader is not None
_verdict_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_verdict_mod)
DESCRIPTORS: dict[str, SourceDescriptor] = _verdict_mod.DESCRIPTORS
input_for = _verdict_mod.input_for
_silence = _verdict_mod._silence


@pytest.fixture(scope="module")
def corpus() -> Corpus:
    return generate_corpus()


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
            body = value[len("range:") :]
            lower, _, upper = body.partition("..")
            predicates.append(
                RangePredicate(
                    attribute=key,
                    lower=lower or None,
                    upper=upper or None,
                )
            )
        else:
            predicates.append(EqualityPredicate(attribute=key, value=value))
    return QueryRequest(relation=relation, predicates=tuple(predicates))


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


class FakeFleet:
    """A five-source wrapper fleet the failure matrix can hang without engines."""

    def __init__(
        self,
        catalog: SourceCatalog,
        rows: dict[tuple[str, str], tuple[dict[str, Cell], ...]] | None = None,
        hang: frozenset[str] | None = None,
    ) -> None:
        self.catalog = catalog
        self.by_port = {
            int(item.base_url.rsplit(":", 1)[1]): item for item in catalog.registrations
        }
        self.rows = rows or {}
        self.hang = hang or frozenset()
        self.seen: list[tuple[str, QueryRequest]] = []

    async def handle(self, request: httpx.Request) -> httpx.Response:
        port = request.url.port
        if port is None or port not in self.by_port:
            return httpx.Response(404, text="unknown port")
        registration = self.by_port[port]
        source_id = registration.source_id
        parsed = _from_params(request.url.params)
        self.seen.append((source_id, parsed))
        if source_id in self.hang:
            await asyncio.sleep(HANG_S)
        payload_rows = self.rows.get((source_id, parsed.relation), ())
        payload = QueryResponse(
            relation=parsed.relation,
            rows=tuple(dict(row) for row in payload_rows),
            matched_row_count=len(payload_rows),
        )
        body = SERIALIZERS[registration.wire_format].render(ENVELOPE, payload)
        headers = {
            "X-Setu-Matched-Rows": str(payload.matched_row_count),
            "X-Setu-Truncated": "false",
        }
        return httpx.Response(200, text=body, headers=headers)

    def called_sources(self) -> frozenset[str]:
        return frozenset(sid for sid, _ in self.seen)


def _cell(value: object) -> Cell:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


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


def _row_cells(row: Mapping[str, Any]) -> dict[str, Cell]:
    out: dict[str, Cell] = {}
    for key, value in row.items():
        if isinstance(value, dict):
            continue
        if isinstance(value, list):
            continue
        out[key] = _cell(value)
    return out


def fleet_rows_for(corpus: Corpus, vrn: str) -> dict[tuple[str, str], tuple[dict[str, Cell], ...]]:
    """One vehicle's rows, shaped for the fake wrapper fleet."""
    want = canon_vrn(vrn)

    def keyed(row: Mapping[str, Any], attribute: str) -> bool:
        value = row.get(attribute)
        return value is not None and canon_vrn(str(value)) == want

    reads = [row for row in corpus.plate_reads if keyed(row, "plate_text")]
    registrations = [row for row in corpus.registrations if keyed(row, "registration_mark")]
    owner_ids = {row["owner_id"] for row in registrations}
    owners = [row for row in corpus.owners if row["owner_id"] in owner_ids]
    fitness = [row for row in corpus.fitness if keyed(row, "registration_mark")]
    hypo = [row for row in corpus.hypothecation if keyed(row, "registration_mark")]
    policies = [row for row in corpus.policies if keyed(row, "vehicle_regn")]
    insurer_codes = {row["insurer_code"] for row in policies}
    insurers = [row for row in corpus.insurers if row["insurer_code"] in insurer_codes]
    thefts = [row for row in corpus.theft_reports if keyed(row, "veh_reg_num")]
    scraps = [row for row in corpus.scrappage if keyed(row, "veh_reg_num")]
    cases = [_flatten_case(row) for row in corpus.enforcement_cases if keyed(row, "vehicle_id")]
    obs_ids = {row["read_id"] for row in reads}
    observed = [row for row in corpus.observed_vehicle if row["read_id"] in obs_ids]
    cam_ids = {row["camera_id"] for row in reads}
    cameras = [row for row in corpus.cameras if row["camera_id"] in cam_ids]
    packed: dict[tuple[str, str], tuple[dict[str, Cell], ...]] = {
        ("rto", "registration"): tuple(_row_cells(row) for row in registrations),
        ("rto", "owner"): tuple(_row_cells(row) for row in owners),
        ("rto", "fitness"): tuple(_row_cells(row) for row in fitness),
        ("rto", "hypothecation"): tuple(_row_cells(row) for row in hypo),
        ("insurance", "policy"): tuple(_row_cells(row) for row in policies),
        ("insurance", "insurer"): tuple(_row_cells(row) for row in insurers),
        ("anpr", "plate_reads"): tuple(_row_cells(row) for row in reads),
        ("anpr", "observed_vehicle"): tuple(_row_cells(row) for row in observed),
        ("anpr", "cameras"): tuple(_row_cells(row) for row in cameras),
        ("theft", "theft_report"): tuple(_row_cells(row) for row in thefts),
        ("theft", "scrappage"): tuple(_row_cells(row) for row in scraps),
        ("morth", "enforcement_case"): tuple(cases),
    }
    return packed


def _evaluate(
    corpus: Corpus,
    vrn: str,
    *,
    hang: frozenset[str] | None = None,
) -> Any:
    catalog = _catalog(budget_ms=BUDGET_MS)
    fleet = FakeFleet(catalog, rows=fleet_rows_for(corpus, vrn), hang=hang)
    return evaluate_query(
        q1_for_vrn(vrn),
        catalog,
        DESCRIPTORS,
        transport=httpx.MockTransport(fleet.handle),
    ), fleet


def _renamed(descriptor: SourceDescriptor, relation: str, old: str, new: str) -> SourceDescriptor:
    payload = descriptor.model_dump()
    for rel in payload["relations"]:
        if rel["name"] != relation:
            continue
        for attribute in rel["attributes"]:
            if attribute["name"] == old:
                attribute["name"] = new
        rel["primary_key"] = [new if key == old else key for key in rel["primary_key"]]
    if payload["shared_key"]["attribute"] == old:
        payload["shared_key"]["attribute"] = new
    return SourceDescriptor.model_validate(payload)


class TestRequiredMatrixIsTheOnlyJudge:
    def test_matrix_covers_five_sources_and_three_effects(self) -> None:
        assert set(REQUIRED_SOURCE_MATRIX) == {"rto", "insurance", "theft", "anpr", "morth"}
        assert effect_of_outage("rto") is OutageEffect.INSUFFICIENT_EVIDENCE
        assert effect_of_outage("anpr") is OutageEffect.COMPLETENESS_ONLY
        assert effect_of_outage("morth") is OutageEffect.ACTION_BLOCKED


class TestFailureMatrix:
    """Each source stopped independently, against `FIXTURE_CLEAN_INSURED` unless noted."""

    @pytest.mark.parametrize("source_id", ["rto", "insurance", "theft"])
    def test_critical_outage_is_insufficient_evidence(self, corpus: Corpus, source_id: str) -> None:
        live = decide_from_fusion(input_for(corpus, FIXTURE_CLEAN_INSURED))
        assert live.verdict is VehicleVerdict.INSURED
        assert live.completeness == 1.0
        assert live.partial is False
        dead = decide_from_fusion(_silence(corpus, FIXTURE_CLEAN_INSURED, source_id))
        assert dead.verdict is VehicleVerdict.INSUFFICIENT_EVIDENCE
        assert source_id in dead.reason
        assert source_id in dead.missing_required
        assert source_id in dead.failed_sources
        assert dead.partial is True
        assert dead.completeness == pytest.approx(0.8)
        assert dead.completeness < live.completeness
        rendered = format_verdict(dead)
        assert "PARTIAL" in rendered
        assert "no response" in rendered.lower()
        assert source_id in rendered

    def test_anpr_outage_lowers_completeness_only(self, corpus: Corpus) -> None:
        live = decide_from_fusion(input_for(corpus, FIXTURE_CLEAN_INSURED))
        dead = decide_from_fusion(_silence(corpus, FIXTURE_CLEAN_INSURED, "anpr"))
        assert dead.verdict is VehicleVerdict.INSURED
        assert dead.verdict is live.verdict
        assert dead.completeness == pytest.approx(0.8)
        assert dead.completeness < live.completeness
        assert dead.partial is True
        assert "anpr" in dead.failed_sources
        assert "anpr" not in dead.missing_required
        assert dead.action_blocked is False

    def test_morth_outage_blocks_action_and_leaves_the_verdict(self, corpus: Corpus) -> None:
        live = decide_from_fusion(input_for(corpus, FIXTURE_NEVER_INSURED))
        dead = decide_from_fusion(_silence(corpus, FIXTURE_NEVER_INSURED, "morth"))
        assert live.verdict is VehicleVerdict.UNINSURED
        assert dead.verdict is VehicleVerdict.UNINSURED
        assert dead.action_blocked is True
        assert dead.partial is True
        assert "morth" in dead.failed_sources
        assert dead.completeness == pytest.approx(0.8)
        rendered = format_verdict(dead)
        assert "action blocked" in rendered.lower()
        assert "PARTIAL" in rendered


class TestPruningIsNotAnOutage:
    def test_pruned_insurance_does_not_depress_completeness_or_yield_ie(
        self, corpus: Corpus
    ) -> None:
        fusion = input_for(corpus, FIXTURE_SCRAPPED_STILL_SIGHTED)
        live = decide_from_fusion(fusion)
        pruned = decide_from_fusion(
            fusion,
            pruned={"insurance": "not asked — Q3 has no InsuranceCover (§14.4)"},
        )
        assert live.completeness == 1.0
        assert pruned.completeness == 1.0
        assert pruned.verdict is VehicleVerdict.STOLEN_OR_SCRAPPED
        assert pruned.verdict is not VehicleVerdict.INSUFFICIENT_EVIDENCE
        assert pruned.partial is False
        assert "insurance" not in pruned.missing_required
        assert "insurance" not in pruned.failed_sources
        envelope = assemble_from_fusion(
            fusion,
            mapping_set_version="test-set",
            pruned={"insurance": "not asked — Q3 has no InsuranceCover (§14.4)"},
        ).response
        assert envelope.was_pruned("insurance")
        assert not envelope.did_not_answer("insurance")
        assert completeness_of(envelope) == 1.0

    def test_q3_plan_prunes_insurance_before_any_dispatch(self) -> None:
        plan = plan_query(Q3_ADVERSE_ON_ROAD, DESCRIPTORS, _catalog().registrations)
        assert plan.intent("insurance").disposition is Disposition.PRUNED
        assert "not asked" in plan.intent("insurance").reason
        assert "§14.4" in plan.intent("insurance").reason


class TestDegradedThreeSixty:
    def test_theft_outage_still_renders_registration_owner_insurance_sightings(
        self, corpus: Corpus
    ) -> None:
        fusion = _silence(corpus, FIXTURE_SCRAPPED_STILL_SIGHTED, "theft")
        response = assemble_from_fusion(fusion, mapping_set_version="test-set")
        document = decide_from_fusion(fusion)
        assert document.verdict is VehicleVerdict.INSUFFICIENT_EVIDENCE
        assert document.verdict is not VehicleVerdict.INSURED
        assert document.verdict is not VehicleVerdict.STOLEN_OR_SCRAPPED
        assert document.partial is True
        assert "theft" in document.failed_sources
        assert response.vehicle
        assert "make" in response.vehicle
        assert response.owner
        assert response.cover is not None or response.policies
        assert response.policies
        assert response.sightings
        assert response.response.did_not_answer("theft")
        assert not response.response.answered_nothing("theft")
        rendered = format_verdict(document)
        assert "PARTIAL" in rendered
        assert "theft" in rendered
        assert "no response" in rendered.lower()

    def test_a_failed_source_is_never_an_empty_result(self, corpus: Corpus) -> None:
        fusion = _silence(corpus, FIXTURE_CLEAN_INSURED, "insurance")
        response = assemble_from_fusion(fusion, mapping_set_version="test-set")
        assert response.cover is None
        assert response.response.did_not_answer("insurance")
        assert not response.response.answered_nothing("insurance")
        failed = {item.source_id for item in response.response.sources_failed}
        empty = set(response.response.sources_answered_empty)
        assert failed & empty == set()


class TestBlockedIsNotEmpty:
    def test_anpr_timeout_blocks_insurance_on_q2_and_does_not_call_it_empty(
        self, corpus: Corpus
    ) -> None:
        catalog = _catalog(budget_ms=BUDGET_MS)
        fleet = FakeFleet(
            catalog,
            rows=fleet_rows_for(corpus, FIXTURE_CLEAN_INSURED),
            hang=frozenset({"anpr"}),
        )
        evaluation = evaluate_query(
            Q2_UNINSURED_SIGHTED,
            catalog,
            DESCRIPTORS,
            transport=httpx.MockTransport(fleet.handle),
        )
        executed = evaluation.executed
        assert executed.report("anpr").outcome is Outcome.NO_RESPONSE
        assert executed.report("insurance").state is SourceState.BLOCKED
        assert "insurance" not in fleet.called_sources()
        assert "insurance" not in executed.failed_ids
        assert "insurance" not in executed.pruned_ids
        assert not isinstance(executed.result("insurance", "policy"), Answered)


class TestNoRetryNoCacheAsLive:
    def test_a_hung_source_is_asked_once_per_relation_not_retried(self, corpus: Corpus) -> None:
        _evaluation, fleet = _evaluate(corpus, FIXTURE_CLEAN_INSURED, hang=frozenset({"insurance"}))
        relations = [req.relation for sid, req in fleet.seen if sid == "insurance"]
        assert relations, "insurance must be asked so the timeout is a query fact"
        assert len(relations) == len(set(relations))

    def test_execute_has_no_retry_loop(self) -> None:
        tree = ast.parse((APP / "src" / "mediator" / "execute.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.While):
                raise AssertionError("execute.py has a while-loop; §16.1 forbids retry-into-stall")

    def test_stale_descriptor_is_not_treated_as_live(self) -> None:
        catalog = SourceCatalog(
            registrations=(
                SourceRegistration("insurance", "http://127.0.0.1:1", INSURANCE.wire_format),
            )
        )
        from mediator.catalog import CachedDescriptor

        catalog.cache["insurance"] = CachedDescriptor(
            descriptor=INSURANCE, fetched_at=AT, stale=True
        )
        silent = NoResponse(
            source_id="insurance",
            retrieved_at=AT,
            latency_ms=5.0,
            reason=FailureReason.TIMEOUT,
            detail="budget expired",
        )
        session = session_from_results(
            catalog,
            {"insurance": INSURANCE},
            {"insurance": silent},
        )
        assert session.treats_as_live("insurance") is False
        assert "insurance" in session.unavailable
        cached = catalog.descriptor_of("insurance")
        assert cached is not None and cached.stale is True


class TestSessionDriftNamesRealRules:
    def test_gav_rules_include_the_ids_p02_could_only_stand_in(self) -> None:
        rules = rules_from_views()
        ids = {rule.rule_id for rule in rules}
        assert "MR-011" in ids
        assert "MR-012" in ids
        assert "MR-004" in ids
        assert "MR-001" in ids
        assert "MR-030" in ids
        insurance = [rule for rule in rules if rule.rule_id == "MR-011"]
        assert insurance[0].source_id == "insurance"
        assert insurance[0].attribute == "pol_status"

    def test_renaming_pol_status_breaks_mr011_loudly(self) -> None:
        after = _renamed(INSURANCE, "policy", "pol_status", "policy_state")
        inspection = inspect_source(INSURANCE, after, rules_from_views())
        broken_ids = [item.rule.rule_id for item in inspection.broken]
        assert "MR-011" in broken_ids
        assert "MR-012" not in broken_ids
        assert inspection.loud is True
        text = report(inspection.changes, inspection.broken)
        assert "MR-011" in text
        assert "SCHEMA DRIFT" in text
        with pytest.raises(SchemaDriftError, match="MR-011") as caught:
            inspection.raise_if_broken()
        assert "MR-011" in str(caught.value)

    def test_identical_descriptors_are_quiet(self) -> None:
        inspection = inspect_source(RTO, RTO, rules_from_views())
        assert inspection.changes == ()
        assert inspection.broken == ()
        inspection.raise_if_broken()

    def test_open_session_raises_when_a_live_descriptor_drops_a_mapped_attribute(self) -> None:
        after = _renamed(INSURANCE, "policy", "pol_status", "policy_state")
        catalog = SourceCatalog(registrations=())
        answered = Answered(
            source_id="insurance",
            retrieved_at=AT,
            latency_ms=1.0,
            payload=after,
        )
        with pytest.raises(SchemaDriftError, match="MR-011"):
            session_from_results(
                catalog,
                {"insurance": INSURANCE},
                {"insurance": answered},
            )


class TestEvaluatePipeline:
    def test_clean_insured_through_the_fake_fleet_is_insured(self, corpus: Corpus) -> None:
        evaluation, fleet = _evaluate(corpus, FIXTURE_CLEAN_INSURED)
        assert evaluation.verdict.verdict is VehicleVerdict.INSURED
        assert evaluation.verdict.completeness == 1.0
        assert evaluation.verdict.partial is False
        assert evaluation.response.vehicle
        assert evaluation.response.policies
        assert fleet.called_sources() >= {"rto", "insurance", "anpr", "theft", "morth"}

    def test_hanging_theft_on_scrapped_is_partial_insufficient_not_insured(
        self, corpus: Corpus
    ) -> None:
        evaluation, fleet = _evaluate(
            corpus, FIXTURE_SCRAPPED_STILL_SIGHTED, hang=frozenset({"theft"})
        )
        document = evaluation.verdict
        assert document.verdict is VehicleVerdict.INSUFFICIENT_EVIDENCE
        assert document.verdict is not VehicleVerdict.INSURED
        assert document.partial is True
        assert "theft" in document.failed_sources
        assert evaluation.response.vehicle
        assert evaluation.response.owner
        assert evaluation.response.policies
        assert evaluation.response.sightings
        assert evaluation.executed.report("theft").outcome is Outcome.NO_RESPONSE
        assert evaluation.executed.report("rto").outcome is Outcome.ANSWERED
        assert not isinstance(evaluation.executed.result("theft", "theft_report"), Answered)
        relations = [req.relation for sid, req in fleet.seen if sid == "theft"]
        assert len(relations) == len(set(relations))
        rendered = format_verdict(document)
        assert "PARTIAL" in rendered
        assert "theft" in rendered

    def test_hanging_anpr_keeps_the_insured_verdict(self, corpus: Corpus) -> None:
        evaluation, _fleet = _evaluate(corpus, FIXTURE_CLEAN_INSURED, hang=frozenset({"anpr"}))
        assert evaluation.verdict.verdict is VehicleVerdict.INSURED
        assert evaluation.verdict.completeness < 1.0
        assert evaluation.verdict.partial is True
        assert "anpr" in evaluation.verdict.failed_sources
        assert evaluation.response.policies

    def test_plan_carries_the_catalog_budget(self) -> None:
        catalog = _catalog(budget_ms=1500)
        plan = plan_query(q1_for_vrn(FIXTURE_CLEAN_INSURED), DESCRIPTORS, catalog.registrations)
        for intent in plan.sources:
            if intent.disposition is Disposition.SCHEDULED:
                assert intent.budget_ms == 1500


class TestOpenSessionWiring:
    def test_open_session_with_matching_descriptors_is_quiet(self) -> None:
        descriptors = {
            "anpr": ANPR,
            "insurance": INSURANCE,
            "morth": MORTH,
            "rto": RTO,
            "theft": THEFT,
        }

        def handler(request: httpx.Request) -> httpx.Response:
            port = request.url.port
            by_port = {7101: ANPR, 7102: INSURANCE, 7103: RTO, 7104: THEFT, 7105: MORTH}
            if port is None or port not in by_port:
                return httpx.Response(404, text="unknown")
            descriptor = by_port[port]
            if not str(request.url.path).endswith("/descriptor"):
                return httpx.Response(404, text="not descriptor")
            body = SERIALIZERS[descriptor.wire_format].render(ENVELOPE, descriptor)
            return httpx.Response(200, text=body)

        catalog = SourceCatalog(
            registrations=_catalog().registrations,
            client=httpx.Client(transport=httpx.MockTransport(handler)),
        )
        session = open_session(catalog, descriptors)
        assert session.unavailable == {}
        for source_id in descriptors:
            assert session.treats_as_live(source_id) is True
        assert "MR-011" in {rule.rule_id for rule in rules_from_views()}

    def test_change_kind_attribute_dropped_is_breaking(self) -> None:
        assert ChangeKind.ATTRIBUTE_DROPPED.value == "ATTRIBUTE_DROPPED"


def test_four_machine_addresses_preserve_insurance_outage_semantics(
    tmp_path: Path,
    corpus: Corpus,
) -> None:
    from manage.deployment import join_team

    (tmp_path / "config").mkdir()
    (tmp_path / "config/services.toml").write_text((APP / "config/services.toml").read_text())
    peers = {
        "yash": "100.80.0.1",
        "pinaksh": "100.80.0.2",
        "harsha": "100.80.0.3",
        "priyanshu": "100.80.0.4",
    }
    join_team(tmp_path, "yash", peers)
    catalog = SourceCatalog.from_app(tmp_path)
    fleet = FakeFleet(catalog, rows=fleet_rows_for(corpus, FIXTURE_CLEAN_INSURED))
    hosts: set[str] = set()
    insurance_available = True

    async def handle(request: httpx.Request) -> httpx.Response:
        hosts.add(request.url.host)
        if request.url.host == peers["pinaksh"] and not insurance_available:
            raise httpx.ConnectError("insurance peer offline", request=request)
        return await fleet.handle(request)

    transport = httpx.MockTransport(handle)
    live = evaluate_query(
        q1_for_vrn(FIXTURE_CLEAN_INSURED), catalog, DESCRIPTORS, transport=transport
    )
    assert live.verdict is not None
    assert live.verdict.verdict is VehicleVerdict.INSURED
    assert hosts == set(peers.values())
    insurance_available = False
    dead = evaluate_query(
        q1_for_vrn(FIXTURE_CLEAN_INSURED), catalog, DESCRIPTORS, transport=transport
    )
    assert dead.verdict is not None
    assert dead.verdict.verdict is VehicleVerdict.INSUFFICIENT_EVIDENCE
    assert "insurance" in dead.verdict.failed_sources
    assert "insurance" in dead.verdict.missing_required
    assert "127.0.0.1" not in hosts

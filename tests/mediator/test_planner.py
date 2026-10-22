"""Planner — prune, order, parallel dispatch, budgets (`SETU-0030`, `§10.3`, `§16.1`).

Assertions are against named `§6.2` fixtures and against the four `§10.5` queries,
never against a row count. The load-bearing cases:

* Q3 prunes insurance and records why (`§10.3`, `§14.4`).
* Q4 resolves identity at rto before fanning out.
* Q2's unfolded insurance subquery is unrestricted; the plan must not dispatch it
  that way (`§14.2`).
* Five independent sources run near the slowest, not the sum.
* A hung source is `NO_RESPONSE` inside its budget, never `ANSWERED_EMPTY`.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from common.query import (
    MAX_IN_VALUES,
    EqualityPredicate,
    MembershipPredicate,
    Predicate,
    QueryRequest,
    QueryResponse,
    RangePredicate,
)
from common.result import AnsweredEmpty, FailureReason, NoResponse, Outcome
from common.vocabulary import WireFormat
from mediator.catalog import SourceCatalog, SourceRegistration
from mediator.execute import (
    SourceState,
    bind_identity_batches,
    format_executed_plan,
    run_execute,
)
from mediator.plan import (
    CallRole,
    Disposition,
    format_query_plan,
    identity_source_id,
    plan_query,
)
from mediator.query import (
    Q1_VEHICLE_360,
    Q1_VRN,
    Q2_UNINSURED_SIGHTED,
    Q3_ADVERSE_ON_ROAD,
    Q4_OWNER_FLEET,
)
from mediator.reformulate import q1_for_vrn, reformulate, render_plate
from sources.generator import (
    FIXTURE_CLEAN_INSURED,
    FIXTURE_OWNER_WITH_TWO_VEHICLES,
    FIXTURE_OWNER_WITH_TWO_VEHICLES_B,
    FIXTURE_SCRAPPED_STILL_SIGHTED,
)
from wrappers.anpr import DESCRIPTOR as ANPR
from wrappers.insurance import DESCRIPTOR as INSURANCE
from wrappers.morth import DESCRIPTOR as MORTH
from wrappers.rto import DESCRIPTOR as RTO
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
DELAY_S = 0.08
HANG_S = 5.0
BUDGET_MS = 250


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


def _plate(source_id: str, canon: str) -> str:
    return render_plate(canon, DESCRIPTORS[source_id].shared_key.plate_format)


def _key_rows(canon: str) -> dict[tuple[str, str], tuple[dict[str, object], ...]]:
    rows: dict[tuple[str, str], tuple[dict[str, object], ...]] = {}
    for source_id, descriptor in DESCRIPTORS.items():
        plate = _plate(source_id, canon)
        for relation in descriptor.shared_key.relations:
            rows[(source_id, relation)] = ({descriptor.shared_key.attribute: plate},)
    return rows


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


class FakeFleet:
    """A five-source wrapper fleet the planner can dispatch against without engines."""

    def __init__(
        self,
        catalog: SourceCatalog,
        rows: dict[tuple[str, str], tuple[dict[str, object], ...]] | None = None,
        delays: dict[str, float] | None = None,
        hang: frozenset[str] | None = None,
    ) -> None:
        self.catalog = catalog
        self.by_port = {
            int(item.base_url.rsplit(":", 1)[1]): item for item in catalog.registrations
        }
        self.rows = rows or {}
        self.delays = delays or {}
        self.hang = hang or frozenset()
        self.seen: list[tuple[str, QueryRequest]] = []

    async def handle(self, request: httpx.Request) -> httpx.Response:
        port = request.url.port
        if port is None or port not in self.by_port:
            return httpx.Response(404, text="unknown port")
        registration = self.by_port[port]
        source_id = registration.source_id
        if source_id in self.hang:
            await asyncio.sleep(HANG_S)
        delay = self.delays.get(source_id)
        if delay:
            await asyncio.sleep(delay)
        parsed = _from_params(request.url.params)
        self.seen.append((source_id, parsed))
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

    def called(self, source_id: str) -> tuple[QueryRequest, ...]:
        return tuple(req for sid, req in self.seen if sid == source_id)

    def called_sources(self) -> frozenset[str]:
        return frozenset(sid for sid, _ in self.seen)


def _run(query, catalog: SourceCatalog, fleet: FakeFleet):
    plan = plan_query(query, DESCRIPTORS, catalog.registrations)
    return run_execute(
        plan, catalog, DESCRIPTORS, transport=httpx.MockTransport(fleet.handle)
    )


class TestPruning:
    @pytest.mark.parametrize("plate", ["RJ14CV0002", "MH12A1234", "UP16ABC1234",
                                      "22BH1234AB", "22BH1234A"])
    def test_common_shape_query_retrieves_compact_native_row(self, plate: str) -> None:
        catalog = _catalog()

        class CompactRtoFleet(FakeFleet):
            async def handle(self, request: httpx.Request) -> httpx.Response:
                if (
                    request.url.port == 7103
                    and request.url.params.get("relation") == "registration"
                ):
                    parsed = _from_params(request.url.params)
                    assert any(
                        isinstance(p, MembershipPredicate) and plate in p.values
                        for p in parsed.predicates
                    )
                return await super().handle(request)

        fleet = CompactRtoFleet(catalog, rows={
            ("rto", "registration"): ({"registration_mark": plate},),
        })
        executed = _run(q1_for_vrn(plate), catalog, fleet)
        result = executed.result("rto", "registration")
        assert result is not None
        assert result.payload.rows[0]["registration_mark"] == plate

    @pytest.mark.parametrize(("prefix", "suffix"), [("RJ14CV", ""), ("MH12A", ""),
                                                    ("UP16ABC", ""), ("22BH", "AB")])
    def test_common_shape_identity_fanout_respects_membership_cap(self, prefix, suffix):
        plates = tuple(f"{prefix}{n:04d}{suffix}" for n in range(MAX_IN_VALUES))
        batches = bind_identity_batches(
            QueryRequest(relation="policy"), "insurance", plates, DESCRIPTORS
        )
        literals = set()
        assert len(batches) == 4
        for batch in batches:
            member = batch.predicates[0]
            assert isinstance(member, MembershipPredicate)
            assert len(member.values) <= MAX_IN_VALUES
            literals.update(member.values)
        assert set(plates) <= literals

    def test_q3_prunes_insurance_and_records_the_reason(self) -> None:
        plan = plan_query(Q3_ADVERSE_ON_ROAD, DESCRIPTORS, _registrations())
        assert plan.pruned_ids >= {"insurance"}
        assert "insurance" not in plan.scheduled_ids
        reason = plan.intent("insurance").reason
        assert plan.intent("insurance").disposition is Disposition.PRUNED
        assert "not asked" in reason
        assert "InsuranceCover" not in Q3_ADVERSE_ON_ROAD.relations
        assert "§14.2" in reason
        rendered = format_query_plan(plan)
        assert "PRUNED" in rendered
        assert "insurance" in rendered
        assert "not asked" in rendered

    def test_q3_calls_theft_and_anpr_only(self) -> None:
        plan = plan_query(Q3_ADVERSE_ON_ROAD, DESCRIPTORS, _registrations())
        assert plan.scheduled_ids == {"theft", "anpr"}
        assert plan.pruned_ids == {"insurance", "rto", "morth"}
        assert {call.source_id for call in plan.wave_entries(0)} == {"theft"}
        assert {call.source_id for call in plan.wave_entries(1)} == {"anpr"}

    def test_q1_prunes_nobody(self) -> None:
        plan = plan_query(Q1_VEHICLE_360, DESCRIPTORS, _registrations())
        assert plan.pruned_ids == frozenset()
        assert plan.scheduled_ids == {"anpr", "insurance", "rto", "theft", "morth"}


class TestAnchorFirst:
    def test_q4_resolves_identity_at_rto_before_fan_out(self) -> None:
        plan = plan_query(Q4_OWNER_FLEET, DESCRIPTORS, _registrations())
        assert identity_source_id() == "rto"
        assert plan.intent("rto").wave == 0
        for source_id in ("anpr", "insurance", "theft", "morth"):
            assert plan.intent(source_id).wave == 1
            keyed = {call.keyed_on for call in plan.wave_entries(1) if call.source_id == source_id}
            assert keyed == {("rto",)}

    def test_q4_fan_out_is_keyed_on_what_rto_answered(
        self,
    ) -> None:
        catalog = _catalog(budget_ms=BUDGET_MS)
        rows = _key_rows(FIXTURE_OWNER_WITH_TWO_VEHICLES)
        # rto holds the named dual-owner plate A and not B.
        fleet = FakeFleet(catalog, rows=rows)
        executed = _run(Q4_OWNER_FLEET, catalog, fleet)
        insurance_reqs = fleet.called("insurance")
        assert insurance_reqs
        wanted = _plate("insurance", FIXTURE_OWNER_WITH_TWO_VEHICLES)
        other = _plate("insurance", FIXTURE_OWNER_WITH_TWO_VEHICLES_B)
        literals = _literals(insurance_reqs)
        assert wanted in literals
        assert other not in literals
        assert executed.report("rto").state is SourceState.CALLED
        assert executed.report("insurance").state is SourceState.CALLED


class TestQ2InsuranceRestriction:
    def test_unfold_leaves_insurance_unrestricted(self) -> None:
        """The SETU-0029 leftover: restriction is the planner's job, not unfold's."""
        unfold = reformulate(Q2_UNINSURED_SIGHTED, DESCRIPTORS)
        insurance = [
            item
            for item in unfold.subqueries
            if item.source_id == "insurance" and item.request.relation == "policy"
        ]
        assert insurance
        assert insurance[0].request.predicates == ()

    def test_the_plan_does_not_put_unrestricted_insurance_in_wave_zero(self) -> None:
        plan = plan_query(Q2_UNINSURED_SIGHTED, DESCRIPTORS, _registrations())
        wave0 = [
            call
            for call in plan.wave_entries(0)
            if call.source_id == "insurance"
        ]
        assert wave0 == []
        wave1 = [
            call
            for call in plan.wave_entries(1)
            if call.source_id == "insurance"
        ]
        assert wave1
        assert wave1[0].keyed_on == ("anpr",)

    def test_insurance_is_restricted_to_the_named_sighted_plate(self) -> None:
        catalog = _catalog(budget_ms=BUDGET_MS)
        rows = _key_rows(FIXTURE_CLEAN_INSURED)
        fleet = FakeFleet(catalog, rows=rows)
        executed = _run(Q2_UNINSURED_SIGHTED, catalog, fleet)
        assert "insurance" in fleet.called_sources()
        wanted = _plate("insurance", FIXTURE_CLEAN_INSURED)
        assert wanted in _literals(fleet.called("insurance"))
        for request in fleet.called("insurance"):
            assert request.predicates, "unrestricted insurance fetch is the §14.2 defect"
        assert executed.report("insurance").state is SourceState.CALLED

    def test_anpr_timeout_does_not_scan_insurance_or_call_it_empty(self) -> None:
        catalog = _catalog(budget_ms=BUDGET_MS)
        fleet = FakeFleet(
            catalog,
            rows=_key_rows(FIXTURE_CLEAN_INSURED),
            hang=frozenset({"anpr"}),
        )
        executed = _run(Q2_UNINSURED_SIGHTED, catalog, fleet)
        assert "insurance" not in fleet.called_sources()
        anpr = executed.report("anpr")
        insurance = executed.report("insurance")
        assert anpr.outcome is Outcome.NO_RESPONSE
        assert anpr.failure_reason is FailureReason.TIMEOUT
        assert insurance.state is SourceState.BLOCKED
        assert "unrestricted" in insurance.reason
        assert "insurance" not in executed.failed_ids
        assert "insurance" not in executed.pruned_ids
        result = executed.result("insurance", "policy")
        assert result is None or not isinstance(result, AnsweredEmpty)

    def test_anpr_empty_does_not_become_an_empty_insurance_answer(self) -> None:
        catalog = _catalog(budget_ms=BUDGET_MS)
        fleet = FakeFleet(catalog, rows={})
        executed = _run(Q2_UNINSURED_SIGHTED, catalog, fleet)
        assert "insurance" not in fleet.called_sources()
        assert executed.report("anpr").outcome is Outcome.ANSWERED_EMPTY
        insurance = executed.report("insurance")
        assert insurance.state is SourceState.BLOCKED
        assert "no identity keys" in insurance.reason
        assert not isinstance(executed.result("insurance", "policy"), AnsweredEmpty)

    def test_ocr_damaged_sightings_are_not_inverted_into_insurance_literals(self) -> None:
        """Q2 binds insurance on exact plates. An OCR read is §12, not an exact miss."""
        catalog = _catalog(budget_ms=BUDGET_MS)
        rows = _key_rows(FIXTURE_CLEAN_INSURED)
        anpr_attr = DESCRIPTORS["anpr"].shared_key.attribute
        clean = rows[("anpr", "plate_reads")][0]
        rows[("anpr", "plate_reads")] = (clean, {anpr_attr: "ZZ 0A AA O008"})
        fleet = FakeFleet(catalog, rows=rows)
        executed = _run(Q2_UNINSURED_SIGHTED, catalog, fleet)
        wanted = _plate("insurance", FIXTURE_CLEAN_INSURED)
        literals = _literals(fleet.called("insurance"))
        assert wanted in literals
        joined = " ".join(literals)
        assert "O008" not in joined
        assert executed.report("insurance").state is SourceState.CALLED

    def test_only_ocr_sightings_block_insurance_instead_of_exact_misses(self) -> None:
        catalog = _catalog(budget_ms=BUDGET_MS)
        anpr_attr = DESCRIPTORS["anpr"].shared_key.attribute
        rows = {("anpr", "plate_reads"): ({anpr_attr: "ZZ 0A AA O008"},)}
        fleet = FakeFleet(catalog, rows=rows)
        executed = _run(Q2_UNINSURED_SIGHTED, catalog, fleet)
        assert "insurance" not in fleet.called_sources()
        assert executed.report("anpr").outcome is Outcome.ANSWERED
        insurance = executed.report("insurance")
        assert insurance.state is SourceState.BLOCKED
        assert not isinstance(executed.result("insurance", "policy"), AnsweredEmpty)


class TestConcurrencyAndBudgets:
    def test_five_independent_sources_run_near_the_slowest_not_the_sum(self) -> None:
        catalog = _catalog(budget_ms=2000)
        delays = dict.fromkeys(DESCRIPTORS, DELAY_S)
        fleet = FakeFleet(catalog, rows=_key_rows(FIXTURE_CLEAN_INSURED), delays=delays)
        executed = _run(Q1_VEHICLE_360, catalog, fleet)
        assert executed.pruned_ids == frozenset()
        assert executed.wall_ms < 500
        called = [item.latency_ms or 0.0 for item in executed.sources if item.latency_ms]
        assert sum(called) > executed.wall_ms * 1.5
        assert Q1_VRN == FIXTURE_CLEAN_INSURED

    def test_a_slow_source_is_bounded_and_is_not_an_empty_answer(self) -> None:
        catalog = _catalog(budget_ms=BUDGET_MS)
        fleet = FakeFleet(
            catalog,
            rows=_key_rows(FIXTURE_CLEAN_INSURED),
            hang=frozenset({"insurance"}),
        )
        executed = _run(Q1_VEHICLE_360, catalog, fleet)
        assert executed.wall_ms < 800
        insurance = executed.report("insurance")
        assert insurance.outcome is Outcome.NO_RESPONSE
        assert insurance.failure_reason is FailureReason.TIMEOUT
        assert f"{BUDGET_MS}ms" in (
            executed.result("insurance", "policy").detail  # type: ignore[union-attr]
            if isinstance(executed.result("insurance", "policy"), NoResponse)
            else ""
        )
        result = executed.result("insurance", "policy")
        assert isinstance(result, NoResponse)
        assert not isinstance(result, AnsweredEmpty)
        with pytest.raises(TypeError, match="no truth value"):
            bool(result)
        assert executed.report("rto").outcome is Outcome.ANSWERED
        assert "insurance" in executed.failed_ids
        assert "insurance" not in executed.pruned_ids


class TestPlanObject:
    def test_pruned_failed_and_blocked_are_disjoint(self) -> None:
        catalog = _catalog(budget_ms=BUDGET_MS)
        fleet = FakeFleet(
            catalog,
            rows=_key_rows(FIXTURE_SCRAPPED_STILL_SIGHTED),
            hang=frozenset({"theft"}),
        )
        executed = _run(Q3_ADVERSE_ON_ROAD, catalog, fleet)
        assert executed.pruned_ids & executed.failed_ids == frozenset()
        assert executed.pruned_ids & executed.blocked_ids == frozenset()
        assert "insurance" in executed.pruned_ids
        assert "theft" in executed.failed_ids
        assert "anpr" in executed.blocked_ids
        rendered = format_executed_plan(executed)
        assert "PRUNED" in rendered
        assert "insurance" in rendered

    def test_q1_schedules_local_join_follow_ups(self) -> None:
        plan = plan_query(Q1_VEHICLE_360, DESCRIPTORS, _registrations())
        follow = {
            (call.source_id, call.request.relation)
            for call in plan.calls
            if call.role is CallRole.FOLLOW_UP
        }
        assert ("anpr", "cameras") in follow
        assert ("rto", "owner") in follow
        assert ("insurance", "insurer") in follow

    def test_q3_follow_up_cameras_wait_for_anpr_identity_wave(self) -> None:
        plan = plan_query(Q3_ADVERSE_ON_ROAD, DESCRIPTORS, _registrations())
        cameras = [
            call
            for call in plan.calls
            if call.source_id == "anpr" and call.request.relation == "cameras"
        ]
        assert cameras
        assert cameras[0].wave == 1
        assert cameras[0].role is CallRole.FOLLOW_UP


class TestOwnerCheckCli:
    def test_explain_q3_names_insurance_as_pruned(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "src.mediator.explain", "--query", "Q3", "--plan-only"],
            cwd=APP,
            check=True,
            capture_output=True,
            text=True,
        )
        out = proc.stdout
        assert "PRUNED" in out
        assert "insurance" in out
        assert "not asked" in out
        assert "theft" in out
        assert "anpr" in out


def _literals(requests: tuple[QueryRequest, ...]) -> set[str]:
    found: set[str] = set()
    for request in requests:
        for pred in request.predicates:
            if isinstance(pred, EqualityPredicate):
                found.add(str(pred.value))
            elif isinstance(pred, MembershipPredicate):
                found.update(str(value) for value in pred.values)
    return found

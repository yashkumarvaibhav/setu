"""F08's execution engine: concurrent dispatch, per-source budget (`SETU-0030`, `§10.4`).

The mediator holds no dialect and no database credential (`D-009`, `§4.7`). Every call
is `GET /query` with the bounded predicate vocabulary. Independent sources run
concurrently; each is bounded by its own budget from the catalog (`SETU-0018`,
`§16.1`). A source that does not answer is `NO_RESPONSE`, never an empty
`QueryResponse` (`§14.2`).

Identity-dependent calls are bound here, not at unfold time. Unfolding Q2 leaves
insurance unrestricted; executing it that way would scan the policy relation.
This module refuses that scan: no identity keys means the call is `BLOCKED`,
which is neither pruned nor failed-as-empty.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

import httpx

from common.descriptor import SourceDescriptor
from common.query import (
    MAX_IN_VALUES,
    CandidateRequest,
    CandidateResponse,
    Cell,
    EqualityPredicate,
    MembershipPredicate,
    Predicate,
    PredicateValue,
    QueryRequest,
    QueryResponse,
    RangePredicate,
)
from common.result import (
    Answered,
    AnsweredEmpty,
    FailureReason,
    NoResponse,
    Outcome,
    SourceResult,
)
from common.vocabulary import WireFormat
from mediator.catalog import SourceCatalog, SourceRegistration
from mediator.normalize import canon_vrn
from mediator.plan import CallRole, Disposition, PlannedCall, QueryPlan, SourceIntent
from mediator.reformulate import CANONICAL_GROUPS, plate_literals
from mediator.wire import WireError, parse_candidates, parse_query

HEADER_MATCHED_ROWS = "X-Setu-Matched-Rows"
HEADER_TRUNCATED = "X-Setu-Truncated"
HEADER_K_CAP = "X-Setu-K-Cap"


class SourceState(StrEnum):
    """What the executed plan says about a source. Three things, not two."""

    PRUNED = "PRUNED"
    CALLED = "CALLED"
    BLOCKED = "BLOCKED"


@dataclass(frozen=True)
class CallRecord:
    """One HTTP `GET /query`, with the tri-state it produced."""

    source_id: str
    relation: str
    request: QueryRequest
    result: SourceResult[QueryResponse]
    wave: int
    role: CallRole
    started_mono: float
    ended_mono: float


@dataclass(frozen=True)
class SourceReport:
    source_id: str
    state: SourceState
    reason: str
    budget_ms: int
    wave: int | None
    latency_ms: float | None
    row_count: int | None
    outcome: Outcome | None
    failure_reason: FailureReason | None


@dataclass(frozen=True)
class ExecutedPlan:
    plan: QueryPlan
    calls: tuple[CallRecord, ...]
    results: dict[tuple[str, str], SourceResult[QueryResponse]]
    sources: tuple[SourceReport, ...]
    wall_ms: float

    @property
    def pruned_ids(self) -> frozenset[str]:
        return frozenset(
            item.source_id for item in self.sources if item.state is SourceState.PRUNED
        )

    @property
    def failed_ids(self) -> frozenset[str]:
        return frozenset(
            item.source_id
            for item in self.sources
            if item.state is SourceState.CALLED and item.outcome is Outcome.NO_RESPONSE
        )

    @property
    def blocked_ids(self) -> frozenset[str]:
        return frozenset(
            item.source_id for item in self.sources if item.state is SourceState.BLOCKED
        )

    def report(self, source_id: str) -> SourceReport:
        for item in self.sources:
            if item.source_id == source_id:
                return item
        raise KeyError(source_id)

    def result(
        self, source_id: str, relation: str
    ) -> SourceResult[QueryResponse] | None:
        return self.results.get((source_id, relation))

    def requests_for(self, source_id: str) -> tuple[QueryRequest, ...]:
        return tuple(
            record.request for record in self.calls if record.source_id == source_id
        )


def query_params(request: QueryRequest) -> dict[str, str]:
    """The bounded surface as a query string (`§10.4`). No SQL."""
    params: dict[str, str] = {"relation": request.relation}
    for pred in request.predicates:
        if isinstance(pred, EqualityPredicate):
            params[pred.attribute] = str(pred.value)
        elif isinstance(pred, MembershipPredicate):
            params[pred.attribute] = "in:" + ",".join(
                str(value) for value in pred.values
            )
        else:
            assert isinstance(pred, RangePredicate)
            lower = "" if pred.lower is None else str(pred.lower)
            upper = "" if pred.upper is None else str(pred.upper)
            if pred.include_lower and pred.include_upper:
                params[pred.attribute] = f"range:{lower}..{upper}"
            else:
                open_b = "[" if pred.include_lower else "("
                close_b = "]" if pred.include_upper else ")"
                params[pred.attribute] = f"range:{open_b}{lower}..{upper}{close_b}"
    return params


def candidates_params(request: CandidateRequest) -> dict[str, str]:
    """`GET /candidates` query string. `k` is the wrapper's cap, never a parameter."""
    return {
        "plate_length": str(request.plate_length),
        "state_code": request.state_code,
    }


async def dispatch_query(
    client: httpx.AsyncClient,
    registration: SourceRegistration,
    request: QueryRequest,
) -> SourceResult[QueryResponse]:
    """One `GET /query`. Public so identity resolution can fetch corroborating attributes
    from `rto` without becoming a second HTTP stack."""
    return await _one_call(client, registration, request)


async def dispatch_candidates(
    client: httpx.AsyncClient,
    registration: SourceRegistration,
    request: CandidateRequest,
) -> SourceResult[CandidateResponse]:
    """One `GET /candidates`. A 200 with no identities is an empty payload, not
    `NO_RESPONSE`. A timeout is `NO_RESPONSE`, never an empty set (`§14.2`, `D-012`).
    """
    started = time.monotonic()
    url = registration.url("/candidates")
    try:
        async with asyncio.timeout(registration.budget_s):
            response = await client.get(
                url,
                params=candidates_params(request),
                timeout=registration.budget_s,
            )
    except TimeoutError as exc:
        return _no_response(registration, started, FailureReason.TIMEOUT, exc)
    except httpx.TimeoutException as exc:
        return _no_response(registration, started, FailureReason.TIMEOUT, exc)
    except httpx.HTTPError as exc:
        return _no_response(registration, started, FailureReason.TRANSPORT, exc)

    if response.status_code == 501:
        return _no_response(
            registration,
            started,
            FailureReason.NOT_SUPPORTED,
            RuntimeError("HTTP 501"),
        )
    if response.status_code != 200:
        return _no_response(
            registration,
            started,
            FailureReason.SOURCE_ERROR,
            RuntimeError(f"HTTP {response.status_code}"),
        )
    truncated_header = response.headers.get(HEADER_TRUNCATED, "").lower() == "true"
    k_raw = response.headers.get(HEADER_K_CAP)
    try:
        parsed = parse_candidates(
            response.text,
            registration.wire_format,
            k_cap=int(k_raw) if k_raw is not None else None,
            truncated=truncated_header,
        )
    except (WireError, ValueError) as exc:
        return _no_response(registration, started, FailureReason.PROTOCOL, exc)

    latency_ms = (time.monotonic() - started) * 1000.0
    now = datetime.now(UTC)
    return Answered(
        source_id=registration.source_id,
        retrieved_at=now,
        latency_ms=latency_ms,
        payload=parsed,
    )


async def execute_plan(
    plan: QueryPlan,
    catalog: SourceCatalog,
    descriptors: Mapping[str, SourceDescriptor],
    *,
    client: httpx.AsyncClient,
) -> ExecutedPlan:
    """Dispatch the plan. Independent calls in a wave run concurrently."""
    wall0 = time.monotonic()
    records: list[CallRecord] = []
    merged: dict[tuple[str, str], SourceResult[QueryResponse]] = {}
    blocked: dict[str, str] = {}
    waves = sorted({call.wave for call in plan.calls})

    for wave in waves:
        entries = [
            call for call in plan.wave_entries(wave) if call.source_id not in blocked
        ]
        bound: list[tuple[PlannedCall, QueryRequest]] = []
        for call in entries:
            if call.source_id in blocked:
                continue
            bound.extend(_bind_entry(call, merged, descriptors, blocked))
        dispatched = await _dispatch_many(client, catalog, bound)
        records.extend(dispatched)
        for record in dispatched:
            _merge_into(merged, record)

        follows = [
            call
            for call in plan.wave_follow_ups(wave)
            if call.source_id not in blocked
        ]
        follow_bound: list[tuple[PlannedCall, QueryRequest]] = []
        for call in follows:
            follow_bound.extend((call, req) for req in _bind_follow_up(call, merged))
        follow_records = await _dispatch_many(client, catalog, follow_bound)
        records.extend(follow_records)
        for record in follow_records:
            _merge_into(merged, record)

    wall_ms = (time.monotonic() - wall0) * 1000.0
    reports = _source_reports(plan, tuple(records), blocked)
    return ExecutedPlan(
        plan=plan,
        calls=tuple(records),
        results=merged,
        sources=reports,
        wall_ms=wall_ms,
    )


def run_execute(
    plan: QueryPlan,
    catalog: SourceCatalog,
    descriptors: Mapping[str, SourceDescriptor],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ExecutedPlan:
    """Sync wrapper for tests and the explain CLI."""

    async def _run() -> ExecutedPlan:
        async with httpx.AsyncClient(transport=transport) as client:
            return await execute_plan(plan, catalog, descriptors, client=client)

    return asyncio.run(_run())


def format_executed_plan(executed: ExecutedPlan) -> str:
    """Per-source timing and row counts, plus wall vs sum (`§10.3`, `§15`)."""
    lines = ["execution"]
    called = [item for item in executed.sources if item.state is SourceState.CALLED]
    latencies = [item.latency_ms or 0.0 for item in called]
    total = sum(latencies)
    slowest = (
        max(called, key=lambda item: item.latency_ms or 0.0) if called else None
    )
    lines.append(f"  wall      {executed.wall_ms:.0f} ms")
    if slowest is not None:
        lines.append(
            f"  slowest   {(slowest.latency_ms or 0.0):.0f} ms ({slowest.source_id})"
        )
    lines.append(f"  sum       {total:.0f} ms")
    for item in executed.sources:
        latency = f"{item.latency_ms:.0f} ms" if item.latency_ms is not None else "-"
        rows = f"{item.row_count} rows" if item.row_count is not None else "-"
        outcome = item.outcome.value if item.outcome is not None else item.state.value
        lines.append(
            f"  {item.source_id:<11} {item.state.value:<8} {outcome:<16} "
            f"{latency:>10}  {rows}"
        )
        if item.state is not SourceState.CALLED:
            lines.append(f"               {item.reason}")
        elif item.failure_reason is not None:
            lines.append(f"               {item.failure_reason.value}: {item.reason}")
    return "\n".join(lines) + "\n"


def _bind_entry(
    call: PlannedCall,
    merged: Mapping[tuple[str, str], SourceResult[QueryResponse]],
    descriptors: Mapping[str, SourceDescriptor],
    blocked: dict[str, str],
) -> list[tuple[PlannedCall, QueryRequest]]:
    """Bind identity keys, or refuse the unrestricted scan (`§14.2`)."""
    if not call.keyed_on:
        return [(call, call.request)]
    canons = plates_from_results(merged, descriptors, call.keyed_on)
    if not canons:
        blocked[call.source_id] = _block_reason(call, merged)
        return []
    batches = bind_identity_batches(
        call.request, call.source_id, canons, descriptors
    )
    if not batches:
        blocked[call.source_id] = _block_reason(call, merged)
        return []
    return [(call, request) for request in batches]


def plates_from_results(
    results: Mapping[tuple[str, str], SourceResult[QueryResponse]],
    descriptors: Mapping[str, SourceDescriptor],
    producer_ids: Sequence[str],
) -> tuple[str, ...]:
    """Exact-canonical plates from sources that answered.

    Silence contributes nothing. An OCR-damaged read is not a key: inverting it
    into five exact literals is the §14.2 side door `D-012` closed at unfold
    time, and Q2 would walk through it here if we did not skip those plates.
    They stay on the sighting side; they do not become insurance misses.
    """
    producers = frozenset(producer_ids)
    canons: list[str] = []
    for (source_id, relation), result in results.items():
        if source_id not in producers or not isinstance(result, Answered):
            continue
        descriptor = descriptors[source_id]
        if relation not in descriptor.shared_key.relations:
            continue
        attribute = descriptor.shared_key.attribute
        for row in result.payload.rows:
            raw = row.get(attribute)
            if raw is None or raw == "":
                continue
            plate = canon_vrn(str(raw))
            if CANONICAL_GROUPS.fullmatch(plate) is None:
                continue
            canons.append(plate)
    return tuple(dict.fromkeys(canons))


def bind_identity_batches(
    request: QueryRequest,
    source_id: str,
    canons: Sequence[str],
    descriptors: Mapping[str, SourceDescriptor],
) -> tuple[QueryRequest, ...]:
    """Restrict a waiting subquery to the producer's plates, batched at `MAX_IN_VALUES`."""
    if not canons:
        return ()
    descriptor = descriptors[source_id]
    if request.relation not in descriptor.shared_key.relations:
        return (request,)
    attribute = descriptor.shared_key.attribute
    exact = tuple(canon for canon in canons if CANONICAL_GROUPS.fullmatch(canon))
    if not exact:
        return ()
    literals = tuple(
        dict.fromkeys(
            literal for canon in exact
            for literal in plate_literals(canon, descriptor.shared_key.plate_format)
        )
    )
    others = tuple(pred for pred in request.predicates if pred.attribute != attribute)
    if len(literals) == 1:
        key: Predicate = EqualityPredicate(attribute=attribute, value=literals[0])
        return (QueryRequest(relation=request.relation, predicates=(*others, key)),)
    batches = [
        literals[index : index + MAX_IN_VALUES]
        for index in range(0, len(literals), MAX_IN_VALUES)
    ]
    return tuple(
        QueryRequest(
            relation=request.relation,
            predicates=(
                *others,
                MembershipPredicate(attribute=attribute, values=batch),
            ),
        )
        for batch in batches
    )


def _bind_follow_up(
    call: PlannedCall,
    merged: Mapping[tuple[str, str], SourceResult[QueryResponse]],
) -> tuple[QueryRequest, ...]:
    if (
        call.parent is None
        or call.join_attribute is None
        or call.parent_attribute is None
    ):
        return ()
    parent = merged.get(call.parent)
    if not isinstance(parent, Answered):
        return ()
    values: list[PredicateValue] = []
    for row in parent.payload.rows:
        converted = _cell_to_pred(row.get(call.parent_attribute))
        if converted is not None:
            values.append(converted)
    unique = tuple(dict.fromkeys(values))
    if not unique:
        return ()
    batches = [
        unique[index : index + MAX_IN_VALUES]
        for index in range(0, len(unique), MAX_IN_VALUES)
    ]
    out: list[QueryRequest] = []
    for batch in batches:
        predicate: Predicate
        if len(batch) == 1:
            predicate = EqualityPredicate(attribute=call.join_attribute, value=batch[0])
        else:
            predicate = MembershipPredicate(attribute=call.join_attribute, values=batch)
        out.append(
            QueryRequest(relation=call.request.relation, predicates=(predicate,))
        )
    return tuple(out)


def _cell_to_pred(cell: Cell) -> PredicateValue | None:
    if cell is None or cell == "":
        return None
    return cell


def _block_reason(
    call: PlannedCall,
    merged: Mapping[tuple[str, str], SourceResult[QueryResponse]],
) -> str:
    producers = ", ".join(call.keyed_on) or "the identity anchor"
    any_no = False
    any_answer = False
    for (source_id, _), result in merged.items():
        if source_id not in call.keyed_on:
            continue
        if isinstance(result, NoResponse):
            any_no = True
        else:
            any_answer = True
    if any_no or not any_answer:
        return (
            f"{producers} did not answer; {call.source_id} was not fetched "
            f"unrestricted — that would read silence as emptiness (§14.2)"
        )
    return (
        f"{producers} answered with no identity keys; {call.source_id} was not asked "
        f"(this is not an empty answer from {call.source_id}, §14.2)"
    )


async def _dispatch_many(
    client: httpx.AsyncClient,
    catalog: SourceCatalog,
    items: Sequence[tuple[PlannedCall, QueryRequest]],
) -> list[CallRecord]:
    if not items:
        return []

    async def _go(call: PlannedCall, request: QueryRequest) -> CallRecord:
        registration = catalog.registration(call.source_id)
        started = time.monotonic()
        result = await _one_call(client, registration, request)
        ended = time.monotonic()
        return CallRecord(
            source_id=call.source_id,
            relation=request.relation,
            request=request,
            result=result,
            wave=call.wave,
            role=call.role,
            started_mono=started,
            ended_mono=ended,
        )

    return list(
        await asyncio.gather(*[_go(call, request) for call, request in items])
    )


async def _one_call(
    client: httpx.AsyncClient,
    registration: SourceRegistration,
    request: QueryRequest,
) -> SourceResult[QueryResponse]:
    started = time.monotonic()
    url = registration.url("/query")
    try:
        async with asyncio.timeout(registration.budget_s):
            response = await client.get(
                url,
                params=query_params(request),
                timeout=registration.budget_s,
            )
    except TimeoutError as exc:
        return _no_response(registration, started, FailureReason.TIMEOUT, exc)
    except httpx.TimeoutException as exc:
        return _no_response(registration, started, FailureReason.TIMEOUT, exc)
    except httpx.HTTPError as exc:
        return _no_response(registration, started, FailureReason.TRANSPORT, exc)

    if response.status_code == 501:
        return _no_response(
            registration,
            started,
            FailureReason.NOT_SUPPORTED,
            RuntimeError("HTTP 501"),
        )
    if response.status_code != 200:
        return _no_response(
            registration,
            started,
            FailureReason.SOURCE_ERROR,
            RuntimeError(f"HTTP {response.status_code}"),
        )
    try:
        parsed = parse_query(response.text, registration.wire_format, request.relation)
        parsed = _apply_csv_headers(
            parsed, response.headers, registration.wire_format
        )
    except (WireError, ValueError) as exc:
        return _no_response(registration, started, FailureReason.PROTOCOL, exc)

    latency_ms = (time.monotonic() - started) * 1000.0
    now = datetime.now(UTC)
    if not parsed.rows and parsed.matched_row_count == 0:
        return AnsweredEmpty(
            source_id=registration.source_id,
            retrieved_at=now,
            latency_ms=latency_ms,
        )
    return Answered(
        source_id=registration.source_id,
        retrieved_at=now,
        latency_ms=latency_ms,
        payload=parsed,
    )


def _apply_csv_headers(
    parsed: QueryResponse,
    headers: httpx.Headers,
    wire_format: WireFormat,
) -> QueryResponse:
    if wire_format is not WireFormat.CSV:
        return parsed
    matched_raw = headers.get(HEADER_MATCHED_ROWS)
    if matched_raw is None:
        return parsed
    truncated = headers.get(HEADER_TRUNCATED, "").lower() == "true"
    return parsed.model_copy(
        update={"matched_row_count": int(matched_raw), "truncated": truncated}
    )


def _no_response(
    registration: SourceRegistration,
    started: float,
    reason: FailureReason,
    exc: BaseException,
) -> NoResponse:
    detail = f"{type(exc).__name__}: {exc}".split("\n")[0][:200]
    if reason is FailureReason.TIMEOUT:
        detail = f"budget {registration.budget_ms}ms expired — {detail}"
    return NoResponse(
        source_id=registration.source_id,
        retrieved_at=datetime.now(UTC),
        latency_ms=(time.monotonic() - started) * 1000.0,
        reason=reason,
        detail=detail,
    )


def _merge_into(
    store: dict[tuple[str, str], SourceResult[QueryResponse]],
    record: CallRecord,
) -> None:
    key = (record.source_id, record.relation)
    existing = store.get(key)
    store[key] = record.result if existing is None else _combine(existing, record.result)


def _combine(
    first: SourceResult[QueryResponse],
    second: SourceResult[QueryResponse],
) -> SourceResult[QueryResponse]:
    if isinstance(first, NoResponse):
        return first
    if isinstance(second, NoResponse):
        return second
    rows: list[dict[str, Cell]] = []
    matched = 0
    truncated = False
    relation = ""
    latency = 0.0
    retrieved = first.retrieved_at
    source_id = first.source_id
    for item in (first, second):
        latency += item.latency_ms
        retrieved = item.retrieved_at
        if isinstance(item, Answered):
            rows.extend(dict(row) for row in item.payload.rows)
            matched += item.payload.matched_row_count
            truncated = truncated or item.payload.truncated
            relation = item.payload.relation
    if not rows and matched == 0:
        return AnsweredEmpty(
            source_id=source_id, retrieved_at=retrieved, latency_ms=latency
        )
    return Answered(
        source_id=source_id,
        retrieved_at=retrieved,
        latency_ms=latency,
        payload=QueryResponse(
            relation=relation or second.source_id,
            rows=tuple(rows),
            matched_row_count=matched,
            truncated=truncated,
        ),
    )


def _source_reports(
    plan: QueryPlan,
    records: tuple[CallRecord, ...],
    blocked: Mapping[str, str],
) -> tuple[SourceReport, ...]:
    return tuple(_one_report(intent, records, blocked) for intent in plan.sources)


def _one_report(
    intent: SourceIntent,
    records: tuple[CallRecord, ...],
    blocked: Mapping[str, str],
) -> SourceReport:
    source_id = intent.source_id
    if intent.disposition is Disposition.PRUNED:
        return SourceReport(
            source_id=source_id,
            state=SourceState.PRUNED,
            reason=intent.reason,
            budget_ms=intent.budget_ms,
            wave=None,
            latency_ms=None,
            row_count=None,
            outcome=None,
            failure_reason=None,
        )
    if source_id in blocked:
        return SourceReport(
            source_id=source_id,
            state=SourceState.BLOCKED,
            reason=blocked[source_id],
            budget_ms=intent.budget_ms,
            wave=intent.wave,
            latency_ms=None,
            row_count=None,
            outcome=None,
            failure_reason=None,
        )
    src_records = [record for record in records if record.source_id == source_id]
    if not src_records:
        return SourceReport(
            source_id=source_id,
            state=SourceState.BLOCKED,
            reason=f"{source_id} was scheduled but no call was dispatched",
            budget_ms=intent.budget_ms,
            wave=intent.wave,
            latency_ms=None,
            row_count=None,
            outcome=None,
            failure_reason=None,
        )
    starts = [record.started_mono for record in src_records]
    ends = [record.ended_mono for record in src_records]
    latency_ms = (max(ends) - min(starts)) * 1000.0
    row_count = 0
    failure: FailureReason | None = None
    saw_answer = False
    for record in src_records:
        result = record.result
        if isinstance(result, NoResponse):
            failure = result.reason
        elif isinstance(result, Answered):
            saw_answer = True
            row_count += result.payload.matched_row_count
    if failure is not None:
        outcome = Outcome.NO_RESPONSE
        rows: int | None = row_count if saw_answer else None
    elif saw_answer:
        outcome = Outcome.ANSWERED
        rows = row_count
    else:
        outcome = Outcome.ANSWERED_EMPTY
        rows = 0
    return SourceReport(
        source_id=source_id,
        state=SourceState.CALLED,
        reason=intent.reason,
        budget_ms=intent.budget_ms,
        wave=intent.wave,
        latency_ms=latency_ms,
        row_count=rows,
        outcome=outcome,
        failure_reason=failure,
    )

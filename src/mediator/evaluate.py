"""Plan → execute → envelope → verdict (`SETU-0036`, `§10.1`, `§16`).

One path for Q1 so a stopped source is a designed state on the 360 payload,
not an HTTP error and not a silent empty join. Dispatch uses the catalog
budget (`SETU-0018`); a failed source is `NO_RESPONSE` and the query continues.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import httpx

from common.descriptor import SourceDescriptor
from common.envelope import Q1Response
from common.result import SourceResult
from common.verdict import VerdictDocument
from mapping.compile import compile_relation
from match.global_schema import VRN
from match.store import AcceptedMember
from mediator.catalog import SourceCatalog
from mediator.envelope import EnvelopeInput, assemble, mapping_set_version
from mediator.execute import ExecutedPlan, run_execute
from mediator.fuse import FusedRecord, FusionInput, fuse
from mediator.normalize import NormalizedRows, canon_vrn, normalize_result
from mediator.plan import QueryPlan, plan_query
from mediator.query import GlobalEquality, GlobalQuery
from mediator.resolve import VehicleResolution, resolve_identity
from mediator.verdict import decide


@dataclass(frozen=True)
class Evaluation:
    """One federated evaluation. Q2/Q3 may have no 360 envelope."""

    query: GlobalQuery
    plan: QueryPlan
    executed: ExecutedPlan
    fused: FusedRecord | None
    response: Q1Response | None
    verdict: VerdictDocument | None


def evaluate_query(
    query: GlobalQuery,
    catalog: SourceCatalog,
    descriptors: Mapping[str, SourceDescriptor],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    mapping_version: str | None = None,
    accepted: Sequence[AcceptedMember] | None = None,
    identity: VehicleResolution | None = None,
) -> Evaluation:
    """Dispatch the plan, then assemble a 360 envelope when the query names a plate.

    `identity` carries a `§12.1` stage-1 decision made *before* this query, for the
    damaged plates that could not be inverted directly (`D-012`). Passing it keeps the
    envelope's identity evidence the one that actually resolved the vehicle; omitting it
    means the plate inverted exactly and the exact path is the honest account.
    """
    # Offline demonstrations may use the catalog; live entry points supply review.
    if accepted is not None:
        require_reviewed_mappings(query, accepted)
    plan = plan_query(query, descriptors, catalog.registrations)
    executed = run_execute(plan, catalog, descriptors, transport=transport)
    plate = _plate_of(query)
    if plate is None:
        return Evaluation(
            query=query,
            plan=plan,
            executed=executed,
            fused=None,
            response=None,
            verdict=None,
        )
    results: dict[tuple[str, str], SourceResult[NormalizedRows]] = {}
    for key, result in executed.results.items():
        source_id, _relation = key
        results[key] = normalize_result(result, descriptors[source_id])
    fusion = FusionInput(
        vrn=canon_vrn(plate),
        asof=query.asof,
        results=results,
        descriptors=descriptors,
    )
    fused = fuse(fusion)
    version = mapping_version if mapping_version is not None else mapping_set_version()
    response = assemble(
        EnvelopeInput(
            fused=fused,
            fusion=fusion,
            reports=executed.sources,
            mapping_set_version=version,
            identity=identity if identity is not None else resolve_identity(fusion.vrn),
        )
    )
    return Evaluation(
        query=query,
        plan=plan,
        executed=executed,
        fused=fused,
        response=response,
        verdict=decide(response),
    )


def require_reviewed_mappings(
    query: GlobalQuery, accepted: Sequence[AcceptedMember]
) -> None:
    """Fail before planning or dispatch unless every query relation can compile."""
    for relation in query.relations:
        compile_relation(relation, accepted=accepted)


def _plate_of(query: GlobalQuery) -> str | None:
    for pred in query.predicates:
        if isinstance(pred, GlobalEquality) and pred.attribute.attribute == VRN:
            return str(pred.value)
    return None

"""Federation-trace document for the GUI (`SETU-0041`, `§19.3`, `§10`).

The examiner's screen is not a log. One global `vrn` predicate becomes five
source-side literals; pruned, blocked, empty and failed stay four facts, not
one missing row. The GUI fetches this over HTTP. It does not import this
module.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from common.descriptor import SourceDescriptor
from common.envelope import AttributeEnvelope
from common.query import EqualityPredicate, MembershipPredicate, RangePredicate
from common.result import Outcome
from match.store import CorrespondenceStore, ReviewState, load_store
from mediator.catalog import SourceCatalog
from mediator.evaluate import Evaluation, evaluate_query
from mediator.execute import SourceReport, SourceState
from mediator.explain import load_wrapper_descriptors
from mediator.fuse import FusedRecord
from mediator.normalize import canon_vrn
from mediator.plan import QueryPlan
from mediator.query import DEMONSTRABLE, GlobalEquality, GlobalMembership, GlobalQuery
from mediator.reformulate import UnfoldResult, q1_for_vrn

SOURCE_ORDER: tuple[str, ...] = ("anpr", "insurance", "rto", "theft", "morth")

_PANEL_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("vehicle", "Vehicle", "make"),
    ("vehicle", "Vehicle", "model"),
    ("vehicle", "Vehicle", "fuel"),
    ("owner", "Owner", "owner_name"),
    ("legal", "Legal", "fitness_valid_upto"),
)


def execution_chip_state(report: SourceReport) -> str:
    """Four plan facts plus blocked. Never fold blocked into pruned (`§10.3`)."""
    if report.state is SourceState.PRUNED:
        return "pruned"
    if report.state is SourceState.BLOCKED:
        return "blocked"
    if report.outcome is Outcome.NO_RESPONSE:
        return "no-response"
    if report.outcome is Outcome.ANSWERED_EMPTY:
        return "empty"
    if report.outcome is Outcome.ANSWERED:
        return "answered"
    return "no-response"


def query_payload(query: GlobalQuery) -> dict[str, Any]:
    predicate = None
    if query.predicates:
        predicate = _global_predicate_line(query)
    return {
        "label": query.label or "ad-hoc",
        "relations": list(query.relations),
        "asof": query.asof.isoformat(),
        "predicate": predicate,
        "joins": [
            f"{item.left.qualified} = {item.right.qualified}" for item in query.joins
        ],
    }


def unfolding_payload(unfold: UnfoldResult) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for step in unfold.trace:
        steps.append(
            {
                "kind": step.kind,
                "detail": step.detail,
                "source_id": step.source_id,
                "source_relation": step.source_relation,
                "inverted_literal": step.inverted_literal,
                "plate_format": _format_from_detail(step.detail),
            }
        )
    return steps


def literals_payload(unfold: UnfoldResult) -> list[dict[str, Any]]:
    """One global predicate, five source-side spellings (`§10.2`, `§4.6`).

    Insurance and morth both declare compact-upper, so two literals coincide.
    Five rows still appear — collapsing them would hide a source.
    """
    chosen: dict[str, dict[str, Any]] = {}
    for step in unfold.trace:
        if step.kind != "invert" or step.source_id is None or step.inverted_literal is None:
            continue
        if step.source_id in chosen:
            continue
        chosen[step.source_id] = {
            "source_id": step.source_id,
            "target": _invert_target(step.detail),
            "literal": step.inverted_literal,
            "plate_format": _format_from_detail(step.detail),
        }
    return [chosen[source_id] for source_id in SOURCE_ORDER if source_id in chosen]


def subqueries_payload(unfold: UnfoldResult) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in unfold.subqueries:
        rows.append(
            {
                "source_id": item.source_id,
                "relation": item.request.relation,
                "predicates": [_predicate_doc(pred) for pred in item.request.predicates],
            }
        )
    return rows


def plan_payload(plan: QueryPlan) -> dict[str, Any]:
    sources: list[dict[str, Any]] = []
    by_id = {item.source_id: item for item in plan.sources}
    for source_id in SOURCE_ORDER:
        item = by_id.get(source_id)
        if item is None:
            continue
        sources.append(
            {
                "source_id": source_id,
                "disposition": item.disposition.value,
                "reason": item.reason,
                "wave": item.wave,
                "budget_ms": item.budget_ms,
            }
        )
    calls: list[dict[str, Any]] = []
    for call in plan.calls:
        calls.append(
            {
                "source_id": call.source_id,
                "relation": call.request.relation,
                "wave": call.wave,
                "role": call.role.value,
                "keyed_on": list(call.keyed_on),
                "predicates": [_predicate_doc(pred) for pred in call.request.predicates],
            }
        )
    return {"sources": sources, "calls": calls}


def execution_payload(evaluation: Evaluation) -> dict[str, Any]:
    executed = evaluation.executed
    sources: list[dict[str, Any]] = []
    by_id = {item.source_id: item for item in executed.sources}
    for source_id in SOURCE_ORDER:
        report = by_id.get(source_id)
        if report is None:
            sources.append(
                {
                    "source_id": source_id,
                    "state": "BLOCKED",
                    "chip_state": "blocked",
                    "outcome": None,
                    "reason": f"{source_id} was not in the executed plan",
                    "error": None,
                    "latency_ms": None,
                    "row_count": None,
                }
            )
            continue
        error = None
        if report.failure_reason is not None:
            error = report.failure_reason.value
        latency = None if report.latency_ms is None else round(report.latency_ms)
        sources.append(
            {
                "source_id": source_id,
                "state": report.state.value,
                "chip_state": execution_chip_state(report),
                "outcome": None if report.outcome is None else report.outcome.value,
                "reason": report.reason,
                "error": error,
                "latency_ms": latency,
                "row_count": report.row_count,
            }
        )
    return {
        "wall_ms": round(executed.wall_ms),
        "sources": sources,
    }


def normalization_payload(evaluation: Evaluation) -> dict[str, Any]:
    fused = evaluation.fused
    response = evaluation.response
    steps: list[dict[str, Any]] = []
    if response is not None:
        for item in response.identity.transform_chain:
            steps.append(
                {
                    "stage": "identity",
                    "source_id": "mediator",
                    "relation": "Vehicle",
                    "attribute": "vrn",
                    "op": item.op,
                    "detail": item.detail,
                    "input": item.input,
                    "output": item.output,
                }
            )
    if fused is not None:
        steps.extend(_fusion_chains(fused))
    return {
        "present": bool(steps),
        "empty_reason": (
            ""
            if steps
            else (
                "This query did not assemble a vehicle envelope, so no §11 chain "
                "ran. That is not a source answering empty."
            )
        ),
        "steps": steps,
    }


def resolution_payload(evaluation: Evaluation) -> dict[str, Any]:
    response = evaluation.response
    if response is None:
        return {
            "present": False,
            "empty_reason": (
                "This query does not resolve a single plate. The prune and the "
                "subqueries are the evidence, not an empty identity table."
            ),
            "outcome": None,
            "path": None,
            "reason": "",
            "observed": None,
            "resolved_vrn": None,
            "candidates": [],
            "corroboration": "not required — this query has no 360 identity step",
        }
    identity = response.identity
    path = identity.path
    corroboration = (
        "exact path after canon_vrn — corroboration is not required (§12.1)"
        if path == "exact"
        else identity.reason
    )
    return {
        "present": True,
        "empty_reason": "",
        "outcome": identity.outcome,
        "path": path,
        "reason": identity.reason,
        "observed": identity.observed,
        "resolved_vrn": identity.resolved_vrn,
        "candidates": list(identity.candidates),
        "corroboration": corroboration,
        "anchor_outcome": identity.anchor_outcome,
    }


def fusion_payload(evaluation: Evaluation) -> dict[str, Any]:
    fused = evaluation.fused
    if fused is None:
        return {
            "present": False,
            "empty_reason": (
                "This query does not fuse a 360 record. A pruned source is named "
                "in the plan; it is not a fusion that found nothing."
            ),
            "contested": [],
            "conflicts": [],
            "cover": None,
        }
    contested: list[dict[str, Any]] = []
    for name, attr in fused.vehicle.items():
        if not attr.contested:
            continue
        contested.append(
            {
                "name": name,
                "value": _json_atom(attr.value),
                "candidates": [
                    {
                        "value": _json_atom(item.value),
                        "source_id": item.source_id,
                        "relation": item.relation,
                    }
                    for item in attr.candidates
                ],
            }
        )
    if fused.cover.contested:
        contested.append(
            {
                "name": "cover_status",
                "value": _json_atom(fused.cover.value),
                "candidates": [
                    {
                        "value": _json_atom(item.value),
                        "source_id": item.source_id,
                        "relation": item.relation,
                    }
                    for item in fused.cover.candidates
                ],
            }
        )
    conflicts = [
        {
            "class": flag.kind.value,
            "severity": flag.severity.value,
            "detail": flag.detail,
            "label": _conflict_label(flag.kind.value),
        }
        for flag in fused.conflicts
    ]
    return {
        "present": True,
        "empty_reason": "",
        "contested": contested,
        "conflicts": conflicts,
        "cover": _json_atom(fused.cover.value),
    }


def mapped_values_payload(
    evaluation: Evaluation,
    store: CorrespondenceStore | None,
) -> list[dict[str, Any]]:
    response = evaluation.response
    if response is None:
        return []
    rows: list[dict[str, Any]] = []
    for attr_name, global_relation, field in _PANEL_FIELDS:
        table = getattr(response, attr_name)
        if not isinstance(table, dict):
            continue
        env = table.get(field)
        if not isinstance(env, AttributeEnvelope):
            continue
        rows.append(_mapped_row(env, global_relation, field, store))
    if isinstance(response.cover, AttributeEnvelope):
        rows.append(
            _mapped_row(response.cover, "InsuranceCover", "cover_status", store)
        )
    return rows


def trace_document(
    evaluation: Evaluation,
    store: CorrespondenceStore | None = None,
) -> dict[str, Any]:
    """The JSON the GUI renders. Silence and emptiness stay distinct."""
    query = evaluation.query
    unfold = evaluation.plan.unfold
    sources = execution_payload(evaluation)["sources"]
    degraded = any(item["chip_state"] == "no-response" for item in sources)
    canonical = None
    if evaluation.fused is not None:
        canonical = evaluation.fused.vrn
    elif evaluation.response is not None:
        canonical = evaluation.response.vrn
    else:
        canonical = _plate_value(query)
    return {
        "kind": "trace",
        "canonical": canonical,
        "degraded": degraded,
        "query": query_payload(query),
        "unfolding": unfolding_payload(unfold),
        "literals": literals_payload(unfold),
        "subqueries": subqueries_payload(unfold),
        "plan": plan_payload(evaluation.plan),
        "execution": execution_payload(evaluation),
        "normalization": normalization_payload(evaluation),
        "resolution": resolution_payload(evaluation),
        "fusion": fusion_payload(evaluation),
        "mapped_values": mapped_values_payload(evaluation, store),
    }


def lookup_trace(
    app_root: Path,
    *,
    query_label: str = "Q1",
    vrn: str = "",
    catalog: SourceCatalog | None = None,
    descriptors: Mapping[str, SourceDescriptor] | None = None,
    store: CorrespondenceStore | None = None,
) -> dict[str, Any]:
    """Dispatch a demonstrable query and return the §19.3 document."""
    query = _select_query(query_label, vrn)
    held_catalog = catalog if catalog is not None else SourceCatalog.from_app(app_root)
    held_desc = descriptors if descriptors is not None else load_wrapper_descriptors()
    held_store = store if store is not None else load_store(app_root)
    snapshot = held_store.accepted_set()
    evaluation = evaluate_query(
        query, held_catalog, held_desc,
        accepted=snapshot.members, mapping_version=snapshot.content_hash,
    )
    return trace_document(evaluation, held_store)


def _select_query(query_label: str, vrn: str) -> GlobalQuery:
    label = query_label.strip().upper() or "Q1"
    if label == "Q1":
        plate = vrn.strip()
        if not plate:
            raise ValueError("vrn is required for Q1")
        return q1_for_vrn(canon_vrn(plate))
    for query in DEMONSTRABLE:
        if query.label == label:
            return query
    known = ", ".join(item.label or "?" for item in DEMONSTRABLE)
    raise ValueError(f"unknown query {query_label!r} — known: {known}")


def _plate_value(query: GlobalQuery) -> str | None:
    for pred in query.predicates:
        if isinstance(pred, GlobalEquality) and pred.attribute.attribute == "vrn":
            return str(pred.value)
    return None


def _global_predicate_line(query: GlobalQuery) -> str | None:
    if not query.predicates:
        return None
    pred = query.predicates[0]
    if isinstance(pred, GlobalEquality):
        return f"{pred.attribute.qualified} = {pred.value!r}"
    if isinstance(pred, GlobalMembership):
        return f"{pred.attribute.qualified} IN {pred.values!r}"
    return f"{pred.attribute.qualified} {pred.op.value}"


def _invert_target(detail: str) -> str:
    if "→" in detail:
        rhs = detail.split("→", 1)[1]
        if " = " in rhs:
            return rhs.split(" = ", 1)[0].strip()
        return rhs.strip()
    return detail


def _format_from_detail(detail: str) -> str:
    if "(" in detail and detail.endswith(")"):
        inner = detail[detail.rfind("(") + 1 : -1]
        if inner and " " not in inner and inner.isupper():
            return inner
    return ""


def _predicate_doc(pred: object) -> dict[str, Any]:
    if isinstance(pred, EqualityPredicate):
        return {
            "attribute": pred.attribute,
            "op": "=",
            "value": pred.value,
            "display": f"{pred.attribute} = {pred.value!r}",
        }
    if isinstance(pred, MembershipPredicate):
        return {
            "attribute": pred.attribute,
            "op": "IN",
            "value": list(pred.values),
            "display": f"{pred.attribute} IN {pred.values!r}",
        }
    if isinstance(pred, RangePredicate):
        return {
            "attribute": pred.attribute,
            "op": "RANGE",
            "value": {"lower": pred.lower, "upper": pred.upper},
            "display": f"{pred.attribute} RANGE {pred.lower!r} .. {pred.upper!r}",
        }
    return {"attribute": "", "op": "?", "value": None, "display": repr(pred)}


def _json_atom(value: object) -> str | int | float | bool | None:
    if value is None:
        return None
    if isinstance(value, bool | int | float):
        return value
    return str(value)


def _conflict_label(kind: str) -> str:
    return {
        "OVERLAPPING_POLICIES": "overlapping policies",
        "TIMELINE_ANOMALY": "timeline anomaly",
        "SCRAPPED_ON_ROAD": "scrapped on the road",
        "THEFT_WITH_LATER_POLICY": "theft with a later policy",
        "BODY_TYPE_MISMATCH": "body-type mismatch",
        "SOURCE_INTEGRITY_ERROR": "source integrity error",
    }.get(kind, kind.replace("_", " ").lower())


def _fusion_chains(fused: FusedRecord) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for name, attr in fused.vehicle.items():
        for cand in attr.candidates:
            for step in cand.chain:
                steps.append(
                    {
                        "stage": "vehicle",
                        "source_id": cand.source_id,
                        "relation": cand.relation,
                        "attribute": name,
                        "op": step.op,
                        "detail": step.detail,
                        "input": step.input,
                        "output": step.output,
                    }
                )
    for policy in fused.policies:
        for step in policy.pol_status_chain:
            steps.append(
                {
                    "stage": "insurance",
                    "source_id": policy.source_id,
                    "relation": "policy",
                    "attribute": "pol_status",
                    "op": step.op,
                    "detail": step.detail,
                    "input": step.input,
                    "output": step.output,
                }
            )
    for adverse in fused.adverse:
        for step in adverse.resolution_chain:
            steps.append(
                {
                    "stage": "adverse",
                    "source_id": adverse.source_id,
                    "relation": adverse.source_relation,
                    "attribute": "resolution",
                    "op": step.op,
                    "detail": step.detail,
                    "input": step.input,
                    "output": step.output,
                }
            )
    return steps


def _mapped_row(
    env: AttributeEnvelope,
    global_relation: str,
    global_attribute: str,
    store: CorrespondenceStore | None,
) -> dict[str, Any]:
    accepted_by = _accepted_by(
        store,
        env.source_id,
        env.source_relation,
        env.source_attribute,
        global_relation,
        global_attribute,
    )
    href = "/review?" + urlencode(
        {
            "correspondence": env.correspondence_id,
            "source": env.source_id,
            "relation": env.source_relation,
            "attribute": env.source_attribute,
            "global_relation": global_relation,
            "global_attribute": global_attribute,
            "rule": env.mapping_rule_id,
        }
    )
    return {
        "label": global_attribute.replace("_", " "),
        "value": env.value,
        "source_id": env.source_id,
        "source_relation": env.source_relation,
        "source_attribute": env.source_attribute,
        "mapping_rule_id": env.mapping_rule_id,
        "correspondence_id": env.correspondence_id,
        "accepted_by": accepted_by,
        "global_relation": global_relation,
        "global_attribute": global_attribute,
        "href": href,
    }


def _accepted_by(
    store: CorrespondenceStore | None,
    source_id: str,
    source_relation: str,
    source_attribute: str,
    global_relation: str,
    global_attribute: str,
) -> str:
    if not source_id or not source_attribute:
        return "named pairing"
    if store is None:
        return "named pairing"
    try:
        item = store.get(
            (
                source_id,
                source_relation,
                source_attribute,
                global_relation,
                global_attribute,
            )
        )
    except KeyError:
        return "named pairing"
    if item.state is ReviewState.ACCEPTED:
        return item.actor or "accepted-set"
    return f"store:{item.state.value}"

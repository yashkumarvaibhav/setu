"""Assemble the `§15` evidence envelope (`SETU-0034`, `C§8.3`).

Normalization records the transform chain. Fusion retains every candidate.
This module does not reconstruct either: it names the mapping rule, stamps
the response-level source dispositions, and refuses to emit a bare value
where an envelope is required.

A source that did not answer and a source that answered nothing are
disjoint lists on the response envelope (`§14.2`). Collapsing them here
would hand the verdict engine a `LEFT JOIN`.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from common.descriptor import SourceDescriptor
from common.envelope import (
    AttributeEnvelope,
    EnvelopedAdverse,
    EnvelopedEnforcement,
    EnvelopedPolicy,
    EnvelopedSighting,
    FailedSource,
    IdentityProvenance,
    NamedReason,
    Q1Response,
    ResponseEnvelope,
    SourceLatency,
    TransformRecord,
    ValueProvenance,
    json_atom,
)
from common.result import Answered, NoResponse, Outcome, SourceResult
from mapping.rules import GlobalView, MappingRule, pairing_label
from mapping.views import GAV_VIEWS
from match.global_schema import GLOBAL_ATTRIBUTE_INDEX
from match.store import HEAD_NAME, STORE_RELATIVE
from mediator.execute import SourceReport, SourceState
from mediator.fuse import (
    FusedAdverse,
    FusedAttribute,
    FusedPolicy,
    FusedRecord,
    FusedSighting,
    FusionInput,
    ValueCandidate,
    fuse,
)
from mediator.normalize import NormalizedValue, TransformStep, canon_vrn
from mediator.resolve import VehicleResolution, resolve_identity

_UNSET: object = object()

KNOWN_SOURCES: tuple[str, ...] = ("rto", "insurance", "anpr", "theft", "morth")
_OWNER_ATTRS: frozenset[str] = GLOBAL_ATTRIBUTE_INDEX["Owner"] - {"vrn"}
_VEHICLE_ATTRS: frozenset[str] = GLOBAL_ATTRIBUTE_INDEX["Vehicle"] - {"vrn"}

_LEGAL_SOURCE: Mapping[str, tuple[str, str, str]] = {
    "fitness_valid_upto": ("rto", "fitness", "fitness_valid_upto"),
    "puc_valid_upto": ("rto", "fitness", "puc_valid_upto"),
    "hp_active": ("rto", "hypothecation", "hp_active"),
    "financier": ("rto", "hypothecation", "financier_name"),
}

_ENFORCEMENT_SOURCE: Mapping[str, str] = {
    "vrn": "vehicle_id",
    "case_ref": "case_ref",
    "opened_on": "opened_on",
    "category": "category",
    "severity": "severity",
    "case_status": "status",
}


class EnvelopeGap(ValueError):
    """A Q1 attribute could not be given a complete envelope."""


def require_envelope(envelope: AttributeEnvelope) -> AttributeEnvelope:
    """The typed hole a bare value cannot fall through. `mypy --strict` enforces it."""
    return envelope


@dataclass(frozen=True)
class EnvelopeInput:
    fused: FusedRecord
    fusion: FusionInput
    reports: tuple[SourceReport, ...]
    mapping_set_version: str
    identity: VehicleResolution | None = None


def mapping_set_version(root: Path | None = None) -> str:
    """Accepted-set content hash (`§8.3`), or a catalog digest when no store exists."""
    if root is not None:
        head = root / STORE_RELATIVE / HEAD_NAME
        if head.is_file():
            digest = head.read_text(encoding="utf-8").strip()
            if digest:
                return digest
    payload = ",".join(
        f"{view.relation}:{rule.rule_id}" for view in GAV_VIEWS for rule in view.rules
    )
    return "gav:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def source_reports_from_results(
    results: Mapping[tuple[str, str], SourceResult[Any]],
    *,
    pruned: Mapping[str, str] | None = None,
    blocked: Mapping[str, str] | None = None,
    known: Sequence[str] = KNOWN_SOURCES,
) -> tuple[SourceReport, ...]:
    """Build `SourceReport`s from fusion input. Pruned wins over leftover rows."""
    pruned = dict(pruned or {})
    blocked = dict(blocked or {})
    by_source: dict[str, list[SourceResult[Any]]] = {}
    for (source_id, _relation), result in results.items():
        by_source.setdefault(source_id, []).append(result)
    reports: list[SourceReport] = []
    seen: set[str] = set()
    for source_id in known:
        seen.add(source_id)
        reports.append(_one_report(source_id, by_source.get(source_id, []), pruned, blocked))
    for source_id in sorted(by_source):
        if source_id not in seen:
            reports.append(_one_report(source_id, by_source[source_id], pruned, blocked))
    for source_id, reason in pruned.items():
        if source_id not in seen:
            reports.append(_one_report(source_id, [], {source_id: reason}, blocked))
    return tuple(reports)


def assemble(inp: EnvelopeInput, views: Sequence[GlobalView] = GAV_VIEWS) -> Q1Response:
    """Q1 payload: every present attribute is an `AttributeEnvelope`."""
    fused = inp.fused
    fusion = inp.fusion
    fallback = _any_retrieved(fusion)
    response = _response_envelope(inp)
    identity = envelop_identity(inp.identity or resolve_identity(fused.vrn))
    vehicle = _panel(fused, _VEHICLE_ATTRS, "Vehicle", views, fallback)
    owner = _panel(fused, _OWNER_ATTRS, "Owner", views, fallback)
    vrn_cell = _row_cell(fusion, "rto", "registration", "registration_mark", fused.vrn)
    if vrn_cell is not None:
        vehicle = {
            "vrn": _from_cell(vrn_cell, "Vehicle", "vrn", views, value=fused.vrn),
            **vehicle,
        }
        owner = {
            "vrn": _from_cell(vrn_cell, "Owner", "vrn", views, value=fused.vrn),
            **owner,
        }
    return Q1Response(
        vrn=fused.vrn,
        response=response,
        identity=identity,
        vehicle=vehicle,
        owner=owner,
        legal=_legal_panel(fusion, fused.vrn, views, fallback),
        cover=_cover_envelope(fused, fusion, views, fallback),
        policies=tuple(
            _policy_envelope(item, fusion, views, fallback) for item in fused.policies
        ),
        adverse=tuple(
            _adverse_envelope(item, fusion, views, fallback) for item in fused.adverse
        ),
        sightings=tuple(
            _sighting_envelope(item, fusion, views, fallback) for item in fused.sightings
        ),
        enforcement=_enforcement_rows(fusion, fused.vrn, views, fallback),
    )


def assemble_from_fusion(
    fusion: FusionInput,
    *,
    mapping_set_version: str = "test",
    pruned: Mapping[str, str] | None = None,
    blocked: Mapping[str, str] | None = None,
    identity: VehicleResolution | None = None,
) -> Q1Response:
    """Test/owner-check entry: fuse, then envelope, with no live wrappers."""
    fused = fuse(fusion)
    reports = source_reports_from_results(
        fusion.results, pruned=pruned, blocked=blocked
    )
    return assemble(
        EnvelopeInput(
            fused=fused,
            fusion=fusion,
            reports=reports,
            mapping_set_version=mapping_set_version,
            identity=identity,
        )
    )


def envelop_identity(resolution: VehicleResolution) -> IdentityProvenance:
    """Thread `§12` evidence into the envelope. Silence is not an empty candidate set."""
    chain = (
        TransformRecord(
            op="canon_vrn",
            detail="D-005",
            input=str(resolution.observed),
            output=resolution.observed_canon,
        ),
    )
    anchor = None if resolution.anchor_outcome is None else resolution.anchor_outcome.value
    return IdentityProvenance(
        outcome=resolution.outcome.value,
        observed=str(resolution.observed),
        observed_canon=resolution.observed_canon,
        resolved_vrn=resolution.resolved_vrn,
        path=resolution.path.value,
        reason=resolution.reason,
        transform_chain=chain,
        candidates=tuple(item.vrn for item in resolution.candidates),
        anchor_outcome=anchor,
    )


def lookup_mapping_rule(
    source_id: str,
    source_relation: str,
    source_attribute: str,
    target_relation: str,
    target_attribute: str,
    views: Sequence[GlobalView] = GAV_VIEWS,
) -> MappingRule | None:
    for view in views:
        if view.relation != target_relation:
            continue
        for rule in view.rules:
            if rule.target_attribute != target_attribute:
                continue
            if rule.source != source_id or rule.source_relation != source_relation:
                continue
            if rule.source_attribute is None or rule.source_attribute == source_attribute:
                return rule
    return None


def _one_report(
    source_id: str,
    items: Sequence[SourceResult[Any]],
    pruned: Mapping[str, str],
    blocked: Mapping[str, str],
) -> SourceReport:
    if source_id in pruned:
        return SourceReport(
            source_id=source_id,
            state=SourceState.PRUNED,
            reason=pruned[source_id],
            budget_ms=0,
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
            budget_ms=0,
            wave=None,
            latency_ms=None,
            row_count=None,
            outcome=None,
            failure_reason=None,
        )
    if not items:
        return SourceReport(
            source_id=source_id,
            state=SourceState.BLOCKED,
            reason=f"{source_id} was not in the executed plan",
            budget_ms=0,
            wave=None,
            latency_ms=None,
            row_count=None,
            outcome=None,
            failure_reason=None,
        )
    latency = max(item.latency_ms for item in items)
    failure = next((item.reason for item in items if isinstance(item, NoResponse)), None)
    rows = sum(
        len(item.payload) if isinstance(item, Answered) else 0 for item in items
    )
    if failure is not None:
        outcome = Outcome.NO_RESPONSE
        row_count: int | None = None
    elif any(isinstance(item, Answered) for item in items):
        outcome = Outcome.ANSWERED
        row_count = rows
    else:
        outcome = Outcome.ANSWERED_EMPTY
        row_count = 0
    return SourceReport(
        source_id=source_id,
        state=SourceState.CALLED,
        reason="dispatched",
        budget_ms=0,
        wave=0,
        latency_ms=latency,
        row_count=row_count,
        outcome=outcome,
        failure_reason=failure,
    )


def _response_envelope(inp: EnvelopeInput) -> ResponseEnvelope:
    called: list[str] = []
    answered: list[str] = []
    empty: list[str] = []
    pruned: list[NamedReason] = []
    failed: list[FailedSource] = []
    blocked: list[NamedReason] = []
    latency: list[SourceLatency] = []
    for report in inp.reports:
        latency.append(
            SourceLatency(source_id=report.source_id, latency_ms=report.latency_ms)
        )
        if report.state is SourceState.PRUNED:
            pruned.append(NamedReason(source_id=report.source_id, reason=report.reason))
            continue
        if report.state is SourceState.BLOCKED:
            blocked.append(NamedReason(source_id=report.source_id, reason=report.reason))
            continue
        called.append(report.source_id)
        if report.outcome is Outcome.NO_RESPONSE:
            reason = (
                report.failure_reason.value if report.failure_reason is not None else "NO_RESPONSE"
            )
            failed.append(
                FailedSource(source_id=report.source_id, reason=reason, detail=report.reason)
            )
            continue
        if report.outcome is Outcome.ANSWERED_EMPTY:
            answered.append(report.source_id)
            empty.append(report.source_id)
            continue
        if report.outcome is Outcome.ANSWERED:
            answered.append(report.source_id)
    failed_ids = {item.source_id for item in failed}
    empty_set = set(empty)
    if failed_ids & empty_set:
        raise EnvelopeGap(
            "a source cannot both fail and answer empty — that collapse is §14.2"
        )
    return ResponseEnvelope(
        sources_called=tuple(called),
        sources_answered=tuple(answered),
        sources_answered_empty=tuple(empty),
        sources_pruned=tuple(pruned),
        sources_failed=tuple(failed),
        sources_blocked=tuple(blocked),
        latency=tuple(latency),
        asof=inp.fused.asof,
        mapping_set_version=inp.mapping_set_version,
    )


def _panel(
    fused: FusedRecord,
    names: frozenset[str],
    target: str,
    views: Sequence[GlobalView],
    fallback: datetime,
) -> dict[str, AttributeEnvelope]:
    out: dict[str, AttributeEnvelope] = {}
    for name, attr in fused.vehicle.items():
        if name not in names:
            continue
        out[name] = _from_fused(attr, target, name, views, fallback)
    return out


def _from_fused(
    attr: FusedAttribute,
    target: str,
    name: str,
    views: Sequence[GlobalView],
    fallback: datetime,
) -> AttributeEnvelope:
    alts = tuple(_from_candidate(item, target, name, views, fallback) for item in attr.candidates)
    display = _display_candidate(attr)
    if display is None:
        raise EnvelopeGap(f"{target}.{name} has no candidate to envelope")
    base = _from_candidate(display, target, name, views, fallback)
    return AttributeEnvelope(
        value=json_atom(attr.value),
        source_id=base.source_id,
        source_relation=base.source_relation,
        source_attribute=base.source_attribute,
        mapping_rule_id=base.mapping_rule_id,
        correspondence_id=base.correspondence_id,
        retrieved_at=base.retrieved_at,
        transform_chain=base.transform_chain,
        contested=attr.contested,
        alternatives=alts,
    )


def _display_candidate(attr: FusedAttribute) -> ValueCandidate | None:
    for item in attr.candidates:
        if json_atom(item.value) == json_atom(attr.value):
            return item
    if attr.candidates:
        return attr.candidates[0]
    return None


def _from_candidate(
    item: ValueCandidate,
    target: str,
    name: str,
    views: Sequence[GlobalView],
    fallback: datetime,
) -> ValueProvenance:
    rule = lookup_mapping_rule(
        item.source_id, item.relation, item.attribute, target, name, views
    )
    if rule is None:
        raise EnvelopeGap(
            f"no mapping rule for {item.source_id}.{item.relation}.{item.attribute} "
            f"→ {target}.{name}"
        )
    retrieved = item.retrieved_at if item.retrieved_at is not None else fallback
    return ValueProvenance(
        value=json_atom(item.value),
        source_id=item.source_id,
        source_relation=item.relation,
        source_attribute=item.attribute,
        mapping_rule_id=rule.rule_id,
        correspondence_id=_correspondence(rule),
        retrieved_at=retrieved,
        transform_chain=_chain(item.chain),
    )


def _from_cell(
    cell: NormalizedValue,
    target: str,
    name: str,
    views: Sequence[GlobalView],
    *,
    value: object = _UNSET,
    extra: tuple[TransformStep, ...] = (),
    contested: bool = False,
    alternatives: tuple[ValueProvenance, ...] = (),
    source_attribute: str | None = None,
    retrieved_at: datetime | None = None,
) -> AttributeEnvelope:
    attr_name = cell.attribute if source_attribute is None else source_attribute
    rule = lookup_mapping_rule(
        cell.source_id, cell.relation, attr_name, target, name, views
    )
    if rule is None:
        raise EnvelopeGap(
            f"no mapping rule for {cell.source_id}.{cell.relation}.{attr_name} → {target}.{name}"
        )
    stamp = cell.retrieved_at if cell.retrieved_at is not None else retrieved_at
    if stamp is None:
        raise EnvelopeGap(
            f"{cell.source_id}.{cell.relation}.{attr_name} has no retrieved_at"
        )
    display = json_atom(cell.value) if value is _UNSET else json_atom(value)
    return AttributeEnvelope(
        value=display,
        source_id=cell.source_id,
        source_relation=cell.relation,
        source_attribute=attr_name,
        mapping_rule_id=rule.rule_id,
        correspondence_id=_correspondence(rule),
        retrieved_at=stamp,
        transform_chain=_chain((*cell.chain, *extra)),
        contested=contested,
        alternatives=alternatives,
    )


def _cover_envelope(
    fused: FusedRecord,
    fusion: FusionInput,
    views: Sequence[GlobalView],
    fallback: datetime,
) -> AttributeEnvelope | None:
    outcome = fused.source_outcome("insurance")
    if outcome is Outcome.NO_RESPONSE or outcome is None:
        return None
    if fused.cover.candidates:
        return _from_fused(fused.cover, "InsuranceCover", "cover_status", views, fallback)
    rule = lookup_mapping_rule(
        "insurance", "policy", "pol_status", "InsuranceCover", "cover_status", views
    )
    if rule is None:
        raise EnvelopeGap("MR-011 missing from InsuranceCover")
    retrieved = _source_retrieved(fusion, "insurance") or fallback
    return AttributeEnvelope(
        value=None,
        source_id="insurance",
        source_relation="policy",
        source_attribute="pol_status",
        mapping_rule_id=rule.rule_id,
        correspondence_id=_correspondence(rule),
        retrieved_at=retrieved,
        transform_chain=(),
        contested=False,
        alternatives=(),
    )


def _policy_envelope(
    item: FusedPolicy,
    fusion: FusionInput,
    views: Sequence[GlobalView],
    fallback: datetime,
) -> EnvelopedPolicy:
    row = _policy_row(fusion, item.policy_no)
    if row is None:
        raise EnvelopeGap(f"policy {item.policy_no} has no normalized row")
    retrieved = item.retrieved_at or fallback

    def field(
        name: str, source_attr: str, value: object, extra: tuple[TransformStep, ...] = ()
    ) -> AttributeEnvelope:
        cell = row.get(source_attr)
        if cell is None:
            raise EnvelopeGap(f"policy {item.policy_no} missing {source_attr}")
        return _from_cell(cell, "InsuranceCover", name, views, value=value, extra=extra)

    insurer = _insurer_name_cell(fusion, item)
    cover_extra = (
        TransformStep(
            op="cover_status",
            detail="§9.8",
            input="" if item.pol_status_raw is None else str(item.pol_status_raw),
            output=item.cover_status,
        ),
    )
    vrn_cell = row.get("vehicle_regn")
    if vrn_cell is None:
        raise EnvelopeGap(f"policy {item.policy_no} missing vehicle_regn")
    return EnvelopedPolicy(
        vrn=_from_cell(vrn_cell, "InsuranceCover", "vrn", views, value=canon_vrn(vrn_cell.value)),
        policy_no=field("policy_no", "policy_no", item.policy_no),
        insurer_name=_from_cell(
            insurer, "InsuranceCover", "insurer_name", views, value=item.insurer_name
        )
        if insurer is not None
        else _constant_from_rule(
            "insurance",
            "insurer",
            "insurer_name",
            "InsuranceCover",
            "insurer_name",
            item.insurer_name,
            retrieved,
            views,
        ),
        cover_type=field("cover_type", "cover_type", item.cover_type),
        valid_from=field("valid_from", "start_dt", item.valid_from),
        valid_to=field("valid_to", "end_dt", item.valid_to),
        cover_status=field("cover_status", "pol_status", item.cover_status, extra=cover_extra),
    )


def _insurer_name_cell(fusion: FusionInput, item: FusedPolicy) -> NormalizedValue | None:
    result = fusion.results.get(("insurance", "insurer"))
    if not isinstance(result, Answered) or item.insurer_name is None:
        return None
    for row in result.payload:
        name = row.get("insurer_name")
        if name is not None and json_atom(name.value) == json_atom(item.insurer_name):
            return name
    return None


def _adverse_envelope(
    item: FusedAdverse,
    fusion: FusionInput,
    views: Sequence[GlobalView],
    fallback: datetime,
) -> EnvelopedAdverse:
    retrieved = item.retrieved_at or fallback
    vrn_attr = "veh_reg_num"
    row = _row_for_vrn(fusion, item.source_id, item.source_relation, fusion.vrn)
    if row is None:
        raise EnvelopeGap(f"adverse {item.reference} has no normalized row")
    vrn_cell = row.get(vrn_attr)
    if vrn_cell is None:
        raise EnvelopeGap(f"adverse {item.reference} missing {vrn_attr}")

    def field(name: str, source_attr: str, value: object) -> AttributeEnvelope:
        cell = row.get(source_attr)
        if cell is None:
            raise EnvelopeGap(f"adverse {item.reference} missing {source_attr}")
        extra: tuple[TransformStep, ...] = ()
        if name == "resolution":
            extra = tuple(
                step
                for step in item.resolution_chain
                if step not in cell.chain
            )
            return _from_cell(cell, "Adverse", name, views, value=value, extra=extra)
        return _from_cell(cell, "Adverse", name, views, value=value)

    if item.kind == "THEFT":
        kind_env = _constant_from_rule(
            "theft", "theft_report", "", "Adverse", "kind", "THEFT", retrieved, views
        )
        return EnvelopedAdverse(
            vrn=_from_cell(vrn_cell, "Adverse", "vrn", views, value=canon_vrn(vrn_cell.value)),
            reference=field("reference", "fir_no", item.reference),
            kind=kind_env,
            occurred_on=field("occurred_on", "reported_on", item.occurred_on),
            detail=field("detail", "police_station", item.detail),
            resolution=field("resolution", "recovery_status", item.resolution),
        )
    kind_env = _constant_from_rule(
        "theft", "scrappage", "", "Adverse", "kind", "SCRAPPAGE", retrieved, views
    )
    return EnvelopedAdverse(
        vrn=_from_cell(vrn_cell, "Adverse", "vrn", views, value=canon_vrn(vrn_cell.value)),
        reference=field("reference", "cert_no", item.reference),
        kind=kind_env,
        occurred_on=field("occurred_on", "scrapped_on", item.occurred_on),
        detail=field("detail", "facility_name", item.detail),
        resolution=_constant_from_rule(
            "theft", "scrappage", "", "Adverse", "resolution", "OPEN", retrieved, views
        ),
    )


def _sighting_envelope(
    item: FusedSighting,
    fusion: FusionInput,
    views: Sequence[GlobalView],
    fallback: datetime,
) -> EnvelopedSighting:
    row = _row_by_key(fusion, "anpr", "plate_reads", "read_id", item.read_id)
    if row is None:
        raise EnvelopeGap(f"sighting {item.read_id!r} has no plate_reads row")
    vrn_cell = row.get("plate_text")
    read_cell = row.get("read_id")
    seen_cell = row.get("captured_at")
    cam_cell = row.get("camera_id")
    if vrn_cell is None or read_cell is None or seen_cell is None or cam_cell is None:
        raise EnvelopeGap(f"sighting {item.read_id!r} is missing a mapped cell")
    obs = _row_by_key(fusion, "anpr", "observed_vehicle", "read_id", item.read_id)
    body_cell = None if obs is None else obs.get("body_type")
    cam = _row_by_key(fusion, "anpr", "cameras", "camera_id", item.camera_id)
    loc_cell = None if cam is None else cam.get("location_name")
    retrieved = seen_cell.retrieved_at or fallback

    def missing(name: str, source: tuple[str, str, str], value: object) -> AttributeEnvelope:
        rule = lookup_mapping_rule(source[0], source[1], source[2], "Sighting", name, views)
        if rule is None:
            raise EnvelopeGap(f"no mapping rule for Sighting.{name}")
        return AttributeEnvelope(
            value=json_atom(value),
            source_id=source[0],
            source_relation=source[1],
            source_attribute=source[2],
            mapping_rule_id=rule.rule_id,
            correspondence_id=_correspondence(rule),
            retrieved_at=retrieved,
            transform_chain=(),
        )

    return EnvelopedSighting(
        vrn=_from_cell(vrn_cell, "Sighting", "vrn", views, value=canon_vrn(vrn_cell.value)),
        read_id=_from_cell(read_cell, "Sighting", "read_id", views, value=item.read_id),
        seen_at=_from_cell(seen_cell, "Sighting", "seen_at", views, value=item.seen_at),
        camera_id=_from_cell(cam_cell, "Sighting", "camera_id", views, value=item.camera_id),
        location=_from_cell(loc_cell, "Sighting", "location", views, value=item.location)
        if loc_cell is not None
        else missing("location", ("anpr", "cameras", "location_name"), item.location),
        body_type_seen=_from_cell(
            body_cell, "Sighting", "body_type_seen", views, value=item.body_type
        )
        if body_cell is not None
        else missing(
            "body_type_seen", ("anpr", "observed_vehicle", "body_type"), item.body_type
        ),
    )


def _legal_panel(
    fusion: FusionInput,
    vrn: str,
    views: Sequence[GlobalView],
    fallback: datetime,
) -> dict[str, AttributeEnvelope]:
    out: dict[str, AttributeEnvelope] = {}
    fitness = _row_for_vrn(fusion, "rto", "fitness", vrn)
    hp = _row_for_vrn(fusion, "rto", "hypothecation", vrn)
    if fitness is not None:
        mark = fitness.get("registration_mark")
        if mark is not None:
            out["vrn"] = _from_cell(
                mark, "Legal", "vrn", views, value=vrn, retrieved_at=fallback
            )
        for name in ("fitness_valid_upto", "puc_valid_upto"):
            source = _LEGAL_SOURCE[name]
            cell = fitness.get(source[2])
            if cell is not None:
                out[name] = _from_cell(cell, "Legal", name, views, retrieved_at=fallback)
    if hp is not None:
        for name in ("hp_active", "financier"):
            source = _LEGAL_SOURCE[name]
            cell = hp.get(source[2])
            if cell is not None:
                out[name] = _from_cell(cell, "Legal", name, views, retrieved_at=fallback)
    return out


def _enforcement_rows(
    fusion: FusionInput,
    vrn: str,
    views: Sequence[GlobalView],
    fallback: datetime,
) -> tuple[EnvelopedEnforcement, ...]:
    del fallback
    result = fusion.results.get(("morth", "enforcement_case"))
    if not isinstance(result, Answered):
        return ()
    rows: list[EnvelopedEnforcement] = []
    for row in result.payload:
        mark = row.get("vehicle_id")
        if mark is None or canon_vrn(mark.value) != vrn:
            continue
        rows.append(
            EnvelopedEnforcement(
                vrn=_from_cell(mark, "Enforcement", "vrn", views, value=vrn),
                case_ref=_row_field(row, "case_ref", "Enforcement", "case_ref", views),
                opened_on=_row_field(row, "opened_on", "Enforcement", "opened_on", views),
                category=_row_field(row, "category", "Enforcement", "category", views),
                severity=_row_field(row, "severity", "Enforcement", "severity", views),
                case_status=_row_field(row, "status", "Enforcement", "case_status", views),
            )
        )
    return tuple(rows)


def _row_field(
    row: Mapping[str, NormalizedValue],
    source_attr: str,
    target: str,
    name: str,
    views: Sequence[GlobalView],
) -> AttributeEnvelope:
    cell = row.get(source_attr)
    if cell is None:
        raise EnvelopeGap(f"{target} missing {source_attr}")
    return _from_cell(cell, target, name, views)


def _constant_from_rule(
    source_id: str,
    source_relation: str,
    source_attribute: str,
    target: str,
    name: str,
    value: object,
    retrieved: datetime,
    views: Sequence[GlobalView],
) -> AttributeEnvelope:
    rule = lookup_mapping_rule(source_id, source_relation, source_attribute, target, name, views)
    if rule is None:
        raise EnvelopeGap(f"no mapping rule for constant {target}.{name}")
    chain = (
        TransformRecord(
            op="derive",
            detail=str(json_atom(value) or ""),
            input="",
            output=str(json_atom(value) or ""),
        ),
    )
    return AttributeEnvelope(
        value=json_atom(value),
        source_id=source_id,
        source_relation=source_relation,
        source_attribute=source_attribute,
        mapping_rule_id=rule.rule_id,
        correspondence_id=_correspondence(rule),
        retrieved_at=retrieved,
        transform_chain=chain,
    )


def _policy_row(fusion: FusionInput, policy_no: str) -> dict[str, NormalizedValue] | None:
    result = fusion.results.get(("insurance", "policy"))
    if not isinstance(result, Answered):
        return None
    for row in result.payload:
        cell = row.get("policy_no")
        if cell is not None and json_atom(cell.value) == policy_no:
            return row
    return None


def _row_cell(
    fusion: FusionInput, source_id: str, relation: str, attribute: str, vrn: str
) -> NormalizedValue | None:
    row = _row_for_vrn(fusion, source_id, relation, vrn)
    if row is None:
        return None
    return row.get(attribute)


def _row_for_vrn(
    fusion: FusionInput, source_id: str, relation: str, vrn: str
) -> dict[str, NormalizedValue] | None:
    result = fusion.results.get((source_id, relation))
    if not isinstance(result, Answered):
        return None
    descriptor = fusion.descriptors[source_id]
    key = _shared_key(descriptor, relation)
    for row in result.payload:
        if key is None:
            return row
        cell = row.get(key)
        if cell is not None and canon_vrn(cell.value) == vrn:
            return row
    return None


def _row_by_key(
    fusion: FusionInput,
    source_id: str,
    relation: str,
    attribute: str,
    key: object,
) -> dict[str, NormalizedValue] | None:
    result = fusion.results.get((source_id, relation))
    if not isinstance(result, Answered):
        return None
    want = json_atom(key)
    for row in result.payload:
        cell = row.get(attribute)
        if cell is not None and json_atom(cell.value) == want:
            return row
    return None


def _shared_key(descriptor: SourceDescriptor, relation: str) -> str | None:
    key = descriptor.shared_key
    if relation in key.relations:
        return key.attribute
    return None


def _source_retrieved(fusion: FusionInput, source_id: str) -> datetime | None:
    for (sid, _relation), result in fusion.results.items():
        if sid == source_id:
            return result.retrieved_at
    return None


def _any_retrieved(fusion: FusionInput) -> datetime:
    for result in fusion.results.values():
        return result.retrieved_at
    raise EnvelopeGap("no source result carries retrieved_at")


def _chain(steps: Sequence[TransformStep]) -> tuple[TransformRecord, ...]:
    return tuple(
        TransformRecord(op=step.op, detail=step.detail, input=step.input, output=step.output)
        for step in steps
    )


def _correspondence(rule: MappingRule) -> str:
    if rule.provenance is not None:
        return rule.provenance.correspondence_id
    return pairing_label(rule)

"""Data fusion and conflict flags (`SETU-0033`, `§13`, `C§7.1` step 4).

Trust over accuracy (`§3.3`): fusion may choose a value to display but never
destroys the alternatives. A source that did not answer is not a source that
answered nothing (`§14.2`). Precedence describes the vehicle, not its fate
(`§13.2`).
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from common.descriptor import SourceDescriptor
from common.result import Answered, AnsweredEmpty, NoResponse, Outcome, SourceResult
from mapping.transforms import evaluate_cover_status
from mediator.normalize import (
    NormalizedRows,
    NormalizedValue,
    TransformStep,
    TypedNull,
    UnmappedValue,
    canon_vrn,
)
from mediator.resolve import body_type_agrees

SOURCE_PRECEDENCE: Mapping[str, int] = {
    "rto": 0,
    "insurance": 1,
    "theft": 2,
    "morth": 3,
    "anpr": 4,
}
"""Identity attributes only (`§13.2`). Lower wins."""

_REGISTRATION_IDENTITY = (
    "make",
    "model",
    "variant",
    "fuel",
    "vehicle_class",
    "chassis_no",
    "engine_no",
    "registered_on",
    "rto_code",
)

IDENTITY_PROJECTION: Mapping[tuple[str, str, str], str] = {
    **{("rto", "registration", name): name for name in _REGISTRATION_IDENTITY},
    ("rto", "owner", "owner_full_name"): "owner_name",
    ("rto", "owner", "father_name"): "father_name",
    ("rto", "owner", "address_line"): "address",
    ("rto", "owner", "city"): "city",
    ("rto", "owner", "state"): "state",
    ("rto", "owner", "pincode"): "pincode",
    ("rto", "owner", "mobile"): "mobile",
}

IDENTITY_GLOBAL_NAMES: frozenset[str] = frozenset(IDENTITY_PROJECTION.values()) | frozenset(
    _REGISTRATION_IDENTITY
)

INSURANCE_STANDING_ATTRS: frozenset[str] = frozenset(
    {"cover_status", "cover", "pol_status"}
)
ADVERSE_ATTRS: frozenset[str] = frozenset(
    {"resolution", "kind", "occurred_on", "reference", "detail"}
)

KNOWN_SOURCES: tuple[str, ...] = ("rto", "insurance", "anpr", "theft", "morth")


class ConflictClass(StrEnum):
    OVERLAPPING_POLICIES = "OVERLAPPING_POLICIES"
    TIMELINE_ANOMALY = "TIMELINE_ANOMALY"
    SCRAPPED_ON_ROAD = "SCRAPPED_ON_ROAD"
    THEFT_WITH_LATER_POLICY = "THEFT_WITH_LATER_POLICY"
    BODY_TYPE_MISMATCH = "BODY_TYPE_MISMATCH"
    SOURCE_INTEGRITY_ERROR = "SOURCE_INTEGRITY_ERROR"


class ConflictSeverity(StrEnum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class PrecedenceRejected(ValueError):
    """Precedence was asked to decide insurance standing or an adverse event (`§13.2`)."""


@dataclass(frozen=True)
class ValueCandidate:
    """One source's contribution to a fused attribute. Always retained (`§13.3`)."""

    value: object
    source_id: str
    relation: str
    attribute: str
    raw: object
    chain: tuple[TransformStep, ...] = ()
    record_id: str | None = None
    retrieved_at: datetime | None = None


@dataclass(frozen=True)
class FusedAttribute:
    name: str
    value: object | None
    contested: bool
    candidates: tuple[ValueCandidate, ...]
    integrity_error: bool = False
    record_id: str | None = None


@dataclass(frozen=True)
class FusedPolicy:
    policy_no: str
    insurer_name: str | None
    cover_type: str | None
    valid_from: date | None
    valid_to: date | None
    cover_status: str
    pol_status_raw: str | None
    pol_status_normalized: str | None
    source_id: str = "insurance"
    pol_status_chain: tuple[TransformStep, ...] = ()
    retrieved_at: datetime | None = None


@dataclass(frozen=True)
class FusedAdverse:
    reference: str
    kind: str
    occurred_on: date | None
    detail: str | None
    resolution: str
    recovery_raw: str | None
    source_id: str
    source_relation: str
    resolution_chain: tuple[TransformStep, ...] = ()
    retrieved_at: datetime | None = None


@dataclass(frozen=True)
class FusedSighting:
    read_id: object
    seen_at: datetime
    body_type: str | None
    camera_id: str | None
    location: str | None


@dataclass(frozen=True)
class ConflictFlag:
    kind: ConflictClass
    severity: ConflictSeverity
    detail: str


@dataclass(frozen=True)
class SourceView:
    source_id: str
    outcome: Outcome | None


@dataclass(frozen=True)
class FusionInput:
    vrn: str
    asof: date
    results: Mapping[tuple[str, str], SourceResult[NormalizedRows]]
    descriptors: Mapping[str, SourceDescriptor]


@dataclass(frozen=True)
class FusedRecord:
    vrn: str
    asof: date
    vehicle: Mapping[str, FusedAttribute]
    cover: FusedAttribute
    policies: tuple[FusedPolicy, ...]
    adverse: tuple[FusedAdverse, ...]
    sightings: tuple[FusedSighting, ...]
    conflicts: tuple[ConflictFlag, ...]
    sources: tuple[SourceView, ...]

    def source_outcome(self, source_id: str) -> Outcome | None:
        for item in self.sources:
            if item.source_id == source_id:
                return item.outcome
        return None

    @property
    def insurance_answered(self) -> bool:
        outcome = self.source_outcome("insurance")
        return outcome is Outcome.ANSWERED or outcome is Outcome.ANSWERED_EMPTY


type _Presence = Literal["absent", "silent", "empty", "answered"]


def apply_precedence(attribute: str, candidates: Sequence[ValueCandidate]) -> FusedAttribute:
    """Pick a display value for an identity attribute. Never for standing or fate."""
    if attribute in INSURANCE_STANDING_ATTRS:
        raise PrecedenceRejected(
            f"precedence does not apply to insurance standing ({attribute}); "
            "only insurance has standing (§13.2)"
        )
    if attribute in ADVERSE_ATTRS:
        raise PrecedenceRejected(
            f"precedence does not apply to adverse events ({attribute}); "
            "only theft has standing (§13.2)"
        )
    ordered = tuple(
        sorted(
            candidates,
            key=lambda item: (SOURCE_PRECEDENCE.get(item.source_id, 99), item.source_id),
        )
    )
    if not ordered:
        return FusedAttribute(name=attribute, value=None, contested=False, candidates=())
    display = ordered[0].value
    distinct = len({_cmp_key(item.value) for item in ordered}) > 1
    return FusedAttribute(
        name=attribute,
        value=display,
        contested=distinct,
        candidates=ordered,
    )


def fuse(inp: FusionInput) -> FusedRecord:
    """Consolidate one resolved vehicle. Pure: no I/O, no credentials."""
    vrn = canon_vrn(inp.vrn)
    tainted = _integrity_rows(inp, vrn)
    vehicle = _fuse_identity(inp, vrn, tainted)
    policies = _fuse_policies(inp, vrn, tainted)
    cover = _fuse_cover(policies)
    adverse = _fuse_adverse(inp, vrn, tainted)
    sightings = _fuse_sightings(inp, vrn, tainted)
    sources = _source_views(inp.results)
    conflicts = _detect_conflicts(
        inp=inp,
        vehicle=vehicle,
        policies=policies,
        adverse=adverse,
        sightings=sightings,
        tainted=tainted,
        sources=sources,
    )
    return FusedRecord(
        vrn=vrn,
        asof=inp.asof,
        vehicle=vehicle,
        cover=cover,
        policies=policies,
        adverse=adverse,
        sightings=sightings,
        conflicts=conflicts,
        sources=sources,
    )


def fusion_document(record: FusedRecord) -> dict[str, Any]:
    """Owner-check / trace shape. Contested fields keep every candidate."""
    return {
        "vrn": record.vrn,
        "asof": record.asof.isoformat(),
        "Vehicle": {name: _attr_doc(attr) for name, attr in record.vehicle.items()},
        "InsuranceCover": {
            "policies": [_policy_doc(item) for item in record.policies],
            "cover": {
                **_attr_doc(record.cover),
                "determining_policy_no": record.cover.record_id,
            },
        },
        "Adverse": [_adverse_doc(item) for item in record.adverse],
        "Sighting": [_sighting_doc(item) for item in record.sightings],
        "conflicts": [
            {
                "class": flag.kind.value,
                "severity": flag.severity.value,
                "detail": flag.detail,
            }
            for flag in record.conflicts
        ],
        "sources": {
            item.source_id: item.outcome.value if item.outcome is not None else "NOT_ASKED"
            for item in record.sources
        },
    }


def format_fusion_json(record: FusedRecord) -> str:
    return json.dumps(fusion_document(record), indent=2, ensure_ascii=True) + "\n"


def _presence(
    results: Mapping[tuple[str, str], SourceResult[NormalizedRows]],
    source_id: str,
    relation: str,
) -> tuple[_Presence, tuple[dict[str, NormalizedValue], ...]]:
    result = results.get((source_id, relation))
    if result is None:
        return "absent", ()
    if isinstance(result, NoResponse):
        return "silent", ()
    if isinstance(result, AnsweredEmpty):
        return "empty", ()
    if isinstance(result, Answered):
        return "answered", result.payload
    raise TypeError(f"unknown source result {type(result).__name__}")


def _shared_key(descriptor: SourceDescriptor, relation: str) -> str | None:
    key = descriptor.shared_key
    if relation in key.relations:
        return key.attribute
    return None


def _filter_vrn(
    rows: Sequence[dict[str, NormalizedValue]],
    *,
    descriptor: SourceDescriptor,
    relation: str,
    vrn: str,
) -> tuple[dict[str, NormalizedValue], ...]:
    attr = _shared_key(descriptor, relation)
    if attr is None:
        return tuple(rows)
    kept: list[dict[str, NormalizedValue]] = []
    for row in rows:
        value = _scalar(row.get(attr))
        if value is None:
            continue
        if canon_vrn(value) == vrn:
            kept.append(row)
    return tuple(kept)


def _integrity_rows(inp: FusionInput, vrn: str) -> frozenset[int]:
    tainted: set[int] = set()
    for (source_id, relation), result in inp.results.items():
        if not isinstance(result, Answered):
            continue
        descriptor = inp.descriptors[source_id]
        rows = _filter_vrn(
            result.payload, descriptor=descriptor, relation=relation, vrn=vrn
        )
        pk = descriptor.relation(relation).primary_key
        groups: dict[tuple[object, ...], list[dict[str, NormalizedValue]]] = defaultdict(
            list
        )
        for row in rows:
            groups[tuple(_scalar(row.get(name)) for name in pk)].append(row)
        for group in groups.values():
            if len(group) > 1:
                for row in group:
                    tainted.add(id(row))
    return frozenset(tainted)


def _fuse_identity(
    inp: FusionInput,
    vrn: str,
    tainted: frozenset[int],
) -> dict[str, FusedAttribute]:
    clean: dict[str, list[ValueCandidate]] = defaultdict(list)
    dirty: dict[str, list[ValueCandidate]] = defaultdict(list)
    for (source_id, relation), result in inp.results.items():
        if not isinstance(result, Answered):
            continue
        descriptor = inp.descriptors[source_id]
        rows = _filter_vrn(
            result.payload, descriptor=descriptor, relation=relation, vrn=vrn
        )
        for row in rows:
            bucket = dirty if id(row) in tainted else clean
            for attr, cell in row.items():
                name = _identity_name(source_id, relation, attr)
                if name is None:
                    continue
                bucket[name].append(_candidate(cell, source_id, relation, attr))
    out: dict[str, FusedAttribute] = {}
    names = sorted(set(clean) | set(dirty))
    for name in names:
        if name in clean:
            fused = apply_precedence(name, clean[name])
            if dirty.get(name):
                fused = FusedAttribute(
                    name=name,
                    value=fused.value,
                    contested=True,
                    candidates=fused.candidates + tuple(dirty[name]),
                    integrity_error=fused.integrity_error,
                )
            out[name] = fused
        else:
            out[name] = FusedAttribute(
                name=name,
                value=None,
                contested=True,
                candidates=tuple(dirty[name]),
                integrity_error=True,
            )
    return out


def _identity_name(source_id: str, relation: str, attribute: str) -> str | None:
    mapped = IDENTITY_PROJECTION.get((source_id, relation, attribute))
    if mapped is not None:
        return mapped
    if attribute in IDENTITY_GLOBAL_NAMES and attribute not in INSURANCE_STANDING_ATTRS:
        return attribute
    return None


def _fuse_policies(
    inp: FusionInput,
    vrn: str,
    tainted: frozenset[int],
) -> tuple[FusedPolicy, ...]:
    presence, rows = _presence(inp.results, "insurance", "policy")
    if presence != "answered":
        return ()
    insurers = _insurer_index(inp)
    descriptor = inp.descriptors["insurance"]
    kept = _filter_vrn(rows, descriptor=descriptor, relation="policy", vrn=vrn)
    policies: list[FusedPolicy] = []
    for row in kept:
        if id(row) in tainted:
            continue
        policy_no = _as_str(_scalar(row.get("policy_no")))
        if not policy_no:
            continue
        status_cell = row.get("pol_status")
        raw_status = status_cell.raw if status_cell is not None else None
        start = _as_date(row.get("start_dt"))
        end = _as_date(row.get("end_dt"))
        letter = "" if raw_status is None else str(raw_status)
        if start is None or end is None:
            cover = "INACTIVE"
        else:
            cover = evaluate_cover_status(
                pol_status=letter, start_dt=start, end_dt=end, asof=inp.asof
            )
        code = _as_str(_scalar(row.get("insurer_code")))
        policies.append(
            FusedPolicy(
                policy_no=policy_no,
                insurer_name=insurers.get(code) if code else None,
                cover_type=_as_str(_scalar(row.get("cover_type"))),
                valid_from=start,
                valid_to=end,
                cover_status=cover,
                pol_status_raw=letter or None,
                pol_status_normalized=_as_str(_scalar(row.get("pol_status"))),
                pol_status_chain=() if status_cell is None else status_cell.chain,
                retrieved_at=None if status_cell is None else status_cell.retrieved_at,
            )
        )
    policies.sort(key=lambda item: (item.valid_to or date.min, item.policy_no))
    return tuple(policies)


def _insurer_index(inp: FusionInput) -> dict[str, str]:
    presence, rows = _presence(inp.results, "insurance", "insurer")
    if presence != "answered":
        return {}
    out: dict[str, str] = {}
    for row in rows:
        code = _as_str(_scalar(row.get("insurer_code")))
        name = _as_str(_scalar(row.get("insurer_name")))
        if code and name:
            out[code] = name
    return out


def _fuse_cover(policies: Sequence[FusedPolicy]) -> FusedAttribute:
    active = [item for item in policies if item.cover_status == "ACTIVE"]
    if not active:
        return FusedAttribute(
            name="cover",
            value=None if not policies else policies[-1].cover_status,
            contested=False,
            candidates=tuple(_cover_candidate(item) for item in policies),
        )
    winner = max(active, key=lambda item: (item.valid_to or date.min, item.policy_no))
    contested = len(active) > 1
    candidates = tuple(_cover_candidate(item) for item in (active if contested else (winner,)))
    return FusedAttribute(
        name="cover",
        value=winner.cover_status,
        contested=contested,
        candidates=candidates,
        record_id=winner.policy_no,
    )


def _cover_candidate(item: FusedPolicy) -> ValueCandidate:
    extra = TransformStep(
        op="cover_status",
        detail="§9.8",
        input="" if item.pol_status_raw is None else str(item.pol_status_raw),
        output=item.cover_status,
    )
    return ValueCandidate(
        value=item.cover_status,
        source_id=item.source_id,
        relation="policy",
        attribute="pol_status",
        raw=item.pol_status_raw,
        chain=(*item.pol_status_chain, extra),
        record_id=item.policy_no,
        retrieved_at=item.retrieved_at,
    )


def _fuse_adverse(
    inp: FusionInput,
    vrn: str,
    tainted: frozenset[int],
) -> tuple[FusedAdverse, ...]:
    out: list[FusedAdverse] = []
    theft_p, theft_rows = _presence(inp.results, "theft", "theft_report")
    if theft_p == "answered":
        descriptor = inp.descriptors["theft"]
        for row in _filter_vrn(
            theft_rows, descriptor=descriptor, relation="theft_report", vrn=vrn
        ):
            if id(row) in tainted:
                continue
            reference = _as_str(_scalar(row.get("fir_no")))
            if not reference:
                continue
            recovery = row.get("recovery_status")
            raw = None if recovery is None else recovery.raw
            raw_text = None if raw is None else str(raw)
            resolution, resolution_chain = _theft_resolution(raw_text, recovery)
            stamp = None if recovery is None else recovery.retrieved_at
            out.append(
                FusedAdverse(
                    reference=reference,
                    kind="THEFT",
                    occurred_on=_as_date(row.get("reported_on")),
                    detail=_theft_detail(row, raw_text),
                    resolution=resolution,
                    recovery_raw=raw_text,
                    source_id="theft",
                    source_relation="theft_report",
                    resolution_chain=resolution_chain,
                    retrieved_at=stamp,
                )
            )
    scrap_p, scrap_rows = _presence(inp.results, "theft", "scrappage")
    if scrap_p == "answered":
        descriptor = inp.descriptors["theft"]
        for row in _filter_vrn(
            scrap_rows, descriptor=descriptor, relation="scrappage", vrn=vrn
        ):
            if id(row) in tainted:
                continue
            reference = _as_str(_scalar(row.get("cert_no")))
            if not reference:
                continue
            facility = _as_str(_scalar(row.get("facility_name")))
            scrap_on = row.get("scrapped_on")
            out.append(
                FusedAdverse(
                    reference=reference,
                    kind="SCRAPPAGE",
                    occurred_on=_as_date(row.get("scrapped_on")),
                    detail=facility,
                    resolution="OPEN",
                    recovery_raw=None,
                    source_id="theft",
                    source_relation="scrappage",
                    resolution_chain=(
                        TransformStep(
                            op="derive",
                            detail="OPEN",
                            input="",
                            output="OPEN",
                        ),
                    ),
                    retrieved_at=None if scrap_on is None else scrap_on.retrieved_at,
                )
            )
    out.sort(key=lambda item: (item.kind, item.reference))
    return tuple(out)


def _theft_detail(row: Mapping[str, NormalizedValue], raw: str | None) -> str | None:
    station = _as_str(_scalar(row.get("police_station")))
    if station and raw:
        return f"{station} / {raw}"
    return station or raw


def _theft_resolution(
    raw: str | None, cell: NormalizedValue | None
) -> tuple[str, tuple[TransformStep, ...]]:
    """Global-schema word. Vocab CLOSED must not hide a recovered theft (`D-013`)."""
    mapped_chain = () if cell is None else cell.chain
    mapped = _as_str(_scalar(cell))
    if raw == "RECOVERED":
        extra = TransformStep(
            op="global_resolution",
            detail="RECOVERED remains RECOVERED",
            input=mapped or raw,
            output="RECOVERED",
        )
        return "RECOVERED", (*mapped_chain, extra)
    if raw in {"NOT_RECOVERED", "PARTIAL"}:
        extra = TransformStep(
            op="global_resolution",
            detail="OPEN",
            input=mapped or raw,
            output="OPEN",
        )
        return "OPEN", (*mapped_chain, extra)
    return mapped or "OPEN", mapped_chain


def _fuse_sightings(
    inp: FusionInput,
    vrn: str,
    tainted: frozenset[int],
) -> tuple[FusedSighting, ...]:
    presence, rows = _presence(inp.results, "anpr", "plate_reads")
    if presence != "answered":
        return ()
    descriptor = inp.descriptors["anpr"]
    reads = _filter_vrn(rows, descriptor=descriptor, relation="plate_reads", vrn=vrn)
    observed = _index_by(_presence(inp.results, "anpr", "observed_vehicle"), "read_id")
    cameras = _index_by(_presence(inp.results, "anpr", "cameras"), "camera_id")
    out: list[FusedSighting] = []
    for row in reads:
        if id(row) in tainted:
            continue
        seen = _as_datetime(row.get("captured_at"))
        if seen is None:
            continue
        read_id = _scalar(row.get("read_id"))
        camera_id = _as_str(_scalar(row.get("camera_id")))
        body = None
        obs = observed.get(_cmp_key(read_id)) if read_id is not None else None
        if obs is not None:
            body = _as_str(_scalar(obs.get("body_type")))
        location = None
        cam = cameras.get(camera_id) if camera_id else None
        if cam is not None:
            location = _as_str(_scalar(cam.get("location_name")))
        out.append(
            FusedSighting(
                read_id=read_id,
                seen_at=seen,
                body_type=body,
                camera_id=camera_id,
                location=location,
            )
        )
    out.sort(key=lambda item: item.seen_at)
    return tuple(out)


def _index_by(
    packed: tuple[_Presence, tuple[dict[str, NormalizedValue], ...]],
    attribute: str,
) -> dict[object, dict[str, NormalizedValue]]:
    presence, rows = packed
    if presence != "answered":
        return {}
    out: dict[object, dict[str, NormalizedValue]] = {}
    for row in rows:
        key = _cmp_key(_scalar(row.get(attribute)))
        if key is not None:
            out[key] = row
    return out


def _source_views(
    results: Mapping[tuple[str, str], SourceResult[NormalizedRows]],
) -> tuple[SourceView, ...]:
    by_source: dict[str, list[SourceResult[NormalizedRows]]] = defaultdict(list)
    for (source_id, _relation), result in results.items():
        by_source[source_id].append(result)
    views: list[SourceView] = []
    known = set(KNOWN_SOURCES)
    for source_id in KNOWN_SOURCES:
        items = by_source.get(source_id, [])
        views.append(SourceView(source_id=source_id, outcome=_combine_outcomes(items)))
    for source_id in sorted(by_source):
        if source_id not in known:
            views.append(
                SourceView(source_id=source_id, outcome=_combine_outcomes(by_source[source_id]))
            )
    return tuple(views)


def _combine_outcomes(items: Sequence[SourceResult[NormalizedRows]]) -> Outcome | None:
    if not items:
        return None
    if any(isinstance(item, NoResponse) for item in items):
        return Outcome.NO_RESPONSE
    if any(isinstance(item, Answered) for item in items):
        return Outcome.ANSWERED
    if all(isinstance(item, AnsweredEmpty) for item in items):
        return Outcome.ANSWERED_EMPTY
    return Outcome.ANSWERED


def _detect_conflicts(
    *,
    inp: FusionInput,
    vehicle: Mapping[str, FusedAttribute],
    policies: Sequence[FusedPolicy],
    adverse: Sequence[FusedAdverse],
    sightings: Sequence[FusedSighting],
    tainted: frozenset[int],
    sources: Sequence[SourceView],
) -> tuple[ConflictFlag, ...]:
    flags: list[ConflictFlag] = []
    insurance = _outcome_of(sources, "insurance")
    theft = _outcome_of(sources, "theft")
    anpr = _outcome_of(sources, "anpr")
    rto = _outcome_of(sources, "rto")

    if tainted:
        flags.append(
            ConflictFlag(
                kind=ConflictClass.SOURCE_INTEGRITY_ERROR,
                severity=ConflictSeverity.HIGH,
                detail="a source returned two rows for one primary key; neither value is used",
            )
        )

    active = [item for item in policies if item.cover_status == "ACTIVE"]
    if insurance is Outcome.ANSWERED and len(active) > 1:
        flags.append(
            ConflictFlag(
                kind=ConflictClass.OVERLAPPING_POLICIES,
                severity=ConflictSeverity.LOW,
                detail=(
                    f"{len(active)} active policies at {inp.asof.isoformat()}; "
                    "latest valid_to determines cover, both rows retained"
                ),
            )
        )

    registered = vehicle.get("registered_on")
    if (
        rto is Outcome.ANSWERED
        and anpr is Outcome.ANSWERED
        and registered is not None
        and not registered.integrity_error
        and sightings
    ):
        registered_on = _as_date_value(registered.value)
        first = min(item.seen_at for item in sightings).date()
        if registered_on is not None and registered_on > first:
            flags.append(
                ConflictFlag(
                    kind=ConflictClass.TIMELINE_ANOMALY,
                    severity=ConflictSeverity.MEDIUM,
                    detail=(
                        f"registered_on {registered_on.isoformat()} is after first "
                        f"sighting {first.isoformat()}; both kept"
                    ),
                )
            )

    if theft is Outcome.ANSWERED and anpr is Outcome.ANSWERED and sightings:
        for event in adverse:
            if event.kind != "SCRAPPAGE" or event.occurred_on is None:
                continue
            if any(item.seen_at.date() > event.occurred_on for item in sightings):
                flags.append(
                    ConflictFlag(
                        kind=ConflictClass.SCRAPPED_ON_ROAD,
                        severity=ConflictSeverity.HIGH,
                        detail=(
                            f"scrapped_on {event.occurred_on.isoformat()} precedes a "
                            "later sighting"
                        ),
                    )
                )
                break

    if theft is Outcome.ANSWERED and insurance is Outcome.ANSWERED:
        for event in adverse:
            if event.kind != "THEFT" or event.occurred_on is None:
                continue
            later = [
                item
                for item in policies
                if (item.valid_from is not None and item.valid_from > event.occurred_on)
                or (item.valid_to is not None and item.valid_to > event.occurred_on)
            ]
            if later:
                flags.append(
                    ConflictFlag(
                        kind=ConflictClass.THEFT_WITH_LATER_POLICY,
                        severity=ConflictSeverity.MEDIUM,
                        detail=(
                            f"theft {event.reference} on {event.occurred_on.isoformat()} "
                            "with later policy cover; both kept"
                        ),
                    )
                )
                break

    vehicle_class = vehicle.get("vehicle_class")
    class_value = (
        _as_str(vehicle_class.value)
        if vehicle_class is not None and not vehicle_class.integrity_error
        else None
    )
    if (
        rto is Outcome.ANSWERED
        and anpr is Outcome.ANSWERED
        and class_value
        and sightings
    ):
        mismatched = [
            item.body_type
            for item in sightings
            if item.body_type and not body_type_agrees(item.body_type, class_value)
        ]
        if mismatched:
            flags.append(
                ConflictFlag(
                    kind=ConflictClass.BODY_TYPE_MISMATCH,
                    severity=ConflictSeverity.LOW,
                    detail=(
                        f"observed {mismatched[0]} does not corroborate "
                        f"vehicle_class {class_value}; weak signal, both kept"
                    ),
                )
            )

    return tuple(flags)


def _outcome_of(sources: Sequence[SourceView], source_id: str) -> Outcome | None:
    for item in sources:
        if item.source_id == source_id:
            return item.outcome
    return None


def _candidate(
    cell: NormalizedValue,
    source_id: str,
    relation: str,
    attribute: str,
) -> ValueCandidate:
    return ValueCandidate(
        value=_scalar(cell),
        source_id=source_id,
        relation=relation,
        attribute=attribute,
        raw=cell.raw,
        chain=cell.chain,
        retrieved_at=cell.retrieved_at,
    )


def _scalar(cell: NormalizedValue | None) -> object | None:
    if cell is None:
        return None
    if isinstance(cell.value, TypedNull | UnmappedValue):
        return None
    return cell.value


def _as_str(value: object | None) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if text else None


def _as_date(cell: NormalizedValue | None) -> date | None:
    return _as_date_value(_scalar(cell))


def _as_date_value(value: object | None) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return None


def _as_datetime(cell: NormalizedValue | None) -> datetime | None:
    value = _scalar(cell)
    if isinstance(value, datetime):
        return value
    return None


def _cmp_key(value: object | None) -> object:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _json_value(value: object | None) -> object:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _attr_doc(attr: FusedAttribute) -> dict[str, Any]:
    return {
        "value": _json_value(attr.value),
        "contested": attr.contested,
        "integrity_error": attr.integrity_error,
        "candidates": [
            {
                "source": item.source_id,
                "relation": item.relation,
                "attribute": item.attribute,
                "value": _json_value(item.value),
                "policy_no": item.record_id,
            }
            for item in attr.candidates
        ],
    }


def _policy_doc(item: FusedPolicy) -> dict[str, Any]:
    return {
        "policy_no": item.policy_no,
        "insurer_name": item.insurer_name,
        "cover_type": item.cover_type,
        "valid_from": _json_value(item.valid_from),
        "valid_to": _json_value(item.valid_to),
        "cover_status": item.cover_status,
        "source": item.source_id,
    }


def _adverse_doc(item: FusedAdverse) -> dict[str, Any]:
    return {
        "reference": item.reference,
        "kind": item.kind,
        "occurred_on": _json_value(item.occurred_on),
        "detail": item.detail,
        "resolution": item.resolution,
        "recovery_raw": item.recovery_raw,
        "source": item.source_id,
    }


def _sighting_doc(item: FusedSighting) -> dict[str, Any]:
    return {
        "read_id": item.read_id,
        "seen_at": _json_value(item.seen_at),
        "body_type": item.body_type,
        "camera_id": item.camera_id,
        "location": item.location,
    }

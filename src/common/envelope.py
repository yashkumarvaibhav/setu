"""The `§15` evidence envelope types (`SETU-0034`, `C§8.3`).

Every value that will reach the GUI or a filed case carries its source, mapping
rule and transform chain. A contested value carries its alternatives. A source
that did not answer is a different fact from a source that answered nothing
(`§14.2`) — that distinction lives on the response envelope as two disjoint
lists, not as a comment on a missing value.

These are the serializable shapes. Assembly from fused records is
`mediator.envelope`. The types live here because `ARCHITECTURE.md` puts the
envelope next to the tri-state, and because `§17.3` embeds this object in a
`morth` write that must not import the mediator.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import NoReturn

from pydantic import Field, field_serializer, field_validator

from common.model import ContractModel, Identifier

MAX_CHAIN_RENDER = 240
"""One transform input/output is a scalar rendering, not a row dump."""

MAX_CHAIN_STEPS = 12
"""A real `§11` chain is a handful of steps. Longer would mean we attached a log."""


def json_atom(value: object) -> str | int | float | bool | None:
    """The envelope stores JSON scalars. Dates become ISO; nothing nests."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.isoformat()
        return value.isoformat() + "Z"
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")[:MAX_CHAIN_RENDER]
    text = str(value)
    return text if len(text) <= MAX_CHAIN_RENDER else text[:MAX_CHAIN_RENDER]


class TransformRecord(ContractModel):
    """One `§11` (or fusion) step that actually ran. Reconstructed chains are a defect."""

    op: str = Field(min_length=1, max_length=64)
    detail: str = Field(default="", max_length=MAX_CHAIN_RENDER)
    input: str = Field(default="", max_length=MAX_CHAIN_RENDER)
    output: str = Field(default="", max_length=MAX_CHAIN_RENDER)


class ValueProvenance(ContractModel):
    """One candidate's provenance — the display value, or one alternative (`§13.3`)."""

    value: str | int | float | bool | None = None
    source_id: Identifier
    source_relation: Identifier
    source_attribute: str = Field(default="", max_length=128)
    mapping_rule_id: str = Field(min_length=1, max_length=32)
    correspondence_id: str = Field(min_length=1, max_length=240)
    retrieved_at: datetime
    transform_chain: tuple[TransformRecord, ...] = ()

    @field_validator("transform_chain")
    @classmethod
    def _chain_is_bounded(cls, chain: tuple[TransformRecord, ...]) -> tuple[TransformRecord, ...]:
        if len(chain) > MAX_CHAIN_STEPS:
            return chain[:MAX_CHAIN_STEPS]
        return chain

    @field_serializer("retrieved_at")
    def _iso_retrieved(self, stamp: datetime) -> str:
        return stamp.isoformat()


class AttributeEnvelope(ValueProvenance):
    """The per-attribute envelope of `§15`.

    This is a distinct type so a bare `str` cannot inhabit a Q1 attribute slot.
    `mypy --strict` rejects `return "MARUTI"` where an `AttributeEnvelope` is
    required; pydantic rejects the same construction at runtime.
    """

    contested: bool = False
    alternatives: tuple[ValueProvenance, ...] = ()

    def __bool__(self) -> NoReturn:
        """Refuse truthiness.

        `if not envelope` would treat a real `None` value (the source answered
        null) as missing evidence, which is the `§14.2` collapse one layer up.
        """
        raise TypeError(
            "AttributeEnvelope has no truth value: read .value, or .contested. "
            "A missing envelope and an envelope whose value is None are different (§14.2)."
        )


class NamedReason(ContractModel):
    """A source the plan did not call, with the reason the trace will print."""

    source_id: Identifier
    reason: str = Field(min_length=1, max_length=500)


class FailedSource(ContractModel):
    """A source that was called and did not answer (`§16.1`). Not an empty answer."""

    source_id: Identifier
    reason: str = Field(min_length=1, max_length=64)
    detail: str = Field(default="", max_length=500)


class SourceLatency(ContractModel):
    source_id: Identifier
    latency_ms: float | None = Field(default=None, ge=0.0)


class ResponseEnvelope(ContractModel):
    """The per-response half of `§15`.

    `sources_failed` and `sources_answered_empty` are disjoint by construction.
    That is the `§14.2` distinction in the envelope itself: insurance in
    `sources_failed` did not answer; insurance in `sources_answered_empty`
    answered and holds no policy.
    """

    sources_called: tuple[str, ...] = ()
    sources_answered: tuple[str, ...] = ()
    sources_answered_empty: tuple[str, ...] = ()
    sources_pruned: tuple[NamedReason, ...] = ()
    sources_failed: tuple[FailedSource, ...] = ()
    sources_blocked: tuple[NamedReason, ...] = ()
    latency: tuple[SourceLatency, ...] = ()
    asof: date
    mapping_set_version: str = Field(min_length=1, max_length=128)

    def did_not_answer(self, source_id: str) -> bool:
        return any(item.source_id == source_id for item in self.sources_failed)

    def answered_nothing(self, source_id: str) -> bool:
        return source_id in self.sources_answered_empty

    def was_pruned(self, source_id: str) -> bool:
        return any(item.source_id == source_id for item in self.sources_pruned)

    def was_blocked(self, source_id: str) -> bool:
        """Not asked — not the same as failed, and not the same as answered empty."""
        return any(item.source_id == source_id for item in self.sources_blocked)


class IdentityProvenance(ContractModel):
    """Identity resolution evidence, threaded rather than reconstructed (`C§8.2`)."""

    outcome: str = Field(min_length=1, max_length=32)
    observed: str = Field(min_length=1, max_length=64)
    observed_canon: str = Field(min_length=1, max_length=32)
    resolved_vrn: str | None = Field(default=None, max_length=32)
    path: str = Field(min_length=1, max_length=32)
    reason: str = Field(default="", max_length=500)
    transform_chain: tuple[TransformRecord, ...] = ()
    candidates: tuple[str, ...] = ()
    anchor_outcome: str | None = Field(default=None, max_length=32)
    """`ANSWERED` / `ANSWERED_EMPTY` / `NO_RESPONSE`. Silence is not an empty candidate set."""


class EnvelopedPolicy(ContractModel):
    vrn: AttributeEnvelope
    policy_no: AttributeEnvelope
    insurer_name: AttributeEnvelope
    cover_type: AttributeEnvelope
    valid_from: AttributeEnvelope
    valid_to: AttributeEnvelope
    cover_status: AttributeEnvelope

    def envelopes(self) -> tuple[AttributeEnvelope, ...]:
        return (
            self.vrn,
            self.policy_no,
            self.insurer_name,
            self.cover_type,
            self.valid_from,
            self.valid_to,
            self.cover_status,
        )


class EnvelopedAdverse(ContractModel):
    vrn: AttributeEnvelope
    reference: AttributeEnvelope
    kind: AttributeEnvelope
    occurred_on: AttributeEnvelope
    detail: AttributeEnvelope
    resolution: AttributeEnvelope

    def envelopes(self) -> tuple[AttributeEnvelope, ...]:
        return (
            self.vrn,
            self.reference,
            self.kind,
            self.occurred_on,
            self.detail,
            self.resolution,
        )


class EnvelopedSighting(ContractModel):
    vrn: AttributeEnvelope
    read_id: AttributeEnvelope
    seen_at: AttributeEnvelope
    location: AttributeEnvelope
    camera_id: AttributeEnvelope
    body_type_seen: AttributeEnvelope

    def envelopes(self) -> tuple[AttributeEnvelope, ...]:
        return (
            self.vrn,
            self.read_id,
            self.seen_at,
            self.location,
            self.camera_id,
            self.body_type_seen,
        )


class EnvelopedEnforcement(ContractModel):
    vrn: AttributeEnvelope
    case_ref: AttributeEnvelope
    opened_on: AttributeEnvelope
    category: AttributeEnvelope
    severity: AttributeEnvelope
    case_status: AttributeEnvelope

    def envelopes(self) -> tuple[AttributeEnvelope, ...]:
        return (
            self.vrn,
            self.case_ref,
            self.opened_on,
            self.category,
            self.severity,
            self.case_status,
        )


class Q1Response(ContractModel):
    """A vehicle-360 payload in which every attribute is an envelope (`§15`, `§19.2`)."""

    vrn: str = Field(min_length=4, max_length=32)
    response: ResponseEnvelope
    identity: IdentityProvenance
    vehicle: dict[str, AttributeEnvelope]
    owner: dict[str, AttributeEnvelope]
    legal: dict[str, AttributeEnvelope] = Field(default_factory=dict)
    cover: AttributeEnvelope | None = None
    """`None` only when insurance did not answer or was not asked. Empty cover is an envelope."""

    policies: tuple[EnvelopedPolicy, ...] = ()
    adverse: tuple[EnvelopedAdverse, ...] = ()
    sightings: tuple[EnvelopedSighting, ...] = ()
    enforcement: tuple[EnvelopedEnforcement, ...] = ()

    def attribute(self, panel: str, name: str) -> AttributeEnvelope:
        """Typed access: a missing name is a KeyError, a bare value cannot come out."""
        tables: dict[str, dict[str, AttributeEnvelope]] = {
            "Vehicle": self.vehicle,
            "Owner": self.owner,
            "Legal": self.legal,
        }
        try:
            return tables[panel][name]
        except KeyError as exc:
            raise KeyError(f"{panel}.{name}") from exc

    def iter_envelopes(self) -> tuple[AttributeEnvelope, ...]:
        items: list[AttributeEnvelope] = []
        items.extend(self.vehicle.values())
        items.extend(self.owner.values())
        items.extend(self.legal.values())
        if self.cover is not None:
            items.append(self.cover)
        for policy in self.policies:
            items.extend(policy.envelopes())
        for adverse in self.adverse:
            items.extend(adverse.envelopes())
        for sighting in self.sightings:
            items.extend(sighting.envelopes())
        for case in self.enforcement:
            items.extend(case.envelopes())
        return tuple(items)

    def as_evidence_bundle(self) -> dict[str, object]:
        """JSON-ready payload for `§17.3`. Dates are ISO strings; nothing is a live object."""
        dumped = self.model_dump(mode="json")
        if not isinstance(dumped, dict):
            raise TypeError("Q1Response JSON dump must be an object")
        return dumped

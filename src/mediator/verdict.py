"""The verdict engine (`SETU-0035`, `§14`, `C§1.4`, `C§2.4`).

A computation over the global relations at `:asof`, never a stored column.
Nothing here talks to a database. The required-source matrix (`§14.4`) is the
only place that decides which outage yields `INSUFFICIENT_EVIDENCE`.

The distinction this module exists to protect (`§14.2`): insurance answering
"no policy" is `UNINSURED`; insurance not answering is `INSUFFICIENT_EVIDENCE`.
`cover is None` and an empty policy list are not that distinction — the
response envelope's disjoint `sources_failed` / `sources_answered_empty` lists
are. A `LEFT JOIN … WHERE policy IS NULL` is a defect.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import Literal

from common.envelope import (
    EnvelopedAdverse,
    EnvelopedPolicy,
    Q1Response,
    ResponseEnvelope,
)
from common.verdict import (
    LAPSED_POL_STATUS,
    REQUIRED_SOURCE_MATRIX,
    RESOLVED_ADVERSE,
    OutageEffect,
    VehicleVerdict,
    VerdictDocument,
    effect_of_outage,
)
from mediator.envelope import assemble_from_fusion
from mediator.fuse import FusionInput
from mediator.resolve import IdentityOutcome, VehicleResolution

_InsuranceDisposition = Literal["answered", "answered_empty", "failed", "not_asked"]


def decide(response: Q1Response) -> VerdictDocument:
    """Six verdicts, with confidence and completeness reported alongside."""
    envelope = response.response
    identity_outcome = response.identity.outcome
    identity_confidence = _identity_confidence(identity_outcome)
    completeness = _completeness(envelope)
    action_blocked = envelope.did_not_answer("morth")

    ie = _insufficient(response)
    if ie is not None:
        reason, hint, missing = ie
        return _document(
            response,
            VehicleVerdict.INSUFFICIENT_EVIDENCE,
            identity_confidence=identity_confidence,
            completeness=completeness,
            action_blocked=action_blocked,
            reason=reason,
            resolution_hint=hint,
            missing_required=missing,
            partially_reconstructed=False,
        )

    unresolved = _unresolved_adverse(response.adverse)
    if unresolved:
        return _document(
            response,
            VehicleVerdict.STOLEN_OR_SCRAPPED,
            identity_confidence=identity_confidence,
            completeness=completeness,
            action_blocked=action_blocked,
            partially_reconstructed=False,
        )

    standing, days, reconstructed = _cover_standing(response)
    if standing is None:
        return _document(
            response,
            VehicleVerdict.INSUFFICIENT_EVIDENCE,
            identity_confidence=identity_confidence,
            completeness=completeness,
            action_blocked=action_blocked,
            reason=(
                "insurance was not asked; cover standing cannot be computed "
                "without inventing an empty join (§14.2, §14.4)"
            ),
            resolution_hint="include InsuranceCover in the query, or rely on unresolved Adverse",
            missing_required=(),
            partially_reconstructed=False,
        )
    return _document(
        response,
        standing,
        identity_confidence=identity_confidence,
        completeness=completeness,
        action_blocked=action_blocked,
        days_since_lapse=days,
        partially_reconstructed=reconstructed,
    )


def decide_from_fusion(
    fusion: FusionInput,
    *,
    mapping_set_version: str = "test-set",
    pruned: dict[str, str] | None = None,
    blocked: dict[str, str] | None = None,
    identity: VehicleResolution | None = None,
) -> VerdictDocument:
    """Test entry: envelope then verdict, no live wrappers."""
    response = assemble_from_fusion(
        fusion,
        mapping_set_version=mapping_set_version,
        pruned=pruned,
        blocked=blocked,
        identity=identity,
    )
    return decide(response)


def format_verdict(document: VerdictDocument) -> str:
    """Owner-check rendering: the word, not colour, plus why when we do not know.

    Live wrappers: `uv run python -m src.mediator.explain --vrn ZZ0AAA0004 --verdict`
    """
    lines = [
        f"{document.vrn}  {document.verdict.value}  "
        f"confidence {document.confidence:.2f}  "
        f"completeness {document.completeness:.2f}  "
        f":asof {document.asof.isoformat()}"
    ]
    if document.days_since_lapse is not None:
        lines.append(f"  days-since-lapse {document.days_since_lapse}")
    if document.partially_reconstructed:
        lines.append(
            "  reconstruction partial — pol_status is current state; "
            ":asof applied date arithmetic only (§9.8)"
        )
    if document.action_blocked:
        lines.append("  action blocked — morth did not answer (§14.4, §17)")
    if document.partial:
        names = ", ".join(document.failed_sources) or "a source"
        lines.append(f"  PARTIAL — no response from {names} (§16.2)")
    if document.verdict is VehicleVerdict.INSUFFICIENT_EVIDENCE:
        lines.append(f"  reason: {document.reason}")
        lines.append(f"  resolve: {document.resolution_hint}")
    return "\n".join(lines) + "\n"


def _insufficient(
    response: Q1Response,
) -> tuple[str, str, tuple[str, ...]] | None:
    reasons: list[str] = []
    hints: list[str] = []
    identity = response.identity
    if identity.outcome == IdentityOutcome.AMBIGUOUS.value:
        extra = identity.reason.strip()
        reasons.append(
            "identity AMBIGUOUS" + (f": {extra}" if extra else "")
        )
        hints.append(
            "review the ranked candidates; AMBIGUOUS never auto-resolves (C§1.4, C§2.4)"
        )
    elif identity.outcome == IdentityOutcome.UNRESOLVED.value:
        extra = identity.reason.strip()
        reasons.append(
            "identity UNRESOLVED" + (f": {extra}" if extra else "")
        )
        hints.append("supply a corroborated identity or a clean plate and re-query")
    elif identity.outcome != IdentityOutcome.RESOLVED.value:
        reasons.append(f"identity {identity.outcome}")
        hints.append("resolve vehicle identity before issuing a standing")

    missing: list[str] = []
    for failed in response.response.sources_failed:
        effect = effect_of_outage(failed.source_id)
        if effect is not OutageEffect.INSUFFICIENT_EVIDENCE:
            continue
        missing.append(failed.source_id)
        reasons.append(
            f"{failed.source_id} did not answer ({failed.reason})"
        )
        hints.append(_restore_hint(failed.source_id))

    if not reasons:
        return None
    return "; ".join(reasons), "; ".join(hints), tuple(missing)


def _restore_hint(source_id: str) -> str:
    if source_id == "insurance":
        return (
            "restore insurance and re-query — silence is not 'no policy' (§14.2)"
        )
    if source_id == "theft":
        return (
            "restore theft and re-query — an uninsured verdict without a theft "
            "check may penalise a victim (§14.4)"
        )
    if source_id == "rto":
        return "restore rto and re-query; without it there is no vehicle, only a string"
    return f"restore {source_id} and re-query"


def _cover_standing(
    response: Q1Response,
) -> tuple[VehicleVerdict | None, int | None, bool]:
    disposition = _insurance_disposition(response.response)
    if disposition == "failed":
        return None, None, False
    if disposition == "not_asked":
        return None, None, False
    if disposition == "answered_empty":
        return VehicleVerdict.UNINSURED, None, False
    policies = response.policies
    if not policies:
        # Answered, but fusion kept no row — still an answer of nothing, not a timeout.
        return VehicleVerdict.UNINSURED, None, False
    if any(_derived(item) == "ACTIVE" for item in policies):
        return VehicleVerdict.INSURED, None, False
    lapsed = [item for item in policies if _is_lapsed(item)]
    if lapsed:
        return VehicleVerdict.EXPIRED, _days_since_lapse(lapsed, response.response.asof), True
    return VehicleVerdict.NOT_COVERED, None, True


def _insurance_disposition(envelope: ResponseEnvelope) -> _InsuranceDisposition:
    if envelope.did_not_answer("insurance"):
        return "failed"
    if envelope.was_pruned("insurance") or envelope.was_blocked("insurance"):
        return "not_asked"
    if envelope.answered_nothing("insurance"):
        return "answered_empty"
    if "insurance" in envelope.sources_answered:
        return "answered"
    return "not_asked"


def _unresolved_adverse(rows: Sequence[EnvelopedAdverse]) -> tuple[EnvelopedAdverse, ...]:
    kept: list[EnvelopedAdverse] = []
    for item in rows:
        resolution = item.resolution.value
        if resolution is None:
            kept.append(item)
            continue
        if str(resolution) not in RESOLVED_ADVERSE:
            kept.append(item)
    return tuple(kept)


def _derived(policy: EnvelopedPolicy) -> str:
    value = policy.cover_status.value
    return "" if value is None else str(value)


def _raw_pol_status(policy: EnvelopedPolicy) -> str:
    """The `§9.8` letter. Lookup output is the `§11.3` vocab and must not be used here."""
    for step in policy.cover_status.transform_chain:
        if step.op == "cover_status":
            return step.input
    for step in policy.cover_status.transform_chain:
        if step.op == "lookup":
            return step.input
    return ""


def _is_lapsed(policy: EnvelopedPolicy) -> bool:
    if _derived(policy) == "EXPIRED":
        return True
    return _raw_pol_status(policy) in LAPSED_POL_STATUS


def _days_since_lapse(policies: Sequence[EnvelopedPolicy], asof: date) -> int:
    ends: list[date] = []
    for item in policies:
        parsed = _parse_iso_date(item.valid_to.value)
        if parsed is not None:
            ends.append(parsed)
    if not ends:
        return 0
    latest = max(ends)
    delta = (asof - latest).days
    return delta if delta >= 0 else 0


def _parse_iso_date(value: object) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    return date.fromisoformat(text[:10])


def _identity_confidence(outcome: str) -> float:
    if outcome == IdentityOutcome.RESOLVED.value:
        return 1.0
    return 0.0


def completeness_of(envelope: ResponseEnvelope) -> float:
    """Fraction of *asked* sources in the `§14.4` matrix that answered.

    Pruned and blocked sources are not asked: Q3 may omit `insurance` and still
    return completeness 1.0. Anpr silence lowers this number without changing
    the verdict. A source that did not answer is never scored as empty.
    """
    asked = tuple(
        source_id
        for source_id in envelope.sources_called
        if source_id in REQUIRED_SOURCE_MATRIX
    )
    if not asked:
        return 1.0
    answered = frozenset(envelope.sources_answered)
    return sum(1 for source_id in asked if source_id in answered) / len(asked)


def _completeness(envelope: ResponseEnvelope) -> float:
    return completeness_of(envelope)


def _document(
    response: Q1Response,
    verdict: VehicleVerdict,
    *,
    identity_confidence: float,
    completeness: float,
    action_blocked: bool,
    reason: str = "",
    resolution_hint: str = "",
    missing_required: tuple[str, ...] = (),
    days_since_lapse: int | None = None,
    partially_reconstructed: bool,
) -> VerdictDocument:
    confidence = min(identity_confidence, completeness)
    failed_sources = tuple(item.source_id for item in response.response.sources_failed)
    return VerdictDocument(
        vrn=response.vrn,
        asof=response.response.asof,
        verdict=verdict,
        confidence=confidence,
        completeness=completeness,
        identity_confidence=identity_confidence,
        identity_outcome=response.identity.outcome,
        days_since_lapse=days_since_lapse,
        reason=reason,
        resolution_hint=resolution_hint,
        partially_reconstructed=partially_reconstructed,
        action_blocked=action_blocked,
        missing_required=missing_required,
        failed_sources=failed_sources,
        partial=bool(failed_sources),
    )


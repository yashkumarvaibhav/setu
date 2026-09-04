"""The six `§14.1` verdicts and the `§14.4` required-source matrix.

These types are the contract the GUI, the STP action table and a filed MoRTH
case all read. The computation lives in `mediator.verdict`; this module has no
behaviour beyond validation, so `§17.3` can embed a verdict without importing
the mediator.

`INSUFFICIENT_EVIDENCE` is a verdict, not an error (`D-007`, `C§1.4`). A document
that carries it must also carry why, and what would resolve it.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import Field, model_validator

from common.model import ContractModel


class VehicleVerdict(StrEnum):
    """`§14.1`. Six values, not five — `NOT_COVERED` is not `EXPIRED` (`D-013`)."""

    INSURED = "INSURED"
    EXPIRED = "EXPIRED"
    NOT_COVERED = "NOT_COVERED"
    UNINSURED = "UNINSURED"
    STOLEN_OR_SCRAPPED = "STOLEN_OR_SCRAPPED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class OutageEffect(StrEnum):
    """What a source's silence does. The matrix is the only place this is decided."""

    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    COMPLETENESS_ONLY = "COMPLETENESS_ONLY"
    ACTION_BLOCKED = "ACTION_BLOCKED"


REQUIRED_SOURCE_MATRIX: dict[str, OutageEffect] = {
    "rto": OutageEffect.INSUFFICIENT_EVIDENCE,
    "insurance": OutageEffect.INSUFFICIENT_EVIDENCE,
    "theft": OutageEffect.INSUFFICIENT_EVIDENCE,
    "anpr": OutageEffect.COMPLETENESS_ONLY,
    "morth": OutageEffect.ACTION_BLOCKED,
}
"""`§14.4` / `D-014`. Three of five are verdict-critical; that is the honest number."""

VERDICT_CRITICAL_SOURCES: frozenset[str] = frozenset(
    source_id
    for source_id, effect in REQUIRED_SOURCE_MATRIX.items()
    if effect is OutageEffect.INSUFFICIENT_EVIDENCE
)

RESOLVED_ADVERSE: frozenset[str] = frozenset({"RECOVERED", "CLOSED"})
"""Override applies only when `resolution` is not in this set (`§14.1`, `D-013`)."""

LAPSED_POL_STATUS: frozenset[str] = frozenset({"L", "X"})
"""Raw `§9.8` letters. Do not confuse with the `§11.3` vocab tokens."""

CANCELLED_POL_STATUS = "C"


def effect_of_outage(source_id: str) -> OutageEffect:
    """The single lookup `SETU-0036` will reuse. Unknown sources are a bug."""
    try:
        return REQUIRED_SOURCE_MATRIX[source_id]
    except KeyError as exc:
        raise KeyError(f"{source_id!r} is not in the §14.4 required-source matrix") from exc


class VerdictDocument(ContractModel):
    """A verdict with confidence and completeness beside it, never folded into it."""

    vrn: str = Field(min_length=4, max_length=32)
    asof: date
    verdict: VehicleVerdict
    confidence: float = Field(ge=0.0, le=1.0)
    completeness: float = Field(ge=0.0, le=1.0)
    identity_confidence: float = Field(ge=0.0, le=1.0)
    identity_outcome: str = Field(min_length=1, max_length=32)
    days_since_lapse: int | None = Field(default=None, ge=0)
    reason: str = Field(default="", max_length=500)
    resolution_hint: str = Field(default="", max_length=500)
    partially_reconstructed: bool = False
    action_blocked: bool = False
    missing_required: tuple[str, ...] = ()
    failed_sources: tuple[str, ...] = ()
    """Every source that was asked and did not answer — including anpr and morth."""
    partial: bool = False
    """`§16.2`: at least one asked source did not answer. Not a pruned source."""

    @model_validator(mode="after")
    def _ie_carries_why(self) -> VerdictDocument:
        if (
            self.verdict is VehicleVerdict.INSUFFICIENT_EVIDENCE
            and (not self.reason.strip() or not self.resolution_hint.strip())
        ):
            raise ValueError(
                "INSUFFICIENT_EVIDENCE requires a reason and a resolution hint (§14.2)"
            )
        if self.verdict is VehicleVerdict.EXPIRED and self.days_since_lapse is None:
            raise ValueError("EXPIRED carries days-since-lapse (§14.1)")
        if self.partial and not self.failed_sources:
            raise ValueError("PARTIAL names the sources that did not answer (§16.2)")
        return self

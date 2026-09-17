"""Straight-through processing: verdict → action (`SETU-0043`, `§17`, `C§2.4`).

Automate the common path; route uncertainty to human review. A case is never
filed on evidence the system itself could not stand behind (`§17.2`). Writing
goes through the `morth` wrapper's `POST /case` (`§17.3`, `D-009`) — this
module holds no database credential and does not import `sources` or
`wrappers`.

The name that lands on the case is `Owner.owner_name` (`MR-049` / `§9.7`): one
column in, two columns out inside the wrapper. Copying `reported_by_first_name`
from a prior morth row would be a field copy, which is the thing `§9.7` forbids.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, assert_never

from common.enforcement import (
    EnforcementCategory,
    EnforcementSeverity,
    FileCaseRequest,
    FileCaseResponse,
)
from common.envelope import Q1Response
from common.result import Answered, AnsweredEmpty, NoResponse
from common.verdict import VehicleVerdict, VerdictDocument
from mapping.owner import OWNER_MAP, REVERSE_RULE_ID
from mediator.catalog import SourceCatalog
from mediator.resolve import IdentityOutcome
from mediator.review_queue import ReviewItem, ReviewQueue

UNINSURED_CONFIDENCE = 0.90
EXPIRED_LONG_CONFIDENCE = 0.90
STOLEN_CONFIDENCE = 0.80
EXPIRED_NOTICE_DAYS = 90

FILEABLE_VERDICTS: Final[frozenset[str]] = frozenset(
    {
        VehicleVerdict.UNINSURED.value,
        VehicleVerdict.EXPIRED.value,
        VehicleVerdict.STOLEN_OR_SCRAPPED.value,
    }
)
"""The only verdicts that may become a MoRTH case, human-filed or not (`§17.1`).

`decide_action` declines the other three for two different reasons, and the
distinction is the whole of `§14.2`. It declines `UNINSURED` below the confidence
threshold because it is *unsure enough to want a person* — that one a reviewer may
overrule, and the queue exists for it. It declines `INSUFFICIENT_EVIDENCE` because
the evidence does not support any verdict, and `INSURED`/`NOT_COVERED` because the
evidence supports one that carries no penalty. No amount of reviewer conviction turns
those into a case: the fix is to look again, not to sign.

Without this gate a queue row captured while insurance was down could be filed as
`UNINSURED` after the registry came back holding a live policy — a timeout becoming a
fine, which is precisely what `§14.2` and innovation claim 1 promise cannot happen.
"""
WRITE_SOURCE = "morth"
WRITE_PATH = "/case"

type FileCaseFn = Callable[[FileCaseRequest], FileCaseResponse]


class StpAction(StrEnum):
    """What the §17.1 table decided. Distinct on purpose — callers branch."""

    AUTO_FILE = "AUTO_FILE"
    HUMAN_FILE = "HUMAN_FILE"
    NOTICE = "NOTICE"
    REVIEW = "REVIEW"
    DISMISS = "DISMISS"
    NO_ACTION = "NO_ACTION"


class StpWriteError(RuntimeError):
    """`POST /case` did not record a case. The caller must queue, not invent success."""


@dataclass(frozen=True)
class StpDecision:
    """The rules-table output, before any write."""

    action: StpAction
    reason: str
    category: EnforcementCategory | None = None
    severity: EnforcementSeverity | None = None
    threshold: float | None = None


@dataclass(frozen=True)
class StpResult:
    """What happened when a decision was applied — filed, queued, or left alone."""

    action: StpAction
    reason: str
    vrn: str
    sighting_window: str
    case_ref: str | None = None
    created: bool | None = None
    queued: bool = False
    category: EnforcementCategory | None = None
    severity: EnforcementSeverity | None = None
    mapping_rule_id: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "action": self.action.value,
            "reason": self.reason,
            "vrn": self.vrn,
            "sighting_window": self.sighting_window,
            "case_ref": self.case_ref,
            "created": self.created,
            "queued": self.queued,
            "category": self.category,
            "severity": self.severity,
            "mapping_rule_id": self.mapping_rule_id,
        }


def decide_action(document: VerdictDocument) -> StpDecision:
    """The §17.1 table. Pure: no I/O, no wrapper, no queue."""
    identity = document.identity_outcome
    if identity == IdentityOutcome.AMBIGUOUS.value:
        return StpDecision(
            action=StpAction.REVIEW,
            reason="identity AMBIGUOUS — never auto-filed (§17.2, C§1.4)",
        )
    if identity == IdentityOutcome.UNRESOLVED.value:
        return StpDecision(
            action=StpAction.REVIEW,
            reason="identity UNRESOLVED — never auto-filed (§17.2, C§1.4)",
        )
    if document.verdict is VehicleVerdict.INSUFFICIENT_EVIDENCE:
        extra = document.reason.strip()
        suffix = f": {extra}" if extra else ""
        return StpDecision(
            action=StpAction.REVIEW,
            reason=f"INSUFFICIENT_EVIDENCE — never auto-filed (§17.1, §17.2){suffix}",
        )
    if document.verdict is VehicleVerdict.INSURED:
        return StpDecision(
            action=StpAction.NO_ACTION,
            reason="INSURED — no enforcement action (§17.1)",
        )
    if document.verdict is VehicleVerdict.NOT_COVERED:
        return StpDecision(
            action=StpAction.NO_ACTION,
            reason="NOT_COVERED — no auto-file row in §17.1",
        )
    if document.verdict is VehicleVerdict.EXPIRED:
        days = document.days_since_lapse if document.days_since_lapse is not None else 0
        if days <= EXPIRED_NOTICE_DAYS:
            return StpDecision(
                action=StpAction.NOTICE,
                reason=(
                    f"EXPIRED {days} days — notice only, no case "
                    f"(§17.1, ≤ {EXPIRED_NOTICE_DAYS} days)"
                ),
            )
        return _maybe_auto_file(
            document,
            category="UNINSURED",
            severity="MEDIUM",
            threshold=EXPIRED_LONG_CONFIDENCE,
            label=f"EXPIRED {days} days",
        )
    if document.verdict is VehicleVerdict.UNINSURED:
        return _maybe_auto_file(
            document,
            category="UNINSURED",
            severity="MEDIUM",
            threshold=UNINSURED_CONFIDENCE,
            label="UNINSURED",
        )
    if document.verdict is VehicleVerdict.STOLEN_OR_SCRAPPED:
        return _maybe_auto_file(
            document,
            category="STOLEN",
            severity="HIGH",
            threshold=STOLEN_CONFIDENCE,
            label="STOLEN_OR_SCRAPPED",
        )
    assert_never(document.verdict)


def apply_stp(
    *,
    verdict: VerdictDocument | None,
    response: Q1Response | None,
    app_root: Path,
    catalog: SourceCatalog | None = None,
    queue: ReviewQueue | None = None,
    file_case: FileCaseFn | None = None,
) -> StpResult:
    """Apply the rules table: file through the wrapper, or queue with the envelope."""
    held_queue = queue if queue is not None else ReviewQueue(app_root)
    if verdict is None:
        return StpResult(
            action=StpAction.NO_ACTION,
            reason="no verdict — nothing to file or queue",
            vrn="",
            sighting_window="",
        )
    window = sighting_window_of(response, verdict.asof)
    decision = decide_action(verdict)
    if decision.action is StpAction.NO_ACTION or decision.action is StpAction.NOTICE:
        return StpResult(
            action=decision.action,
            reason=decision.reason,
            vrn=verdict.vrn,
            sighting_window=window,
            category=decision.category,
            severity=decision.severity,
        )
    if decision.action is StpAction.REVIEW:
        _enqueue(held_queue, verdict, response, window, decision.reason)
        return StpResult(
            action=StpAction.REVIEW,
            reason=decision.reason,
            vrn=verdict.vrn,
            sighting_window=window,
            queued=True,
        )

    category = _category_for_file(decision, response)
    if response is None:
        reason = "refusing to auto-file without a §15 evidence envelope"
        _enqueue(held_queue, verdict, response, window, reason)
        return StpResult(
            action=StpAction.REVIEW,
            reason=reason,
            vrn=verdict.vrn,
            sighting_window=window,
            queued=True,
            category=category,
            severity=decision.severity,
        )
    owner_name = _owner_name(response)
    if owner_name is None:
        reason = (
            "Owner.owner_name is missing — MR-049 cannot split a name that is not there "
            "(§9.7); queued rather than filed"
        )
        _enqueue(held_queue, verdict, response, window, reason)
        return StpResult(
            action=StpAction.REVIEW,
            reason=reason,
            vrn=verdict.vrn,
            sighting_window=window,
            queued=True,
            category=category,
            severity=decision.severity,
            mapping_rule_id=REVERSE_RULE_ID,
        )

    split = OWNER_MAP.reverse(owner_name)
    bundle = _evidence_bundle(response, verdict, window, owner_name, split)
    request = FileCaseRequest(
        vehicle_id=verdict.vrn,
        category=category,
        severity=decision.severity or "MEDIUM",
        sighting_window=window,
        reported_by=owner_name,
        evidence_bundle=bundle,
    )
    filer = file_case if file_case is not None else _filer_from_catalog(catalog)
    if filer is None:
        reason = "morth wrapper is not reachable — action queued (§14.4, §17)"
        _enqueue(held_queue, verdict, response, window, reason)
        return StpResult(
            action=StpAction.REVIEW,
            reason=reason,
            vrn=verdict.vrn,
            sighting_window=window,
            queued=True,
            category=category,
            severity=decision.severity,
            mapping_rule_id=REVERSE_RULE_ID,
        )
    try:
        filed = filer(request)
    except (StpWriteError, ValueError, OSError) as exc:
        reason = f"POST /case failed — queued, nothing filed ({exc})"
        _enqueue(held_queue, verdict, response, window, reason)
        return StpResult(
            action=StpAction.REVIEW,
            reason=reason,
            vrn=verdict.vrn,
            sighting_window=window,
            queued=True,
            category=category,
            severity=decision.severity,
            mapping_rule_id=REVERSE_RULE_ID,
        )
    return StpResult(
        action=StpAction.AUTO_FILE,
        reason=decision.reason,
        vrn=verdict.vrn,
        sighting_window=window,
        case_ref=filed.case_ref,
        created=filed.created,
        category=category,
        severity=decision.severity,
        mapping_rule_id=REVERSE_RULE_ID,
    )


def sighting_window_of(response: Q1Response | None, asof: date) -> str:
    """Idempotency window (`§17.3`) as `YYYY-MM-DD/YYYY-MM-DD`.

    Six cameras in one passage share the min-max of their `seen_at` dates. A
    lookup with no sightings (still a legal Q1) uses `:asof` as a one-day window
    rather than inventing a range the vehicle was not seen in.
    """
    dates: list[date] = []
    if response is not None:
        for item in response.sightings:
            parsed = _as_date(item.seen_at.value)
            if parsed is not None:
                dates.append(parsed)
    if not dates:
        stamp = asof.isoformat()
        return f"{stamp}/{stamp}"
    return f"{min(dates).isoformat()}/{max(dates).isoformat()}"


def file_queued(
    app_root: Path,
    *,
    vrn: str,
    sighting_window: str,
    actor: str,
    verdict: str | None = None,
    catalog: SourceCatalog | None = None,
    queue: ReviewQueue | None = None,
    file_case: FileCaseFn | None = None,
) -> StpResult:
    """Operator files a queued item. Uses the stored envelope, not a fresh 360."""
    held_queue = queue if queue is not None else ReviewQueue(app_root)
    item = held_queue.find(vrn, sighting_window, verdict)
    if item is None:
        raise KeyError(f"no queued item for {vrn} in {sighting_window}")
    if item.status == "DISMISSED":
        raise ValueError("a dismissed item is not filed")
    if item.status == "FILED":
        return StpResult(
            action=StpAction.HUMAN_FILE,
            reason="already filed — idempotent on the queue key",
            vrn=item.vrn,
            sighting_window=item.sighting_window,
            case_ref=item.case_ref,
            created=False,
            category=_category_from_item(item),
        )
    if item.verdict not in FILEABLE_VERDICTS:
        raise ValueError(
            f"{item.verdict} does not support an enforcement case (§17.1): refusing to "
            f"file {item.vrn}. The queued evidence is a snapshot; if a registry was "
            "silent when it was taken, re-open the vehicle now that it answers and file "
            "from a verdict that stands up."
        )
    if item.evidence is None:
        raise ValueError("refusing to file without a §15 evidence envelope")
    owner_name = _owner_from_evidence(item.evidence)
    if owner_name is None:
        raise ValueError(
            "Owner.owner_name is missing — MR-049 cannot split a name that is not there "
            "(§9.7); not marked filed"
        )
    category = _category_from_item(item)
    if category in {"STOLEN", "SCRAPPED_ON_ROAD"}:
        severity: EnforcementSeverity = "HIGH"
    else:
        severity = "MEDIUM"
    split = OWNER_MAP.reverse(owner_name)
    bundle = dict(item.evidence)
    bundle["sighting_window"] = item.sighting_window
    bundle["stp"] = {
        "mapping_rule_id": REVERSE_RULE_ID,
        "reported_by": owner_name,
        "reported_by_split": dict(split),
        "actor": actor,
        "decision": StpAction.HUMAN_FILE.value,
    }
    request = FileCaseRequest(
        vehicle_id=item.vrn,
        category=category,
        severity=severity,
        sighting_window=item.sighting_window,
        reported_by=owner_name,
        evidence_bundle=bundle,
    )
    filer = file_case if file_case is not None else _filer_from_catalog(catalog)
    if filer is None:
        raise ValueError("morth wrapper is not reachable — not marked filed (§14.4, §17)")
    try:
        filed = filer(request)
    except (StpWriteError, ValueError, OSError) as exc:
        raise ValueError(f"POST /case failed — nothing filed ({exc})") from exc
    held_queue.put(
        replace(
            item,
            status="FILED",
            actor=actor,
            decided_at=_now_iso(),
            case_ref=str(filed.case_ref),
        )
    )
    return StpResult(
        action=StpAction.HUMAN_FILE,
        reason=f"operator {actor} filed from the review queue",
        vrn=item.vrn,
        sighting_window=item.sighting_window,
        case_ref=filed.case_ref,
        created=filed.created,
        category=category,
        severity=severity,
        mapping_rule_id=REVERSE_RULE_ID,
    )


def dismiss_queued(
    app_root: Path,
    *,
    vrn: str,
    sighting_window: str,
    actor: str,
    verdict: str | None = None,
    queue: ReviewQueue | None = None,
) -> StpResult:
    """Operator dismisses a queued item. Nothing is written to MoRTH."""
    held_queue = queue if queue is not None else ReviewQueue(app_root)
    item = held_queue.find(vrn, sighting_window, verdict)
    if item is None:
        raise KeyError(f"no queued item for {vrn} in {sighting_window}")
    if item.status == "FILED":
        raise ValueError("a filed item is not dismissed")
    if item.status != "DISMISSED":
        held_queue.put(
            replace(
                item,
                status="DISMISSED",
                actor=actor,
                decided_at=_now_iso(),
            )
        )
    return StpResult(
        action=StpAction.DISMISS,
        reason=f"operator {actor} dismissed — nothing filed",
        vrn=item.vrn,
        sighting_window=item.sighting_window,
    )


def _maybe_auto_file(
    document: VerdictDocument,
    *,
    category: EnforcementCategory,
    severity: EnforcementSeverity,
    threshold: float,
    label: str,
) -> StpDecision:
    if document.confidence < threshold:
        return StpDecision(
            action=StpAction.REVIEW,
            reason=(
                f"{label} confidence {document.confidence:.2f} below {threshold:.2f} "
                f"— review queue, never auto-filed (§17.1)"
            ),
            category=category,
            severity=severity,
            threshold=threshold,
        )
    if document.action_blocked:
        return StpDecision(
            action=StpAction.REVIEW,
            reason=(
                f"{label} would auto-file but morth did not answer — action blocked, "
                f"queued (§14.4, §17)"
            ),
            category=category,
            severity=severity,
            threshold=threshold,
        )
    return StpDecision(
        action=StpAction.AUTO_FILE,
        reason=f"{label} confidence {document.confidence:.2f} ≥ {threshold:.2f} — auto-file",
        category=category,
        severity=severity,
        threshold=threshold,
    )


def _category_for_file(
    decision: StpDecision, response: Q1Response | None
) -> EnforcementCategory:
    if decision.severity == "HIGH":
        if response is not None:
            for item in response.adverse:
                if item.kind.value == "SCRAPPAGE":
                    return "SCRAPPED_ON_ROAD"
        return "STOLEN"
    return decision.category or "UNINSURED"


def _owner_name(response: Q1Response) -> str | None:
    envelope = response.owner.get("owner_name")
    if envelope is None:
        return None
    value = envelope.value
    if value is None:
        return None
    name = str(value).strip()
    return name or None


def _owner_from_evidence(evidence: Mapping[str, Any]) -> str | None:
    owner = evidence.get("owner")
    if not isinstance(owner, Mapping):
        return None
    envelope = owner.get("owner_name")
    if not isinstance(envelope, Mapping):
        return None
    value = envelope.get("value")
    if value is None:
        return None
    name = str(value).strip()
    return name or None


def _category_from_item(item: ReviewItem) -> EnforcementCategory:
    if item.verdict == "STOLEN_OR_SCRAPPED":
        evidence = item.evidence or {}
        adverse = evidence.get("adverse")
        if isinstance(adverse, list):
            for row in adverse:
                if not isinstance(row, Mapping):
                    continue
                kind = row.get("kind")
                if isinstance(kind, Mapping):
                    kind = kind.get("value")
                if str(kind) == "SCRAPPAGE":
                    return "SCRAPPED_ON_ROAD"
        return "STOLEN"
    return "UNINSURED"


def _evidence_bundle(
    response: Q1Response,
    verdict: VerdictDocument,
    window: str,
    owner_name: str,
    split: Mapping[str, str],
) -> dict[str, object]:
    """The §15 envelope plus the §17 decision — the Ministry receives the reasoning."""
    bundle: dict[str, object] = dict(response.as_evidence_bundle())
    bundle["verdict"] = verdict.model_dump(mode="json")
    bundle["sighting_window"] = window
    bundle["stp"] = {
        "mapping_rule_id": REVERSE_RULE_ID,
        "reported_by": owner_name,
        "reported_by_split": dict(split),
    }
    return bundle


def _enqueue(
    queue: ReviewQueue,
    verdict: VerdictDocument,
    response: Q1Response | None,
    window: str,
    reason: str,
) -> None:
    evidence: dict[str, Any] | None = None
    if response is not None:
        evidence = dict(response.as_evidence_bundle())
        evidence["verdict"] = verdict.model_dump(mode="json")
    queue.enqueue(
        ReviewItem(
            vrn=verdict.vrn,
            verdict=verdict.verdict.value,
            identity_outcome=verdict.identity_outcome,
            reason=reason,
            sighting_window=window,
            queued_at=_now_iso(),
            evidence=evidence,
        )
    )


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _filer_from_catalog(catalog: SourceCatalog | None) -> FileCaseFn | None:
    if catalog is None:
        return None

    def _file(request: FileCaseRequest) -> FileCaseResponse:
        result = catalog.post_json(
            WRITE_SOURCE, WRITE_PATH, request.model_dump(mode="json")
        )
        match result:
            case Answered(payload=payload):
                return FileCaseResponse.model_validate(payload)
            case AnsweredEmpty():
                raise StpWriteError(
                    "morth answered POST /case with nothing — that is not a filed case"
                )
            case NoResponse(reason=why, detail=detail):
                raise StpWriteError(
                    f"morth did not answer POST /case ({why.value}): {detail}"
                )

    return _file


def _as_date(value: object) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None

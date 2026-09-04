"""Entity resolution (`SETU-0032`, `§12`, `C§8.1`, `C§8.2`, `C§1.4`).

Identity from evidence. Exact `vrn` match after `§11` is the common path. OCR-damaged
plates never take that path: `§10.2` would invert them into five exact misses and
present five sources as answering "nothing found". Resolution is therefore two-stage
(`D-012`):

1. Block on plate length and leading state code via `GET /candidates` on `rto` alone.
2. Rank by confusion-aware distance, corroborate with independent evidence, and only
   then fan out on a *resolved* canonical plate.

`AMBIGUOUS` never auto-resolves (`C§1.4` question 2) and never triggers stage-2 fan-out.
A source that did not answer is not a source that answered with no match (`§14.2`).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final, Literal

import httpx

_SRC = Path(__file__).resolve().parents[1]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from common.descriptor import SourceDescriptor  # noqa: E402
from common.query import (  # noqa: E402
    MAX_IN_VALUES,
    CandidateRequest,
    CandidateResponse,
    EqualityPredicate,
    MembershipPredicate,
    Predicate,
    QueryRequest,
    QueryResponse,
)
from common.result import (  # noqa: E402
    Answered,
    FailureReason,
    NoResponse,
    Outcome,
    SourceResult,
)
from mapping.owner import OWNER_MAP  # noqa: E402
from mediator.catalog import SourceCatalog, SourceRegistration  # noqa: E402
from mediator.execute import (  # noqa: E402
    ExecutedPlan,
    SourceState,
    dispatch_candidates,
    dispatch_query,
    execute_plan,
)
from mediator.normalize import canon_vrn  # noqa: E402
from mediator.plan import identity_source_id, plan_query  # noqa: E402
from mediator.reformulate import (  # noqa: E402
    NeedsIdentityResolution,
    exact_canonical,
    q1_for_vrn,
)

# Bidirectional, OCR-plausible only (`§12.1`, `H12`). Same pairs the generator uses;
# tests pin the two copies together so they cannot drift.
OCR_SUBSTITUTIONS: Final[dict[str, str]] = {
    "O": "0",
    "0": "O",
    "I": "1",
    "1": "I",
    "S": "5",
    "5": "S",
    "B": "8",
    "8": "B",
    "Z": "2",
    "2": "Z",
}

OCR_SUB_TENTHS: Final[int] = 3  # 0.3
EDIT_TENTHS: Final[int] = 10  # 1.0 insert / delete / other substitution
RESOLVE_LIMIT_TENTHS: Final[int] = 10  # distance ≤ 1.0
KEEP_UNRESOLVED: Final[int] = 8

# observed_vehicle.body_type → rto.vehicle_class values that agree (`§12.1` step 3).
# Not string equality: the two columns are different vocabularies. The pairing is
# the generator's KINDS table, published so fusion can reuse it.
BODY_CLASS_AGREEMENT: Final[dict[str, frozenset[str]]] = {
    "HATCHBACK": frozenset({"LMV", "MCWG"}),
    "SEDAN": frozenset({"LMV"}),
    "SUV": frozenset({"LMV"}),
    "TRUCK": frozenset({"HGV"}),
    "LCV": frozenset({"LMV-TR"}),
}

STAGE_TWO_SOURCES: Final[frozenset[str]] = frozenset(
    {"anpr", "insurance", "theft", "morth"}
)


class IdentityOutcome(StrEnum):
    """`§12.1` step 4. Distinct on purpose — callers branch, they do not coerce."""

    RESOLVED = "RESOLVED"
    AMBIGUOUS = "AMBIGUOUS"
    UNRESOLVED = "UNRESOLVED"


class ResolutionPath(StrEnum):
    EXACT = "exact"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class Corroboration:
    """Which independent signals fired (`§12.3`, `C§8.2`). Never a bare boolean."""

    body_type: bool = False
    jurisdiction: bool = False

    @property
    def fired(self) -> tuple[str, ...]:
        names: list[str] = []
        if self.body_type:
            names.append("body_type")
        if self.jurisdiction:
            names.append("jurisdiction")
        return tuple(names)

    @property
    def any_fired(self) -> bool:
        return self.body_type or self.jurisdiction


@dataclass(frozen=True)
class CandidateAttributes:
    """What `/candidates` does not return — fetched from `rto.registration` in stage 1."""

    vehicle_class: str | None = None
    rto_code: str | None = None
    owner_id: int | None = None


@dataclass(frozen=True)
class SightingEvidence:
    """Independent evidence for `§12.1` step 3.

    Passed in by the caller (the sighting that triggered the search). Fetching it is
    not stage-2 fan-out: fan-out uses the *resolved* plate against the other four
    registries. A missing sighting and a silent ANPR are different `outcome`s.
    """

    body_type: str | None = None
    jurisdiction: str | None = None
    outcome: Outcome = Outcome.ANSWERED

    @classmethod
    def silent(cls) -> SightingEvidence:
        return cls(outcome=Outcome.NO_RESPONSE)

    @classmethod
    def empty(cls) -> SightingEvidence:
        return cls(outcome=Outcome.ANSWERED_EMPTY)


@dataclass(frozen=True)
class RankedCandidate:
    vrn: str
    source_spelling: str
    distance_tenths: int
    corroboration: Corroboration
    vehicle_class: str | None = None
    rto_code: str | None = None

    @property
    def distance(self) -> float:
        return self.distance_tenths / 10.0


@dataclass(frozen=True)
class VehicleResolution:
    """One identity decision, with the evidence `§12.3` requires."""

    outcome: IdentityOutcome
    observed: str
    observed_canon: str
    path: ResolutionPath
    resolved_vrn: str | None
    candidates: tuple[RankedCandidate, ...]
    truncated: bool
    reason: str
    anchor_outcome: Outcome | None
    anchor_failure: FailureReason | None = None
    k_cap: int | None = None

    @property
    def fan_out(self) -> bool:
        """Stage 2 is allowed only for a resolved identity (`§12.1`)."""
        return self.outcome is IdentityOutcome.RESOLVED


@dataclass(frozen=True)
class OwnerMatch:
    """`§12.2` — retain the method, not a bare boolean."""

    matched: bool
    method: Literal["owner_id", "concat_name"]
    owner_id: int | None = None
    rto_name: str | None = None
    morth_concat: str | None = None


@dataclass(frozen=True)
class ResolvedFetch:
    """Stage 1 plus, only when `fan_out`, the ordinary single-stage dispatch."""

    resolution: VehicleResolution
    executed: ExecutedPlan | None
    sources_called: frozenset[str]


def is_exact_identity(observed: str) -> bool:
    """A plate `§10.2` may invert. Anything else is `§12.1` stage 1."""
    try:
        exact_canonical(observed)
    except NeedsIdentityResolution:
        return False
    return True


def blocking_key(observed: str) -> CandidateRequest | None:
    """Length and leading state of the *canonical* form (`D-025`). Never a caller `k`."""
    canon = canon_vrn(observed)
    if len(canon) < 2 or not (canon[0].isalpha() and canon[1].isalpha()):
        return None
    return CandidateRequest(plate_length=len(canon), state_code=canon[:2])


def confusion_distance(left: str, right: str) -> float:
    """Edit distance in canonical form. OCR-plausible substitutions cost 0.3."""
    return _distance_tenths(canon_vrn(left), canon_vrn(right)) / 10.0


def _sub_tenths(left: str, right: str) -> int:
    if left == right:
        return 0
    if OCR_SUBSTITUTIONS.get(left) == right:
        return OCR_SUB_TENTHS
    return EDIT_TENTHS


def _distance_tenths(left: str, right: str) -> int:
    if left == right:
        return 0
    n, m = len(left), len(right)
    if n == 0:
        return m * EDIT_TENTHS
    if m == 0:
        return n * EDIT_TENTHS
    prev = [j * EDIT_TENTHS for j in range(m + 1)]
    for i, ca in enumerate(left, 1):
        curr = [i * EDIT_TENTHS]
        for j, cb in enumerate(right, 1):
            sub = prev[j - 1] + _sub_tenths(ca, cb)
            delete = prev[j] + EDIT_TENTHS
            insert = curr[-1] + EDIT_TENTHS
            curr.append(min(sub, delete, insert))
        prev = curr
    return prev[m]


def body_type_agrees(body_type: str | None, vehicle_class: str | None) -> bool:
    if not body_type or not vehicle_class:
        return False
    accepted = BODY_CLASS_AGREEMENT.get(body_type.strip().upper())
    return accepted is not None and vehicle_class.strip().upper() in accepted


def jurisdiction_agrees(jurisdiction: str | None, rto_code: str | None) -> bool:
    if not jurisdiction or not rto_code:
        return False
    return jurisdiction.strip().upper() == rto_code.strip().upper()


def corroborate(
    sighting: SightingEvidence | None, attributes: CandidateAttributes | None
) -> Corroboration:
    if sighting is None or sighting.outcome is not Outcome.ANSWERED or attributes is None:
        return Corroboration()
    return Corroboration(
        body_type=body_type_agrees(sighting.body_type, attributes.vehicle_class),
        jurisdiction=jurisdiction_agrees(sighting.jurisdiction, attributes.rto_code),
    )


def resolve_identity(
    observed: str,
    *,
    candidates: Sequence[str] = (),
    truncated: bool = False,
    k_cap: int | None = None,
    attributes: Mapping[str, CandidateAttributes] | None = None,
    sighting: SightingEvidence | None = None,
    anchor_outcome: Outcome | None = None,
    anchor_failure: FailureReason | None = None,
) -> VehicleResolution:
    """Pure identity. Exact canonical plates never rank; damaged plates never invert."""
    if is_exact_identity(observed):
        canon = exact_canonical(observed)
        hit = RankedCandidate(
            vrn=canon,
            source_spelling=observed,
            distance_tenths=0,
            corroboration=Corroboration(),
        )
        return VehicleResolution(
            outcome=IdentityOutcome.RESOLVED,
            observed=observed,
            observed_canon=canon,
            path=ResolutionPath.EXACT,
            resolved_vrn=canon,
            candidates=(hit,),
            truncated=False,
            reason="exact vrn after normalization (§11, §12.1 primary path)",
            anchor_outcome=None,
            k_cap=k_cap,
        )

    observed_canon = canon_vrn(observed)
    if anchor_outcome is Outcome.NO_RESPONSE:
        return VehicleResolution(
            outcome=IdentityOutcome.UNRESOLVED,
            observed=observed,
            observed_canon=observed_canon,
            path=ResolutionPath.BLOCKED,
            resolved_vrn=None,
            candidates=(),
            truncated=False,
            reason=(
                "rto did not answer /candidates — that is not an empty candidate "
                "set, and it is not a non-match (§14.2, D-012)"
            ),
            anchor_outcome=anchor_outcome,
            anchor_failure=anchor_failure,
            k_cap=k_cap,
        )

    attrs = attributes or {}
    ranked = _rank(observed_canon, candidates, attrs, sighting)
    retained = _retain(ranked, truncated=truncated)
    outcome, resolved, reason = _decide(ranked, truncated, sighting)
    return VehicleResolution(
        outcome=outcome,
        observed=observed,
        observed_canon=observed_canon,
        path=ResolutionPath.BLOCKED,
        resolved_vrn=resolved,
        candidates=retained,
        truncated=truncated,
        reason=reason,
        anchor_outcome=anchor_outcome if anchor_outcome is not None else Outcome.ANSWERED,
        anchor_failure=anchor_failure,
        k_cap=k_cap,
    )


def _rank(
    observed_canon: str,
    candidates: Sequence[str],
    attributes: Mapping[str, CandidateAttributes],
    sighting: SightingEvidence | None,
) -> tuple[RankedCandidate, ...]:
    seen: set[str] = set()
    rows: list[RankedCandidate] = []
    for spelling in candidates:
        vrn = canon_vrn(spelling)
        if not vrn or vrn in seen:
            continue
        seen.add(vrn)
        attr = attributes.get(vrn)
        tenths = _distance_tenths(observed_canon, vrn)
        rows.append(
            RankedCandidate(
                vrn=vrn,
                source_spelling=spelling,
                distance_tenths=tenths,
                corroboration=corroborate(sighting, attr),
                vehicle_class=None if attr is None else attr.vehicle_class,
                rto_code=None if attr is None else attr.rto_code,
            )
        )
    rows.sort(key=lambda row: (row.distance_tenths, row.vrn))
    return tuple(rows)


def _retain(
    ranked: Sequence[RankedCandidate], *, truncated: bool
) -> tuple[RankedCandidate, ...]:
    if truncated:
        return tuple(ranked)
    close = tuple(
        row for row in ranked if row.distance_tenths <= RESOLVE_LIMIT_TENTHS
    )
    if close:
        return close
    return tuple(ranked[:KEEP_UNRESOLVED])


def _decide(
    ranked: Sequence[RankedCandidate],
    truncated: bool,
    sighting: SightingEvidence | None,
) -> tuple[IdentityOutcome, str | None, str]:
    if truncated:
        return (
            IdentityOutcome.AMBIGUOUS,
            None,
            "candidate set truncated at the wrapper cap — the best match may not "
            "have fitted, so identity is AMBIGUOUS rather than a pick (D-012, D-025)",
        )
    if not ranked:
        return (
            IdentityOutcome.UNRESOLVED,
            None,
            "rto answered /candidates with no identities in the block "
            "(answered nothing, not a timeout)",
        )
    close = [row for row in ranked if row.distance_tenths <= RESOLVE_LIMIT_TENTHS]
    if not close:
        nearest = ranked[0]
        return (
            IdentityOutcome.UNRESOLVED,
            None,
            f"no candidate within distance 1.0 (nearest {nearest.vrn} at "
            f"{nearest.distance})",
        )
    best = close[0].distance_tenths
    tied = [row for row in close if row.distance_tenths == best]
    if len(tied) > 1:
        plates = ", ".join(row.vrn for row in tied)
        return (
            IdentityOutcome.AMBIGUOUS,
            None,
            f"equally-close candidates at distance {tied[0].distance}: {plates} "
            "— AMBIGUOUS never auto-resolves (C§1.4)",
        )
    winner = tied[0]
    if sighting is not None and sighting.outcome is Outcome.NO_RESPONSE:
        return (
            IdentityOutcome.UNRESOLVED,
            None,
            "independent evidence did not answer; a silent sighting is not a "
            "failed corroboration and not a non-match (§14.2)",
        )
    if winner.corroboration.any_fired:
        signals = ",".join(winner.corroboration.fired)
        return (
            IdentityOutcome.RESOLVED,
            winner.vrn,
            f"unique candidate {winner.vrn} at distance {winner.distance}, "
            f"corroborated by {signals}",
        )
    return (
        IdentityOutcome.UNRESOLVED,
        None,
        f"unique candidate {winner.vrn} at distance {winner.distance} is not "
        "corroborated — not silently accepted (§12.1)",
    )


def normalize_person_name(name: str) -> str:
    """Concat-normalization for `§12.2`: casefold, collapse whitespace."""
    return " ".join(name.casefold().split())


def resolve_owner_by_id(left: int, right: int) -> OwnerMatch:
    """Owner identity inside `rto` is `owner_id` (`§12.2`)."""
    return OwnerMatch(matched=left == right, method="owner_id", owner_id=left)


def resolve_owner_by_concat_name(
    rto_full_name: str, morth_first: str, morth_last: str
) -> OwnerMatch:
    """The one cross-source person case: `morth.reported_by` vs `rto.owner_full_name`."""
    concat = OWNER_MAP.concat_morth(morth_first, morth_last)
    matched = normalize_person_name(rto_full_name) == normalize_person_name(concat)
    return OwnerMatch(
        matched=matched,
        method="concat_name",
        rto_name=rto_full_name,
        morth_concat=concat,
    )


def should_fan_out(resolution: VehicleResolution) -> bool:
    return resolution.fan_out


def resolve_against_rto(
    observed: str,
    catalog: SourceCatalog,
    descriptors: Mapping[str, SourceDescriptor],
    *,
    transport: httpx.MockTransport | None = None,
    sighting: SightingEvidence | None = None,
) -> VehicleResolution:
    """Stage 1 against the identity anchor. Does not call the other four sources."""

    async def _run() -> VehicleResolution:
        async with httpx.AsyncClient(transport=transport) as client:
            return await _stage_one(
                observed, catalog, descriptors, client=client, sighting=sighting
            )

    return asyncio.run(_run())


def resolve_and_fetch(
    observed: str,
    catalog: SourceCatalog,
    descriptors: Mapping[str, SourceDescriptor],
    *,
    transport: httpx.MockTransport | None = None,
    sighting: SightingEvidence | None = None,
) -> ResolvedFetch:
    """Two-stage: resolve, then fan out only on `RESOLVED` (`§12.1`)."""
    called: set[str] = set()

    async def _run() -> tuple[VehicleResolution, ExecutedPlan | None]:
        async with httpx.AsyncClient(transport=transport) as client:
            resolution = await _stage_one(
                observed,
                catalog,
                descriptors,
                client=client,
                sighting=sighting,
                called=called,
            )
            if not resolution.fan_out:
                return resolution, None
            assert resolution.resolved_vrn is not None
            plan = plan_query(
                q1_for_vrn(resolution.resolved_vrn),
                descriptors,
                catalog.registrations,
            )
            executed = await execute_plan(plan, catalog, descriptors, client=client)
            for report in executed.sources:
                if report.state is SourceState.CALLED:
                    called.add(report.source_id)
            return resolution, executed

    resolution, executed = asyncio.run(_run())
    return ResolvedFetch(
        resolution=resolution, executed=executed, sources_called=frozenset(called)
    )


async def _stage_one(
    observed: str,
    catalog: SourceCatalog,
    descriptors: Mapping[str, SourceDescriptor],
    *,
    client: httpx.AsyncClient,
    sighting: SightingEvidence | None,
    called: set[str] | None = None,
) -> VehicleResolution:
    if is_exact_identity(observed):
        return resolve_identity(observed)

    key = blocking_key(observed)
    if key is None:
        return VehicleResolution(
            outcome=IdentityOutcome.UNRESOLVED,
            observed=observed,
            observed_canon=canon_vrn(observed),
            path=ResolutionPath.BLOCKED,
            resolved_vrn=None,
            candidates=(),
            truncated=False,
            reason="observed plate has no blocking key (length + two-letter state)",
            anchor_outcome=None,
        )

    source_id = identity_source_id()
    registration = catalog.registration(source_id)
    result = await dispatch_candidates(client, registration, key)
    if called is not None:
        called.add(source_id)

    if isinstance(result, NoResponse):
        return resolve_identity(
            observed,
            anchor_outcome=Outcome.NO_RESPONSE,
            anchor_failure=result.reason,
        )

    assert isinstance(result, Answered)
    payload: CandidateResponse = result.payload
    close_spellings = _close_spellings(canon_vrn(observed), payload.candidates)
    attributes = await _registration_attributes(
        client, registration, descriptors[source_id], close_spellings
    )
    if called is not None and attributes:
        called.add(source_id)
    return resolve_identity(
        observed,
        candidates=payload.candidates,
        truncated=payload.truncated,
        k_cap=payload.k_cap,
        attributes=attributes,
        sighting=sighting,
        anchor_outcome=Outcome.ANSWERED,
    )


def _close_spellings(observed_canon: str, candidates: Sequence[str]) -> tuple[str, ...]:
    ranked = []
    for spelling in candidates:
        vrn = canon_vrn(spelling)
        if not vrn:
            continue
        ranked.append((_distance_tenths(observed_canon, vrn), spelling))
    ranked.sort(key=lambda item: (item[0], item[1]))
    close = tuple(
        spelling
        for tenths, spelling in ranked
        if tenths <= RESOLVE_LIMIT_TENTHS
    )
    return close if close else tuple(spelling for _, spelling in ranked[:KEEP_UNRESOLVED])


async def _registration_attributes(
    client: httpx.AsyncClient,
    registration: SourceRegistration,
    descriptor: SourceDescriptor,
    spellings: Sequence[str],
) -> dict[str, CandidateAttributes]:
    if not spellings:
        return {}
    relation = "registration"
    attribute = descriptor.shared_key.attribute
    unique = tuple(dict.fromkeys(spellings))
    batches = [
        unique[index : index + MAX_IN_VALUES]
        for index in range(0, len(unique), MAX_IN_VALUES)
    ]
    out: dict[str, CandidateAttributes] = {}
    for batch in batches:
        predicate: Predicate
        if len(batch) == 1:
            predicate = EqualityPredicate(attribute=attribute, value=batch[0])
        else:
            predicate = MembershipPredicate(attribute=attribute, values=batch)
        request = QueryRequest(relation=relation, predicates=(predicate,))
        result: SourceResult[QueryResponse] = await dispatch_query(
            client, registration, request
        )
        if not isinstance(result, Answered):
            continue
        for row in result.payload.rows:
            raw = row.get(attribute)
            if raw is None or raw == "":
                continue
            vrn = canon_vrn(str(raw))
            class_cell = row.get("vehicle_class")
            code_cell = row.get("rto_code")
            owner_cell = row.get("owner_id")
            owner_id: int | None
            if isinstance(owner_cell, int) and not isinstance(owner_cell, bool):
                owner_id = owner_cell
            elif isinstance(owner_cell, str) and owner_cell.isdigit():
                owner_id = int(owner_cell)
            else:
                owner_id = None
            out[vrn] = CandidateAttributes(
                vehicle_class=None if class_cell is None else str(class_cell),
                rto_code=None if code_cell is None else str(code_cell),
                owner_id=owner_id,
            )
    return out


def format_resolution(resolution: VehicleResolution) -> str:
    """Owner-check rendering: outcome, resolved plate, distances, signals."""
    resolved = resolution.resolved_vrn or "(none)"
    lines = [
        f"identity    {resolution.outcome.value}",
        f"observed    {resolution.observed}",
        f"canonical   {resolution.observed_canon}",
        f"resolved    {resolved}",
        f"path        {resolution.path.value}",
        f"fan_out     {str(resolution.fan_out).lower()}",
        f"truncated   {str(resolution.truncated).lower()}",
        f"reason      {resolution.reason}",
        "candidates",
    ]
    if not resolution.candidates:
        lines.append("  (none)")
    for row in resolution.candidates:
        signals = ",".join(row.corroboration.fired) or "-"
        lines.append(f"  {row.vrn}  d={row.distance}  {signals}")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.mediator.resolve",
        description="§12 identity resolution — exact match, or blocked OCR ranking.",
    )
    parser.add_argument("observed", help="the plate as read, possibly OCR-damaged")
    parser.add_argument(
        "--against",
        action="append",
        default=[],
        help="a candidate identity in any source spelling (repeatable)",
    )
    parser.add_argument("--body-type", dest="body_type", help="observed_vehicle.body_type")
    parser.add_argument(
        "--vehicle-class", dest="vehicle_class", help="rto.registration.vehicle_class"
    )
    parser.add_argument("--jurisdiction", help="cameras.jurisdiction")
    parser.add_argument("--rto-code", dest="rto_code", help="rto.registration.rto_code")
    parser.add_argument(
        "--truncated",
        action="store_true",
        help="treat the candidate set as truncated at the wrapper cap",
    )
    parser.add_argument("--k-cap", dest="k_cap", type=int, default=None)
    parser.add_argument(
        "--silent-anchor",
        action="store_true",
        help="rto did not answer /candidates (NO_RESPONSE)",
    )
    args = parser.parse_args(argv)

    sighting: SightingEvidence | None = None
    if args.body_type is not None or args.jurisdiction is not None:
        sighting = SightingEvidence(
            body_type=args.body_type, jurisdiction=args.jurisdiction
        )

    attributes: dict[str, CandidateAttributes] = {}
    if args.vehicle_class is not None or args.rto_code is not None:
        attr = CandidateAttributes(
            vehicle_class=args.vehicle_class, rto_code=args.rto_code
        )
        for spelling in args.against:
            attributes[canon_vrn(spelling)] = attr

    if args.silent_anchor:
        resolution = resolve_identity(
            args.observed,
            anchor_outcome=Outcome.NO_RESPONSE,
            anchor_failure=FailureReason.TIMEOUT,
        )
    else:
        resolution = resolve_identity(
            args.observed,
            candidates=args.against,
            truncated=args.truncated,
            k_cap=args.k_cap,
            attributes=attributes,
            sighting=sighting,
        )
    sys.stdout.write(format_resolution(resolution))
    return 0 if resolution.outcome is not IdentityOutcome.UNRESOLVED else 1


if __name__ == "__main__":
    raise SystemExit(main())

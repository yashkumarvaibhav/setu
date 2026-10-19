"""Preview: evaluate the published knowledge over current native snapshots. Read-only.

Inputs are snapshots already fetched through wrapper HTTP. This module opens no store,
reads no benchmark file and never writes. Every call recomputes from the snapshots it is
given, so an inserted, modified or deleted record is reflected on the next preview.
"""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

from cleanse.dictionary import Dictionaries, Lookup
from cleanse.features import (
    ORIGINS,
    TARGETS,
    Linker,
    LookupCache,
    Witness,
    build_case,
    key_of,
    text,
    usable,
    witness_from,
)
from cleanse.menu import STATUS_LABELS, Status
from cleanse.proposals import (
    Competitor,
    LookupSummary,
    PlateInput,
    PlateLink,
    Preview,
    Proposal,
    SourceState,
)
from cleanse.rdr import Evaluation, Tree, evaluate
from common.records import NativeRecord, SnapshotReport
from record_match.rank import comparison
from record_match.scoring import Config

ORDER: dict[str, int] = {
    "proposed": 0,
    "conflict": 1,
    "unresolved": 2,
    "missing": 3,
    "unverified": 4,
    "clean": 5,
}
DEFAULT_INCLUDE: tuple[Status, ...] = ("proposed", "conflict", "unresolved", "unverified")
LINK_TO_WITNESS = {
    "ambiguous_link": "ambiguous_link",
    "no_link": "no_link",
    "no_plate": "no_link",
    "unavailable": "unavailable",
}


@dataclass(frozen=True)
class Knowledge:
    version: int
    digest: str
    trees: dict[str, Tree]


class TargetNotFound(LookupError):
    pass


def source_state(source: str, report: SnapshotReport | None) -> SourceState:
    if report is None:
        return SourceState(source_id=source, state="no-response", reason="not requested")
    snapshot = report.snapshot
    return SourceState(
        source_id=source,
        state=report.state,
        reason=report.reason,
        observed_at=snapshot.observed_at.isoformat() if snapshot else None,
        digest=snapshot.digest if snapshot else None,
        rows=snapshot.rows_returned if snapshot else 0,
    )


def competitors(case_lookup: Lookup, witness: Witness) -> tuple[Competitor, ...]:
    lookup_state = case_lookup.state
    found: list[Competitor] = []
    if case_lookup.candidate:
        found.append(Competitor(value=case_lookup.candidate, origin=f"dictionary {lookup_state}"))
    for value in case_lookup.alternatives:
        found.append(Competitor(value=value, origin=f"dictionary {lookup_state} alternative"))
    for value, score in case_lookup.competitors:
        found.append(Competitor(value=value, origin="dictionary fuzzy", score=round(score, 6)))
    for record in witness.records:
        shown = record.canonical or record.raw
        if shown:
            key = ",".join(f"{k}={v}" for k, v in sorted(record.key.items()))
            found.append(
                Competitor(
                    value=shown,
                    origin=f"witness {record.source} {record.relation}.{record.attribute} [{key}]",
                )
            )
    unique: dict[tuple[str, str], Competitor] = {}
    for item in found:
        unique.setdefault((item.value, item.origin), item)
    return tuple(unique.values())


def preview(
    *,
    reports: dict[str, SnapshotReport | None],
    knowledge: Knowledge,
    dictionaries: Dictionaries,
    config: Config,
    scope: Literal["all", "read", "registration"] = "all",
    read_id: int | None = None,
    registration_mark: str | None = None,
    inputs: tuple[PlateInput, ...] = (),
    include: tuple[Status, ...] = DEFAULT_INCLUDE,
    limit: int = 500,
    draft_id: str | None = None,
) -> Preview:
    started = time.perf_counter()
    if scope not in ("all", "read", "registration"):
        raise ValueError("scope must be all, read or registration")
    if scope == "read" and read_id is None:
        raise ValueError("a read preview needs a read ID")
    if scope == "registration" and not (registration_mark and comparison(registration_mark)):
        raise ValueError("a registration preview needs a registration mark")
    anpr_report, rto_report = reports.get("anpr"), reports.get("rto")
    anpr = anpr_report.snapshot if anpr_report else None
    rto = rto_report.snapshot if rto_report else None
    lookups = LookupCache(dictionaries)
    linker = Linker(rto, config)

    plates: dict[object, NativeRecord] = {}
    observed: list[NativeRecord] = []
    for row in anpr.records if anpr else ():
        if row.relation == "plate_reads":
            plates[row.key.get("read_id")] = row
        elif row.relation == "observed_vehicle":
            observed.append(row)

    def recorded(read: object) -> tuple[PlateInput, ...]:
        row = plates.get(read)
        raw = text(row.values.get("plate_text")) if row else None
        return (PlateInput(text=raw, origin="recorded"),) if raw and raw.strip() else ()

    links: dict[object, tuple[PlateLink, NativeRecord | None, tuple[PlateInput, ...]]] = {}
    if scope == "read":
        evidence = inputs or recorded(read_id)
        links[read_id] = (*linker.link(evidence), evidence)
    else:
        for obs in observed:
            read = obs.key.get("read_id")
            evidence = recorded(read)
            links[read] = (*linker.link(evidence), evidence)
    reverse: dict[str, list[tuple[NativeRecord, PlateLink]]] = defaultdict(list)
    for obs in observed:
        held = links.get(obs.key.get("read_id"))
        if held and held[1] is not None:
            reverse[repr(sorted(held[1].key.items()))].append((obs, held[0]))

    proposals: list[Proposal] = []
    evaluations: dict[tuple[str, tuple[tuple[str, object], ...]], Evaluation] = {}
    counts: dict[str, dict[str, int]] = {
        f: dict.fromkeys(ORDER, 0) for f in ("make", "model", "colour", "body")
    }

    def emit(
        row: NativeRecord,
        field: str,
        attribute: str,
        witness: Witness,
        context_make: str | None,
        link: PlateLink | None,
        evidence: tuple[PlateInput, ...],
    ) -> None:
        raw = text(row.values.get(attribute))
        lookup = lookups(field, raw, context_make)
        case = build_case(
            field_name=field,
            source=row.source_id,
            relation=row.relation,
            lookup=lookup,
            context_make=context_make,
            witness=witness,
        )
        memo = (field, tuple(sorted(case.items())))
        if memo not in evaluations:
            evaluations[memo] = evaluate(knowledge.trees[field], case)
        result = evaluations[memo]
        status = result.outcome.status
        counts[field][status] += 1
        if scope == "all" and status not in include:
            return
        proposals.append(
            Proposal(
                source=row.source_id,
                relation=row.relation,
                key=key_of(row),
                attribute=attribute,
                field=field,
                content_hash=row.content_hash,
                raw=raw,
                status=status,
                status_label=STATUS_LABELS[status],
                suggested=result.outcome.value if status == "proposed" else None,
                explanation=result.outcome.explanation,
                observation_origin=f"{ORIGINS[row.source_id]}: {row.relation}.{attribute}",
                competing=competitors(lookup, witness),
                lookup=LookupSummary(
                    state=lookup.state,
                    normalized=lookup.normalized,
                    tokens=lookup.tokens,
                    candidate=lookup.candidate,
                    matched=lookup.matched,
                    residue=lookup.residue,
                    alternatives=lookup.alternatives,
                    score=lookup.score,
                    explanation=lookup.explanation,
                ),
                witness_state=f"{witness.state}: {witness.explanation}",
                witnesses=witness.records,
                plate_link=link,
                plate_evidence=evidence,
                case=case,
                path=result.visits,
                rule_id=result.rule_id,
                rule_label=result.rule_label,
                knowledge_version=knowledge.version,
                knowledge_digest=knowledge.digest,
                dictionary_version=dictionaries.version,
                dictionary_digest=dictionaries.digest,
            )
        )

    anpr_fields = TARGETS[("anpr", "observed_vehicle")]
    rto_fields = TARGETS[("rto", "registration")]
    if scope in ("all", "read"):
        chosen = [o for o in observed if scope == "all" or o.key.get("read_id") == read_id]
        if scope == "read" and not chosen:
            if anpr is None:
                raise TargetNotFound("ANPR no response: the read cannot be previewed")
            raise TargetNotFound("ANPR read has no observed vehicle row")
        for obs in chosen:
            link, rto_row, evidence = links[obs.key.get("read_id")]
            make = usable(lookups("make", text(obs.values.get("make_seen"))))
            for field, attribute in anpr_fields.items():
                if field == "body":
                    witness = Witness(
                        state="not_held", source="rto", explanation="RTO holds no body attribute"
                    )
                elif rto_row is None:
                    witness = Witness(
                        state=LINK_TO_WITNESS[link.state],
                        source="rto",
                        explanation=link.explanation,
                    )
                else:
                    witness = witness_from(
                        [(rto_row, rto_fields[field], link)], field, "rto", lookups
                    )
                emit(obs, field, attribute, witness, make, link, evidence)
    if scope in ("all", "registration"):
        wanted = comparison(registration_mark or "")
        registrations = [
            r
            for r in (rto.records if rto else ())
            if r.relation == "registration"
            and (scope == "all" or comparison(str(r.values.get("registration_mark", ""))) == wanted)
        ]
        if scope == "registration" and not registrations:
            if rto is None:
                raise TargetNotFound("RTO no response: the registration cannot be previewed")
            raise TargetNotFound("RTO registration not found")
        for reg in registrations:
            joined = reverse.get(repr(sorted(reg.key.items())), [])
            make = usable(lookups("make", text(reg.values.get("make"))))
            for field, attribute in rto_fields.items():
                if anpr is None or not anpr.complete:
                    witness = Witness(
                        state="unavailable",
                        source="anpr",
                        explanation="ANPR projection incomplete" if anpr else "ANPR did not answer",
                    )
                else:
                    witness = witness_from(
                        [(obs, anpr_fields[field], link) for obs, link in joined],
                        field,
                        "anpr",
                        lookups,
                    )
                emit(reg, field, attribute, witness, make, None, ())

    listed = proposals
    listed.sort(
        key=lambda p: (
            ORDER[p.status],
            p.source,
            p.relation,
            repr(sorted(p.key.items())),
            p.field,
        )
    )
    states = tuple(source_state(s, reports.get(s)) for s in ("anpr", "rto"))
    complete = all(s.state in ("answered", "empty") for s in states)
    anomalies = sum(
        counts[f][s] for f in counts for s in ("proposed", "conflict", "unresolved", "unverified")
    )
    down = [s.source_id.upper() for s in states if s.state == "no-response"]
    capped = [s.source_id.upper() for s in states if s.state == "incomplete"]
    message = (
        f"Results incomplete: {', '.join(down)} no response; witnesses from it are unavailable"
        if down
        else f"Results incomplete: {', '.join(capped)} row cap exceeded"
        if capped
        else f"{anomalies} field value(s) need attention"
        if anomalies
        else "No anomalies in the previewed records"
    )
    return Preview(
        scope=scope,
        read_id=read_id if scope == "read" else None,
        registration_mark=registration_mark if scope == "registration" else None,
        complete=complete,
        message=message,
        sources=states,
        knowledge_version=knowledge.version,
        knowledge_digest=knowledge.digest,
        dictionary_version=dictionaries.version,
        dictionary_digest=dictionaries.digest,
        draft_id=draft_id,
        counts=counts,
        proposals=tuple(listed[:limit]),
        listed=len(listed),
        truncated=len(listed) > limit,
        elapsed_ms=(time.perf_counter() - started) * 1000,
    )

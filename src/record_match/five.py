"""Two-direction native matching. Approximate links never establish an identity."""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, replace

from common.records import (
    ContextComponent,
    ContextValue,
    InputGroup,
    NativeRecord,
    ProjectionSnapshot,
    QueryContext,
    QueryInput,
    QueryMatch,
    RecordEvidence,
    RecordGroup,
    RecordSet,
    SourceRetrievalTrace,
    VehicleCandidate,
    content_hash,
)
from record_match.blocking import CandidateTrace, EditIndex, union_candidates
from record_match.rank import comparison, plate_of
from record_match.scoring import Config, Scorer

FIELDS = ("make", "model", "colour", "body", "jurisdiction")
PLATES = {
    ("rto", "registration"): "registration_mark",
    ("rto", "fitness"): "registration_mark",
    ("rto", "hypothecation"): "registration_mark",
    ("anpr", "plate_reads"): "plate_text",
    ("insurance", "policy"): "vehicle_regn",
    ("theft", "theft_report"): "veh_reg_num",
    ("theft", "scrappage"): "veh_reg_num",
    ("morth", "challan"): "vehicle_id",
    ("morth", "enforcement_case"): "vehicle_id",
}


def context_value(row: NativeRecord, attribute: str) -> ContextValue | None:
    raw = row.values.get(attribute)
    if raw is None or not str(raw).strip():
        return None
    return ContextValue(
        raw=str(raw),
        comparison=" ".join(str(raw).upper().split()),
        origin="native observed context",
        record=row,
        source_attribute=attribute,
    )


def project(snapshot: ProjectionSnapshot) -> tuple[RecordEvidence, ...]:
    observed = {
        r.key.get("read_id"): r for r in snapshot.records if r.relation == "observed_vehicle"
    }
    cameras = {r.key.get("camera_id"): r for r in snapshot.records if r.relation == "cameras"}
    policies = {r.key.get("policy_no"): r for r in snapshot.records if r.relation == "policy"}
    result = []
    for row in snapshot.records:
        attribute = PLATES.get((row.source_id, row.relation))
        support: list[NativeRecord] = []
        if row.source_id == "insurance" and row.relation == "claim":
            policy = policies.get(row.values.get("policy_no"))
            if policy is None or not policy.values.get("vehicle_regn"):
                continue
            support.append(policy)
            plate = plate_of(policy, snapshot, "vehicle_regn").model_copy(
                update={
                    "record": row,
                    "source_attribute": "policy.vehicle_regn",
                    "mapping_rule_id": "PB-PLATE-insurance-claim-1",
                    "transform_chain": (
                        "claim.policy_no → policy.policy_no (native FK)",
                        "uppercase",
                        "retain ASCII alphanumeric",
                    ),
                }
            )
        elif attribute and row.values.get(attribute) is not None:
            plate = plate_of(row, snapshot, attribute)
        else:
            continue
        if not plate.comparison:
            continue
        context: dict[str, ContextValue] = {}
        if row.source_id == "rto" and row.relation == "registration":
            for field, attr in zip(
                FIELDS, ("make", "model", "colour", "vehicle_class", "rto_code"), strict=True
            ):
                value = context_value(row, attr)
                if value:
                    context[field] = value
        if row.source_id == "anpr":
            obs = observed.get(row.key.get("read_id"))
            if obs:
                support.append(obs)
                for field, attr in zip(
                    FIELDS[:4], ("make_seen", "model_seen", "colour_seen", "body_type"), strict=True
                ):
                    value = context_value(obs, attr)
                    if value:
                        context[field] = value
            camera = cameras.get(row.values.get("camera_id"))
            if camera:
                support.append(camera)
                # Location jurisdiction is not a registration jurisdiction. Keep as
                # native support, never infer a corroborating plate prefix from it.
        result.append(RecordEvidence(plate=plate, support=tuple(support), context=context))
    return tuple(result)


def input_groups(inputs: tuple[QueryInput, ...]) -> tuple[InputGroup, ...]:
    grouped: dict[str, list[QueryInput]] = {}
    for item in inputs:
        grouped.setdefault(item.text, []).append(item)
    return tuple(
        InputGroup(
            text=text,
            comparison=comparison(text),
            count=len(items),
            total=len(inputs),
            inputs=tuple(items),
        )
        for text, items in grouped.items()
    )


@dataclass(frozen=True)
class Ranked:
    candidates: tuple[VehicleCandidate, ...]
    records: tuple[RecordEvidence, ...]
    record_sets: tuple[RecordSet, ...]
    input_groups: tuple[InputGroup, ...]
    retrieval: tuple[SourceRetrievalTrace, ...]
    scoring: dict[str, str]


class Lookup:
    def __init__(
        self,
        snapshot: ProjectionSnapshot,
        pool: tuple[RecordEvidence, ...],
        scorer: Scorer,
        exhaustive: bool,
        projection_ms: float = 0,
    ):
        self.snapshot, self.scorer = snapshot, scorer
        self.projection_ms = projection_ms
        self.by_value: dict[str, list[int]] = defaultdict(list)
        for i, evidence in enumerate(pool):
            if evidence.plate.record.source_id == snapshot.source_id:
                self.by_value[evidence.plate.comparison].append(i)
        self.values = tuple(sorted(self.by_value))
        self.index = (
            EditIndex(self.values, fold_pairs=scorer.measure_config.ocr_pairs)
            if scorer.proven_weighted and not exhaustive
            else None
        )
        self.queries: list[CandidateTrace] = []
        self.cache: dict[str, tuple[RecordGroup, ...]] = {}
        self.exhaustive = exhaustive

    def find(self, value: str) -> tuple[RecordGroup, ...]:
        if value in self.cache:
            return self.cache[value]
        bounded = self.index.candidates(value, self.scorer.limit) if self.index else None
        union = union_candidates((bounded,), len(self.values))
        started = time.perf_counter()
        result = []
        for i in sorted(union.ids):
            spelling = self.values[i]
            score = self.scorer.eligible(value, spelling, exhaustive=self.exhaustive)
            if score is not None:
                result.append(
                    RecordGroup(
                        comparison=spelling,
                        distance=score.distance,
                        similarity=score.similarity,
                        scores=score.components,
                        record_ids=tuple(self.by_value[spelling]),
                    )
                )
        self.queries.append(
            replace(
                bounded.trace if bounded else union.trace,
                verified=len(union.ids),
                verification_ms=(time.perf_counter() - started) * 1000,
            )
        )
        self.cache[value] = tuple(result)
        return self.cache[value]

    def report(self) -> SourceRetrievalTrace:
        return SourceRetrievalTrace(
            source_id=self.snapshot.source_id,
            relation="combined native plates",
            source_rows=self.snapshot.rows_returned,
            indexed_records=sum(map(len, self.by_value.values())),
            indexed_values=len(self.values),
            projection_ms=self.projection_ms,
            index_ms=self.index.index_ms if self.index else 0,
            config_version=str(self.scorer.config["version"]),
            config_digest=str(self.scorer.config["digest"]),
            possible_pairs=sum(q.universe for q in self.queries),
            candidate_pairs=sum(q.candidates for q in self.queries),
            verified_pairs=sum(q.verified for q in self.queries),
            matched_records=sum(
                len(g.record_ids) for groups in self.cache.values() for g in groups
            ),
            verification_ms=sum(q.verification_ms for q in self.queries),
            fallback_queries=sum(q.fallback_reason is not None for q in self.queries),
            fallback_pairs=sum(q.fallback_candidates for q in self.queries),
            fallback_reasons=tuple(
                sorted({q.fallback_reason for q in self.queries if q.fallback_reason})
            ),
            queries=tuple(self.queries),
        )


def rank_all(
    inputs: tuple[QueryInput, ...],
    snapshots: tuple[ProjectionSnapshot, ...],
    config: Config,
    *,
    context: QueryContext | None = None,
    reverse: bool = False,
    exhaustive: bool = False,
) -> Ranked:
    context = context or QueryContext()
    projected: list[RecordEvidence] = []
    projection_times = []
    for snapshot in snapshots:
        started = time.perf_counter()
        projected.extend(project(snapshot))
        projection_times.append((time.perf_counter() - started) * 1000)
    records = tuple(projected)
    groups = input_groups(inputs)
    # One verification per comparison string. Keep all raw variants in InputGroup.
    queries = {g.comparison: g.inputs[0] for g in groups}
    supplied: dict[str, ContextValue] = {}
    if context.read_id is not None:
        read = next(
            (
                r
                for r in records
                if r.plate.record.source_id == "anpr"
                and r.plate.record.key.get("read_id") == context.read_id
            ),
            None,
        )
        if read is not None:
            supplied.update(read.context)
    for field in FIELDS:
        raw = getattr(context, field)
        if raw and raw.strip():
            supplied[field] = ContextValue(
                raw=raw,
                comparison=" ".join(raw.upper().split()),
                origin="operator supplied observation (unverified)",
                source_attribute=field,
                mapping_rule_id="PB-OPERATOR-CONTEXT-1",
            )
    # Reverse defaults to the selected registration's independently stored context.
    if reverse and not supplied:
        selected = next(
            (
                r
                for r in records
                if r.plate.record.source_id == "rto"
                and r.plate.record.relation == "registration"
                and r.plate.comparison in queries
            ),
            None,
        )
        if selected:
            supplied.update(selected.context)
    words = tuple(v.comparison for r in records for v in r.context.values())
    scorer = Scorer(config, tuple(r.plate.comparison for r in records), words)
    lookups = tuple(
        Lookup(snapshot, records, scorer, exhaustive, projection_ms=ms)
        for snapshot, ms in zip(snapshots, projection_times, strict=True)
    )
    direct: dict[int, list[tuple[QueryInput, RecordGroup]]] = defaultdict(list)
    for query, item in queries.items():
        for lookup in lookups:
            for group in lookup.find(query):
                for i in group.record_ids:
                    direct[i].append((item, group))
    established = {
        r.plate.comparison
        for r in records
        if r.plate.record.source_id == "rto" and r.plate.record.relation == "registration"
    }
    sets: list[RecordSet] = []
    set_ids: dict[str, int] = {}

    def record_set(value: str) -> int:
        if value not in set_ids:
            # Scores are identical for many native strings; publish each score bin
            # once. Native spellings remain in the referenced record pool.
            bins: dict[str, list[RecordGroup]] = defaultdict(list)
            for lookup in lookups:
                for g in lookup.find(value):
                    bins[content_hash((g.distance, g.similarity, g.scores))].append(g)
            held = tuple(
                group[0].model_copy(
                    update={
                        "comparison": "native plate in record_pool",
                        "record_ids": tuple(i for g in group for i in g.record_ids),
                    }
                )
                for group in bins.values()
            )
            counts: dict[str, int] = defaultdict(int)
            for g in held:
                for i in g.record_ids:
                    counts[records[i].plate.record.source_id] += 1
            set_ids[value] = len(sets)
            sets.append(
                RecordSet(
                    query_comparison=value,
                    groups=held,
                    source_counts=dict(counts),
                    total=sum(counts.values()),
                )
            )
        return set_ids[value]

    def components(right: dict[str, ContextValue]) -> tuple[ContextComponent, ...]:
        result = []
        for field in FIELDS:
            left_value, right_value = supplied.get(field), right.get(field)
            weight = float(config.get("weight_" + field, 0.05))
            same = bool(
                left_value
                and right_value
                and left_value.record is not None
                and left_value.record == right_value.record
            )
            score = (
                scorer.score(left_value.comparison, right_value.comparison, context=True)
                if left_value and right_value and not same
                else None
            )
            result.append(
                ContextComponent(
                    field=field,
                    left=left_value,
                    right=right_value,
                    score=score.similarity if score else None,
                    measures=score.components if score else {},
                    weight=weight,
                    state=(
                        "self"
                        if same
                        else "missing"
                        if score is None
                        else "agreement"
                        if score.similarity >= float(config.get("context_agreement", 0.75))
                        else "conflict"
                    ),
                    explanation=(
                        "Same native context cannot corroborate itself"
                        if same
                        else "Missing independently observed field; no agreement"
                        if score is None
                        else "Hand-weighted string measures; no dictionary or "
                        "inferred plate jurisdiction"
                    ),
                )
            )
        return tuple(result)

    candidates = []
    version = str(config["version"]) + ":" + str(config["digest"])
    for i, matches in direct.items():
        evidence = records[i]
        plate = evidence.plate
        vehicle = plate.record.source_id == "rto" and plate.record.relation == "registration"
        # Exact declared plate associations may be grouped; approximate spellings
        # stay unresolved, even when an RTO vehicle is one of their alternatives.
        if not reverse and not vehicle and plate.comparison in established:
            continue
        item, best = min(matches, key=lambda pair: (-pair[1].similarity, pair[0].text))
        comp = components(evidence.context)
        rank_score = float(config.get("weight_plate", 0.75)) * best.similarity + sum(
            c.weight * float(c.score) for c in comp if c.score is not None
        )
        candidates.append(
            VehicleCandidate(
                plate=plate,
                record_id=i,
                identity_kind="record" if reverse else "vehicle" if vehicle else "unresolved",
                record_set=record_set(plate.comparison) if vehicle and not reverse else None,
                rank_score=rank_score,
                distance=best.distance,
                similarity=best.similarity,
                plate_scores=best.scores,
                query_matches=tuple(
                    QueryMatch(input=q, distance=g.distance, similarity=g.similarity)
                    for q, g in matches
                ),
                context_evidence=comp,
                context_missing=tuple(c.field for c in comp if c.score is None),
                context_agreements=tuple(c.field for c in comp if c.state == "agreement"),
                context_conflicts=tuple(c.field for c in comp if c.state == "conflict"),
                config_version=version,
                retrieval_channel="folded q-gram index + exact verification"
                if scorer.proven_weighted and not exhaustive
                else "exhaustive snapshot",
            )
        )
    # Forward: registered vehicles form the first group, unresolved native records the
    # second (SETU-0068). An unresolved read identical to the query keeps its higher
    # rank score as evidence, but it is not a vehicle and must not head the list.
    candidates.sort(
        key=lambda c: (
            c.identity_kind == "unresolved",
            -c.rank_score,
            -c.similarity,
            c.plate.comparison,
            c.plate.record.source_id,
            c.plate.record.relation,
            str(sorted(c.plate.record.key.items())),
        )
    )
    # Only records referenced by results cross the wire. Remap compact IDs once.
    used = {c.record_id for c in candidates if c.record_id is not None}
    used.update(i for record_set in sets for g in record_set.groups for i in g.record_ids)
    remap = {old: new for new, old in enumerate(sorted(used))}
    pool = tuple(records[old] for old in sorted(used))
    candidates = [
        c.model_copy(update={"record_id": remap[c.record_id]})
        for c in candidates
        if c.record_id is not None
    ]
    sets = [
        s.model_copy(
            update={
                "groups": tuple(
                    g.model_copy(update={"record_ids": tuple(remap[i] for i in g.record_ids)})
                    for g in s.groups
                )
            }
        )
        for s in sets
    ]
    return Ranked(
        tuple(candidates),
        pool,
        tuple(sets),
        groups,
        tuple(lookup.report() for lookup in lookups),
        {
            "measure_version": scorer.measure_config.version,
            "measure_digest": scorer.measure_config.digest,
            "plate_corpus_digest": scorer.plate_corpus.digest if scorer.plate_corpus else "absent",
            "context_corpus_digest": scorer.word_corpus.digest if scorer.word_corpus else "absent",
            "corpus_coverage": "partial"
            if any(not s.complete for s in snapshots) or len(snapshots) != 5
            else "complete",
        },
    )

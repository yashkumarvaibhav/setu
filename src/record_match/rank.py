"""Request-local lossless retrieval; a score offers evidence, never an identity decision."""

from __future__ import annotations

import time
import tomllib
from dataclasses import replace
from math import floor, inf, nextafter
from pathlib import Path

from common.records import (
    AnprMatch,
    NativeRecord,
    PlateEvidence,
    ProjectionSnapshot,
    QueryInput,
    QueryMatch,
    SourceRetrievalTrace,
    VehicleCandidate,
    content_hash,
)
from mediator.resolve import OCR_SUBSTITUTIONS, confusion_distance
from record_match.blocking import CandidateTrace, EditIndex, union_candidates
from record_match.bounded import bounded_edit_tenths


def comparison(raw: str) -> str:
    return "".join(c for c in raw.upper() if c.isascii() and c.isalnum())


def load_config(root: Path) -> dict[str, str | int | float]:
    raw = tomllib.loads((root / "config/record-matcher.toml").read_text())
    config: dict[str, str | int | float] = dict(raw)
    # This baseline reuses Part A's exact implementation; refuse a misleading config.
    if config["edit_cost"] != 1.0 or config["ocr_substitution_cost"] != 0.3:
        raise ValueError("legacy weighted-distance costs must match the published baseline")
    config["digest"] = content_hash(raw)
    return config


def plate_of(row: NativeRecord, snapshot: ProjectionSnapshot, attribute: str) -> PlateEvidence:
    raw = str(row.values[attribute])
    return PlateEvidence(
        record=row,
        raw=raw,
        comparison=comparison(raw),
        source_attribute=attribute,
        mapping_rule_id=f"PB-PLATE-{row.source_id}-1",
        origin="native registry value" if row.source_id == "rto" else "ANPR read",
        retrieved_at=snapshot.observed_at,
        snapshot_digest=snapshot.digest,
        source_complete=snapshot.complete,
    )


def rank_vehicles(
    query: str,
    rto: ProjectionSnapshot,
    anpr: ProjectionSnapshot,
    config: dict[str, str | int | float],
    *,
    inputs: tuple[QueryInput, ...] = (),
    exhaustive: bool = False,
    trace: list[SourceRetrievalTrace] | None = None,
) -> tuple[VehicleCandidate, ...]:
    started = time.perf_counter()
    queries = inputs or (QueryInput(text=query),)
    limit = float(config["max_distance"])
    version = str(config["version"]) + ":" + str(config["digest"])
    reads = [plate_of(r, anpr, "plate_text") for r in anpr.records if r.relation == "plate_reads"]
    contexts: dict[int | str | float | bool | None, list[NativeRecord]] = {}
    cameras = {r.key.get("camera_id"): r for r in anpr.records if r.relation == "cameras"}
    for row in anpr.records:
        if row.relation == "observed_vehicle":
            contexts.setdefault(row.key.get("read_id"), []).append(row)
    anpr_projection_ms = (time.perf_counter() - started) * 1000
    started = time.perf_counter()
    registrations = [
        plate_of(r, rto, "registration_mark") for r in rto.records if r.relation == "registration"
    ]
    rto_projection_ms = (time.perf_counter() - started) * 1000
    pairs = tuple(a + b for a, b in sorted(OCR_SUBSTITUTIONS.items()) if a < b)
    # The runtime still uses the published provisional cost-0.3 scorer. No config
    # change can silently select an unproved fold or alter Part A's schema matcher.
    if float(config["edit_cost"]) != 1 or float(config["ocr_substitution_cost"]) != 0.3:
        raise ValueError("legacy weighted-distance costs must match the published baseline")

    distances: dict[tuple[str, str], float] = {}

    def distance(left: str, right: str) -> float:
        key = (right, left) if not exhaustive and right < left else (left, right)
        if key not in distances:
            if exhaustive:
                distances[key] = confusion_distance(left, right)
            else:
                bounded = bounded_edit_tenths(
                    left,
                    right,
                    floor(nextafter(limit * 10, inf)),
                    OCR_SUBSTITUTIONS,
                )
                distances[key] = bounded / 10 if bounded is not None else limit + 1
        return distances[key]

    class Lookup:
        def __init__(
            self, plates: list[PlateEvidence], snapshot: ProjectionSnapshot, relation: str
        ) -> None:
            self.plates = plates
            self.snapshot = snapshot
            self.relation = relation
            self.by_value: dict[str, list[int]] = {}
            for i, plate in enumerate(plates):
                if plate.comparison:
                    self.by_value.setdefault(plate.comparison, []).append(i)
            self.values = tuple(self.by_value)
            self.index = None if exhaustive else EditIndex(self.values, fold_pairs=pairs)
            self.queries: list[CandidateTrace] = []
            self.matches = 0

        def find(self, value: str) -> list[tuple[int, float, str]]:
            bounded = self.index.candidates(value, limit) if self.index else None
            # All future unproved eligibility arms must contribute None here.
            candidates = union_candidates((bounded,), len(self.values))
            started = time.perf_counter()
            result = []
            for i in sorted(candidates.ids):
                spelling = self.values[i]
                score = distance(value, spelling)
                if score <= limit:
                    channel = (
                        "exhaustive snapshot"
                        if exhaustive
                        else "folded q-gram index + exact weighted verification"
                    )
                    for native in self.by_value[spelling]:
                        result.append((native, score, channel))
            original = bounded.trace if bounded else candidates.trace
            self.queries.append(
                replace(
                    original,
                    stages=original.stages + (candidates.trace.stages if bounded else ()),
                    verified=len(candidates.ids),
                    verification_ms=(time.perf_counter() - started) * 1000,
                )
            )
            self.matches += len(result)
            return result

        def report(self) -> SourceRetrievalTrace:
            return SourceRetrievalTrace(
                source_id=self.snapshot.source_id,
                relation=self.relation,
                source_rows=self.snapshot.rows_returned,
                indexed_records=len(self.plates),
                indexed_values=len(self.values),
                projection_ms=(
                    rto_projection_ms if self.relation == "registration" else anpr_projection_ms
                ),
                index_ms=self.index.index_ms if self.index else 0,
                config_version=version,
                config_digest=str(config["digest"]),
                possible_pairs=sum(q.universe for q in self.queries),
                candidate_pairs=sum(q.candidates for q in self.queries),
                verified_pairs=sum(q.verified for q in self.queries),
                matched_records=self.matches,
                verification_ms=sum(q.verification_ms for q in self.queries),
                fallback_queries=sum(q.fallback_reason is not None for q in self.queries),
                fallback_pairs=sum(q.fallback_candidates for q in self.queries),
                fallback_reasons=tuple(
                    sorted({q.fallback_reason for q in self.queries if q.fallback_reason})
                ),
                queries=tuple(self.queries),
            )

    forward = Lookup(registrations, rto, "registration")
    evidence_lookup = Lookup(reads, anpr, "plate_reads")
    # Evidence objects are frozen and request-owned. Reuse the same native read /
    # distance / similarity object across vehicles, retaining every occurrence.
    evidence_cache: dict[tuple[int, float, int, str], AnprMatch] = {}
    candidates: list[VehicleCandidate] = []
    matches: dict[int, list[tuple[QueryInput, float, str]]] = {}
    for item in queries:
        for native, score, channel in forward.find(comparison(item.text)):
            matches.setdefault(native, []).append((item, score, channel))
    for registration, query_matches in matches.items():
        best, score, retrieval_channel = min(query_matches, key=lambda m: (m[1], m[0].text))
        observed = comparison(best.text)
        plate = registrations[registration]
        evidence = []
        for native, score_read, read_channel in evidence_lookup.find(plate.comparison):
            read = reads[native]
            normalizer = max(len(plate.comparison), len(read.comparison))
            cache_key = (native, score_read, normalizer, read_channel)
            if cache_key not in evidence_cache:
                context = list(contexts.get(read.record.key.get("read_id"), []))
                camera = cameras.get(read.record.values.get("camera_id"))
                if camera is not None:
                    context.append(camera)
                evidence_cache[cache_key] = AnprMatch(
                    plate=read,
                    distance=score_read,
                    similarity=1 - score_read / normalizer,
                    retrieval_channel=read_channel,
                    config_version=version,
                    context=tuple(context),
                )
            evidence.append(evidence_cache[cache_key])
        evidence.sort(key=lambda e: (e.distance, str(e.plate.record.key)))
        candidates.append(
            VehicleCandidate(
                plate=plate,
                query_matches=tuple(
                    QueryMatch(
                        input=item,
                        distance=d,
                        similarity=1 - d / max(len(comparison(item.text)), len(plate.comparison)),
                    )
                    for item, d, _ in query_matches
                ),
                distance=score,
                similarity=1 - score / max(len(observed), len(plate.comparison)),
                config_version=version,
                retrieval_channel=retrieval_channel,
                anpr=tuple(evidence),
            )
        )
    if trace is not None:
        trace.extend((forward.report(), evidence_lookup.report()))
    candidates.sort(key=lambda c: (c.distance, c.plate.comparison, str(c.plate.record.key)))
    return tuple(candidates)

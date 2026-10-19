"""Part B native evidence and bounded snapshots (B§2.3, B§5). No database access."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Literal

from pydantic import Field

from common.model import ContractModel
from common.query import Cell
from ocr.models import Hypothesis
from record_match.blocking import CandidateTrace

SOURCE_ROW_CAP = 10_000


def content_hash(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()


class NativeRecord(ContractModel):
    source_id: str
    relation: str
    key: dict[str, Cell]
    values: dict[str, Cell]
    content_hash: str
    mapping_rule_id: str = "PB-NATIVE-1"
    transform_chain: tuple[str, ...] = ("identity (native projection)",)


class ProjectionSnapshot(ContractModel):
    source_id: str
    projection_version: str = "part-b-1"
    observed_at: datetime
    digest: str
    complete: bool
    reason: Literal["row_cap"] | None = None
    cap: int = SOURCE_ROW_CAP
    rows_returned: int
    records: tuple[NativeRecord, ...]


def make_snapshot(
    source: str,
    rows: list[tuple[str, dict[str, Cell], dict[str, Cell]]],
    *,
    cap: int = SOURCE_ROW_CAP,
) -> ProjectionSnapshot:
    """Caller collects at most cap+1 rows in ONE source-local read transaction."""
    records = tuple(
        NativeRecord(
            source_id=source,
            relation=relation,
            key=key,
            values=values,
            content_hash=content_hash(values),
        )
        for relation, key, values in rows[:cap]
    )
    return ProjectionSnapshot(
        source_id=source,
        observed_at=datetime.now(UTC),
        digest=content_hash([r.model_dump() for r in records]),
        complete=len(rows) <= cap,
        reason="row_cap" if len(rows) > cap else None,
        cap=cap,
        rows_returned=len(records),
        records=records,
    )


class PlateEvidence(ContractModel):
    record: NativeRecord
    raw: str
    comparison: str
    source_attribute: str
    mapping_rule_id: str
    transform_chain: tuple[str, ...] = ("uppercase", "retain ASCII alphanumeric")
    origin: str
    retrieved_at: datetime
    snapshot_digest: str
    source_complete: bool


class AnprMatch(ContractModel):
    plate: PlateEvidence
    distance: float
    similarity: float
    retrieval_channel: str = "exhaustive snapshot"
    config_version: str
    context: tuple[NativeRecord, ...] = ()


class QueryInput(ContractModel):
    text: str = Field(min_length=1, max_length=128)
    origin: Literal["typed", "ocr", "correction"] = "typed"
    hypothesis_id: str | None = None
    region_id: str | None = None
    hypothesis: Hypothesis | None = None
    actor: str | None = None
    at: str | None = None
    reason: str | None = None
    image_origin: dict[str, str | int] = Field(default_factory=dict)


class QueryMatch(ContractModel):
    input: QueryInput
    distance: float | None
    similarity: float


class QueryContext(ContractModel):
    make: str | None = Field(default=None, max_length=128)
    model: str | None = Field(default=None, max_length=128)
    colour: str | None = Field(default=None, max_length=128)
    body: str | None = Field(default=None, max_length=128)
    jurisdiction: str | None = Field(default=None, max_length=128)
    read_id: int | None = Field(default=None, ge=1)


class InputGroup(ContractModel):
    text: str
    comparison: str
    count: int
    total: int
    inputs: tuple[QueryInput, ...]


class ContextValue(ContractModel):
    raw: str
    comparison: str
    origin: str
    source_attribute: str
    record: NativeRecord | None = None
    mapping_rule_id: str = "PB-CONTEXT-1"
    transform_chain: tuple[str, ...] = ("uppercase", "collapse whitespace")


class ContextComponent(ContractModel):
    field: str
    left: ContextValue | None
    right: ContextValue | None
    score: float | None
    measures: dict[str, float | int | None]
    weight: float
    state: Literal["agreement", "conflict", "missing", "self"]
    explanation: str


class RecordEvidence(ContractModel):
    plate: PlateEvidence
    support: tuple[NativeRecord, ...] = ()
    context: dict[str, ContextValue] = Field(default_factory=dict)


class RecordGroup(ContractModel):
    comparison: str
    distance: float | None
    similarity: float
    scores: dict[str, float | int | None]
    record_ids: tuple[int, ...]


class RecordSet(ContractModel):
    query_comparison: str
    groups: tuple[RecordGroup, ...]
    source_counts: dict[str, int]
    total: int


class VehicleCandidate(ContractModel):
    identity_kind: Literal["vehicle", "unresolved", "record"] = "vehicle"
    record_id: int | None = None
    record_set: int | None = None
    rank_score: float = 0
    plate_scores: dict[str, float | int | None] = Field(default_factory=dict)
    context_evidence: tuple[ContextComponent, ...] = ()
    query_matches: tuple[QueryMatch, ...] = ()
    plate: PlateEvidence
    distance: float | None
    similarity: float
    config_version: str
    retrieval_channel: str = "exhaustive snapshot"
    context_missing: tuple[str, ...] = ("make", "model", "colour", "jurisdiction")
    context_agreements: tuple[str, ...] = ()
    context_conflicts: tuple[str, ...] = ()
    anpr: tuple[AnprMatch, ...] = ()


class SnapshotReport(ContractModel):
    source_id: str
    state: Literal["answered", "empty", "incomplete", "no-response"]
    reason: str | None = None
    snapshot: ProjectionSnapshot | None = None
    latency_ms: float


class SourceRetrievalTrace(ContractModel):
    source_id: str
    relation: str
    source_rows: int
    indexed_records: int
    indexed_values: int
    projection_ms: float
    index_ms: float
    config_version: str
    config_digest: str
    possible_pairs: int
    candidate_pairs: int
    verified_pairs: int
    matched_records: int
    verification_ms: float
    fallback_queries: int
    fallback_pairs: int
    fallback_reasons: tuple[str, ...]
    queries: tuple[CandidateTrace, ...]


class VehicleMatches(ContractModel):
    inputs: tuple[QueryInput, ...] = ()
    raw_inputs: tuple[QueryInput, ...] = ()
    query_raw: str
    query_comparison: str
    input_origin: str = "typed"
    query_transform_chain: tuple[str, ...] = ("uppercase", "retain ASCII alphanumeric")
    coverage: tuple[str, ...] = ("rto", "anpr", "insurance", "theft", "morth")
    scoring: dict[str, str] = Field(default_factory=dict)
    direction: Literal["forward", "reverse"] = "forward"
    input_groups: tuple[InputGroup, ...] = ()
    query_context: QueryContext = Field(default_factory=QueryContext)
    record_pool: tuple[RecordEvidence, ...] = ()
    record_sets: tuple[RecordSet, ...] = ()
    records_location: str = (
        "record_pool and its native support; source snapshots carry metadata only"
    )

    complete: bool
    kind: Literal["matches", "no_match", "incomplete"]
    message: str
    config: dict[str, str | int | float]
    candidates: tuple[VehicleCandidate, ...]
    sources: tuple[SnapshotReport, ...]
    elapsed_ms: float
    retrieval: tuple[SourceRetrievalTrace, ...] = ()


class PlateEdit(ContractModel):
    expected_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    plate_text: str = Field(min_length=1, max_length=128)
    actor: str = Field(default="operator", min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=500)
    evidence: str = Field(default="manual existing-read edit", max_length=2000)
    config_version: str = Field(default="manual-1", max_length=128)

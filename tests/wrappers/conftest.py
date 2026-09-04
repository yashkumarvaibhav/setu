"""A fake in-memory source for the framework tests (`SETU-0012` step 6).

Deliberately **not** one of the five real sources. The framework and a wrapper can each
be wrong in ways that look identical from the outside — a missing row is a translator bug
or a serializer bug, and a test against `theft` cannot tell you which. This source holds
three rows in a dict, so anything that fails here is the framework.

It is small but not trivial: it declares one of every attribute type the coercion path
branches on, a nullable column, a foreign key, and an identity column, because those are
the shapes the framework has code for.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from common.descriptor import (
    AttributeDescriptor,
    AttributeReference,
    RelationDescriptor,
    SharedKeyDescriptor,
    SourceDescriptor,
)
from common.health import HealthResponse, RelationRowCount, ServiceStatus
from common.profile import AlphabetComposition, AttributeProfile, SourceProfile
from common.query import (
    CandidateRequest,
    CandidateResponse,
    Cell,
    EqualityPredicate,
    MembershipPredicate,
    QueryRequest,
    QueryResponse,
    RangePredicate,
)
from common.vocabulary import (
    AttributeType,
    DateFormat,
    PlateFormat,
    StorageEngine,
)
from wrappers.source import (
    OperationNotSupported,
    SourceUnavailable,
    UnknownRelation,
)

SOURCE_ID = "fake"
SCHEMA_VERSION = "fake-1"
K_CAP = 3

SIGHTING_ROWS: tuple[dict[str, Cell], ...] = (
    {"tag": "ZZ 0A AA 0001", "camera": "C1", "speed": 41.5, "lane": 1, "flagged": True,
     "seen_on": "2026-09-01", "note": None},
    {"tag": "ZZ 0A AA 0002", "camera": "C1", "speed": 62.0, "lane": 2, "flagged": False,
     "seen_on": "2026-09-05", "note": "clear"},
    {"tag": "ZZ 0A AA 0003", "camera": "C2", "speed": 88.25, "lane": 1, "flagged": True,
     "seen_on": "2026-09-09", "note": None},
)
CAMERA_ROWS: tuple[dict[str, Cell], ...] = (
    {"camera": "C1", "place": "Gate"},
    {"camera": "C2", "place": "Bypass"},
)


def _attr(
    name: str,
    declared: AttributeType,
    *,
    nullable: bool = True,
    key: bool = False,
    references: tuple[str, str] | None = None,
    date_format: DateFormat | None = None,
) -> AttributeDescriptor:
    return AttributeDescriptor(
        name=name,
        declared_type=declared,
        nullable=nullable,
        is_key=key,
        is_foreign_key=references is not None,
        references=(
            None
            if references is None
            else AttributeReference(relation=references[0], attribute=references[1])
        ),
        date_format=date_format,
    )


DESCRIPTOR = SourceDescriptor(
    source_id=SOURCE_ID,
    authority="Framework test double",
    engine=StorageEngine.SQLITE,
    wire_format="JSON",  # type: ignore[arg-type]
    schema_version=SCHEMA_VERSION,
    serves_candidates=True,
    relations=(
        RelationDescriptor(
            name="sighting",
            primary_key=("tag",),
            attributes=(
                _attr("tag", AttributeType.STRING, nullable=False, key=True),
                _attr("camera", AttributeType.STRING, references=("camera", "camera")),
                _attr("speed", AttributeType.FLOAT),
                _attr("lane", AttributeType.INTEGER),
                _attr("flagged", AttributeType.BOOLEAN),
                _attr("seen_on", AttributeType.DATE, date_format=DateFormat.ISO_DATE),
                _attr("note", AttributeType.STRING),
            ),
        ),
        RelationDescriptor(
            name="camera",
            primary_key=("camera",),
            attributes=(
                _attr("camera", AttributeType.STRING, nullable=False, key=True),
                _attr("place", AttributeType.STRING),
            ),
        ),
    ),
    shared_key=SharedKeyDescriptor(
        attribute="tag",
        plate_format=PlateFormat.SPACED_UPPER,
        relations=("sighting",),
    ),
)

ROWS: dict[str, tuple[dict[str, Cell], ...]] = {
    "sighting": SIGHTING_ROWS,
    "camera": CAMERA_ROWS,
}


class FakeSource:
    """Three rows in a dict, behind the `§4.7` protocol."""

    def __init__(
        self,
        *,
        available: bool = True,
        serves_candidates: bool = True,
        row_cap: int | None = None,
        k_cap: int = K_CAP,
    ) -> None:
        self._available = available
        self._serves_candidates = serves_candidates
        self._row_cap = row_cap
        self._k_cap = k_cap

    @property
    def source_id(self) -> str:
        return SOURCE_ID

    def descriptor(self) -> SourceDescriptor:
        return DESCRIPTOR

    def profile(self) -> SourceProfile:
        self._require_store()
        return SourceProfile(
            source_id=SOURCE_ID,
            schema_version=SCHEMA_VERSION,
            generated_at=datetime(2026, 9, 4, tzinfo=UTC),
            attributes=(
                AttributeProfile(
                    relation="sighting",
                    attribute="tag",
                    row_count=len(SIGHTING_ROWS),
                    null_count=0,
                    distinct_count=len(SIGHTING_ROWS),
                    min_value="ZZ 0A AA 0001",
                    max_value="ZZ 0A AA 0003",
                    length_histogram={13: len(SIGHTING_ROWS)},
                    alphabet=AlphabetComposition(
                        digits=0.4, letters_upper=0.4, letters_lower=0.0,
                        whitespace=0.2, other=0.0,
                    ),
                    sample_values=("ZZ 0A AA 0001",),
                ),
            ),
        )

    def query(self, request: QueryRequest) -> QueryResponse:
        self._require_store()
        if request.relation not in ROWS:
            raise UnknownRelation(f"{SOURCE_ID} has no relation {request.relation!r}")
        matched = [row for row in ROWS[request.relation] if self._matches(row, request)]
        returned = matched if self._row_cap is None else matched[: self._row_cap]
        return QueryResponse(
            relation=request.relation,
            rows=tuple(returned),
            matched_row_count=len(matched),
            truncated=len(returned) < len(matched),
        )

    def candidates(self, request: CandidateRequest) -> CandidateResponse:
        self._require_store()
        if not self._serves_candidates:
            raise OperationNotSupported(
                f"{SOURCE_ID} holds no identity column and cannot block on one (D-012)"
            )
        blocked = [
            str(row["tag"])
            for row in SIGHTING_ROWS
            if len(str(row["tag"])) == request.plate_length
            and str(row["tag"]).startswith(request.state_code)
        ]
        return CandidateResponse(
            candidates=tuple(blocked[: self._k_cap]),
            k_cap=self._k_cap,
            truncated=len(blocked) > self._k_cap,
        )

    def health(self) -> HealthResponse:
        return HealthResponse(
            source_id=SOURCE_ID,
            status=ServiceStatus.HEALTHY if self._available else ServiceStatus.DEGRADED,
            engine=StorageEngine.SQLITE,
            database=":memory:",
            schema_version=SCHEMA_VERSION,
            row_counts=(
                RelationRowCount(relation="sighting", row_count=len(SIGHTING_ROWS)),
                RelationRowCount(relation="camera", row_count=len(CAMERA_ROWS)),
            ),
            server_time=datetime(2026, 9, 4, tzinfo=UTC),
            detail="" if self._available else "store unreachable",
        )

    def _require_store(self) -> None:
        if not self._available:
            raise SourceUnavailable(f"{SOURCE_ID}: store unreachable")

    def _matches(self, row: dict[str, Cell], request: QueryRequest) -> bool:
        return all(self._holds(row, predicate) for predicate in request.predicates)

    def _holds(self, row: dict[str, Cell], predicate: Any) -> bool:
        value = row.get(predicate.attribute)
        match predicate:
            case EqualityPredicate(value=wanted):
                return bool(value == wanted)
            case MembershipPredicate(values=wanted):
                return value in wanted
            case RangePredicate(lower=lower, upper=upper):
                if value is None:
                    return False
                if lower is not None:
                    if predicate.include_lower:
                        if value < lower:  # type: ignore[operator]
                            return False
                    elif value <= lower:  # type: ignore[operator]
                        return False
                if upper is not None:
                    if predicate.include_upper:
                        if value > upper:  # type: ignore[operator]
                            return False
                    elif value >= upper:  # type: ignore[operator]
                        return False
                return True
            case _:
                raise AssertionError(f"unhandled predicate {predicate!r}")

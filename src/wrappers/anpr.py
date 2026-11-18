"""The `anpr` wrapper — Roadside Capture Network, SQLite, JSON (`SETU-0013`, `§4.1`).

This module is the **only** thing that opens `anpr`'s database. The mediator holds no
credential for it (`D-009`) and reaches it only through the four `§4.7` operations that
:mod:`wrappers.framework` serves over this class.

Two values here are load-bearing beyond their size.

`plate_format=SPACED_UPPER` is what `§10.2` inverts a canonical predicate through. Set it
wrong and every query against this source pushes down a literal that cannot match, and the
source answers "nothing found" — indistinguishable at the GUI from a vehicle that really
was never seen. A test pins it against the value the loader actually writes.

`date_format` on ``captured_at`` is `ISO_TIMESTAMP_UTC` and is never inferred from the
data (`§11.2`). This source alone carries a timestamp rather than a date, and `Q2` — the
uninsured-sighted-in-a-window query — is a range pushed into this column.

The profile is computed from the live file on every call, not cached and not seeded at
build time. A profile frozen at seed time stops describing the source the moment the
source changes, and nothing downstream can tell that it has.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from common.context import ContextRequest, ContextResponse, ContextSpec, RelationContext
from common.descriptor import (
    AttributeDescriptor,
    AttributeReference,
    RelationDescriptor,
    SharedKeyDescriptor,
    SourceDescriptor,
)
from common.health import HealthResponse, RelationRowCount, ServiceStatus
from common.profile import AttributeProfile, ProfileScalar, SourceProfile
from common.query import CandidateRequest, CandidateResponse, Cell, QueryRequest, QueryResponse
from common.records import SOURCE_ROW_CAP, ProjectionSnapshot, make_snapshot
from common.source_access import ensure_source_key
from common.vocabulary import (
    AttributeType,
    DateFormat,
    PlateFormat,
    StorageEngine,
    WireFormat,
)
from sources.anpr.edit import migrate
from sources.anpr.schema import (
    CAMERAS_COLUMNS,
    OBSERVED_VEHICLE_COLUMNS,
    PLATE_READS_COLUMNS,
    SPEED_VIOLATION_COLUMNS,
    VIOLATION_NOTICE_COLUMNS,
    apply_schema,
)
from sources.anpr.store import connect
from sources.settings import Settings, load_settings

from .context import discover
from .profiling import profile_attribute, source_profile
from .source import OperationNotSupported, SourceUnavailable, UnknownRelation
from .sql import Placeholder, translate

SOURCE_ID = "anpr"
SCHEMA_VERSION = "anpr-3"
WIRE_FORMAT = WireFormat.JSON
ROW_CAP = 5000
"""Ceiling on rows returned in one answer.

`§16.2` — a partial answer that says it is partial is usable. The cap exists because
``plate_reads`` holds thousands of rows and an unrestricted query would otherwise hand the
mediator the whole relation, which is the bulk transfer `§4.7` says the matcher never does.
"""

TEXT = AttributeType.STRING
REAL = AttributeType.FLOAT
INT = AttributeType.INTEGER

RELATION_COLUMNS: dict[str, tuple[str, ...]] = {
    "cameras": CAMERAS_COLUMNS,
    "plate_reads": PLATE_READS_COLUMNS,
    "observed_vehicle": OBSERVED_VEHICLE_COLUMNS,
    "speed_violation": SPEED_VIOLATION_COLUMNS,
    "violation_notice": VIOLATION_NOTICE_COLUMNS,
}

RECORD_RELATIONS: tuple[str, ...] = ("cameras", "observed_vehicle", "plate_reads")
"""The Part A relations record matching and cleansing read. The Part C extension relations
are reached by context discovery, not matched, so they stay out of those snapshots."""

CONTEXT_SPEC: ContextSpec = {
    "cameras": RelationContext(
        label=("camera_id", "location_name", "highway_code"),
        entities={"location_name": "place", "highway_code": "place"},
        seed_terms=("location_name", "highway_code", "jurisdiction"),
        hub=True,
    ),
    "plate_reads": RelationContext(
        label=("read_id", "plate_text", "captured_at"),
        entities={},
        plates=("plate_text",),
    ),
    "observed_vehicle": RelationContext(
        label=("read_id", "colour_seen", "make_seen", "model_seen"),
        entities={"colour_seen": "status", "make_seen": "status"},
    ),
    "speed_violation": RelationContext(
        label=("violation_id", "violation_type", "recorded_kmph", "limit_kmph"),
        entities={"violation_id": "identifier", "violation_type": "status"},
    ),
    "violation_notice": RelationContext(
        label=("notice_id", "delivery_status", "issued_on"),
        entities={"notice_id": "identifier", "delivery_status": "status"},
    ),
}
"""How this source's relations read as context (`common.context.RelationContext`)."""


def _attr(
    name: str,
    declared: AttributeType,
    *,
    nullable: bool = True,
    key: bool = False,
    references: tuple[str, str] | None = None,
    date_format: DateFormat | None = None,
    description: str | None = None,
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
        description=description,
    )


DESCRIPTOR = SourceDescriptor(
    source_id=SOURCE_ID,
    authority="State Traffic Police",
    engine=StorageEngine.SQLITE,
    wire_format=WIRE_FORMAT,
    schema_version=SCHEMA_VERSION,
    serves_candidates=False,
    relations=(
        RelationDescriptor(
            name="cameras",
            primary_key=("camera_id",),
            attributes=(
                _attr("camera_id", TEXT, nullable=False, key=True),
                _attr("location_name", TEXT),
                _attr("latitude", REAL),
                _attr("longitude", REAL),
                _attr("highway_code", TEXT),
                _attr("jurisdiction", TEXT),
            ),
        ),
        RelationDescriptor(
            name="plate_reads",
            primary_key=("read_id",),
            attributes=(
                _attr("read_id", INT, nullable=False, key=True),
                _attr(
                    "plate_text",
                    TEXT,
                    nullable=False,
                    description="What the camera read. A string and a confidence — this "
                    "source holds no authoritative vehicle identity (§4.1).",
                ),
                _attr("ocr_confidence", REAL, nullable=False),
                _attr("camera_id", TEXT, nullable=False, references=("cameras", "camera_id")),
                _attr(
                    "captured_at",
                    TEXT,
                    nullable=False,
                    date_format=DateFormat.ISO_TIMESTAMP_UTC,
                    description="ISO-8601 UTC. The only timestamp among the five sources; "
                    "Q2's window is a range pushed into this column (§10.5).",
                ),
                _attr("lane_no", INT),
                _attr("speed_kmph", REAL),
                _attr(
                    "image_ref",
                    TEXT,
                    description="An opaque blob reference. Never dereferenced (§4.1).",
                ),
            ),
        ),
        RelationDescriptor(
            name="observed_vehicle",
            primary_key=("read_id",),
            attributes=(
                _attr(
                    "read_id",
                    INT,
                    nullable=False,
                    key=True,
                    references=("plate_reads", "read_id"),
                ),
                _attr("body_type", TEXT),
                _attr("colour_seen", TEXT),
                _attr("axle_count", INT),
                _attr("make_seen", TEXT, description="Supplied observation, not image inference."),
                _attr("model_seen", TEXT, description="Supplied observation, not image inference."),
            ),
        ),
        RelationDescriptor(
            name="speed_violation",
            primary_key=("violation_id",),
            description="Part C: a plate read judged against the camera zone's limit.",
            attributes=(
                _attr("violation_id", TEXT, nullable=False, key=True),
                _attr(
                    "read_id",
                    INT,
                    nullable=False,
                    references=("plate_reads", "read_id"),
                ),
                _attr("violation_type", TEXT, nullable=False),
                _attr("limit_kmph", REAL),
                _attr("recorded_kmph", REAL),
                _attr("severity", TEXT),
            ),
        ),
        RelationDescriptor(
            name="violation_notice",
            primary_key=("notice_id",),
            description="Part C: the notice sent for a violation, and whether it arrived.",
            attributes=(
                _attr("notice_id", TEXT, nullable=False, key=True),
                _attr(
                    "violation_id",
                    TEXT,
                    nullable=False,
                    references=("speed_violation", "violation_id"),
                ),
                _attr("issued_on", TEXT, date_format=DateFormat.ISO_DATE),
                _attr("delivery_status", TEXT),
                _attr("remarks", TEXT),
            ),
        ),
    ),
    shared_key=SharedKeyDescriptor(
        attribute="plate_text",
        plate_format=PlateFormat.SPACED_UPPER,
        relations=("plate_reads",),
    ),
)


class AnprSource:
    """`anpr` behind the `§4.7` protocol. Opens one SQLite file and nothing else."""

    def __init__(self, app_root: Path, settings: Settings | None = None) -> None:
        self._app_root = app_root
        self._settings = settings if settings is not None else load_settings(app_root)
        ensure_source_key(app_root, SOURCE_ID)
        if self.database.is_file():
            with closing(connect(self.database)) as conn, conn:
                apply_schema(conn)
            migrate(self.database)
            from sources.anpr.images import initialize_images

            initialize_images(self.database)

    @property
    def source_id(self) -> str:
        return SOURCE_ID

    @property
    def database(self) -> Path:
        return self._settings.anpr_file(self._app_root)

    def descriptor(self) -> SourceDescriptor:
        return DESCRIPTOR

    def profile(self) -> SourceProfile:
        profiles: list[AttributeProfile] = []
        with self._open() as conn:
            for relation in DESCRIPTOR.relations:
                columns = RELATION_COLUMNS[relation.name]
                rows = conn.execute(
                    f"SELECT {', '.join(columns)} FROM {relation.name}"
                ).fetchall()
                for index, column in enumerate(columns):
                    values: list[ProfileScalar | None] = [row[index] for row in rows]
                    profiles.append(profile_attribute(relation.name, column, values))
        return source_profile(
            SOURCE_ID, SCHEMA_VERSION, datetime.now(UTC), profiles
        )

    def query(self, request: QueryRequest) -> QueryResponse:
        columns = RELATION_COLUMNS.get(request.relation)
        if columns is None:
            raise UnknownRelation(f"{SOURCE_ID} has no relation {request.relation!r}")
        clause = translate(request, Placeholder.QMARK)
        with self._open() as conn:
            count_sql = f"SELECT COUNT(*) FROM {request.relation}"
            if clause.where:
                count_sql += f" WHERE {clause.where}"
            matched = int(conn.execute(count_sql, clause.params).fetchone()[0])
            statement = clause.statement(request.relation, columns)
            # One more than the cap, so truncation is detected rather than assumed from
            # a full page — a relation holding exactly ROW_CAP rows is not truncated.
            page = conn.execute(
                f"{statement} LIMIT {ROW_CAP + 1}", clause.params
            ).fetchall()
        returned = page[:ROW_CAP]
        rows: tuple[dict[str, Cell], ...] = tuple(
            {column: row[index] for index, column in enumerate(columns)} for row in returned
        )
        return QueryResponse(
            relation=request.relation,
            rows=rows,
            matched_row_count=matched,
            truncated=len(returned) < matched,
        )

    def records(self, *, cap: int = SOURCE_ROW_CAP) -> ProjectionSnapshot:
        rows: list[tuple[str, dict[str, Cell], dict[str, Cell]]] = []
        with closing(self._open()) as conn, conn:
            conn.execute("BEGIN")
            for relation in RECORD_RELATIONS:
                columns = RELATION_COLUMNS[relation]
                key = "camera_id" if relation == "cameras" else "read_id"
                page = conn.execute(
                    f"SELECT {', '.join(columns)} FROM {relation} ORDER BY {key} LIMIT ?",
                    (cap + 1 - len(rows),),
                ).fetchall()
                rows.extend((relation, {key: row[key]}, dict(row)) for row in page)
                if len(rows) > cap:
                    break
        return make_snapshot(SOURCE_ID, rows, cap=cap)

    def context(self, request: ContextRequest) -> ContextResponse:
        """Part C: this database's own PK/FK neighbourhood of the query (`wrappers.context`)."""
        return discover(self, CONTEXT_SPEC, request)

    def candidates(self, request: CandidateRequest) -> CandidateResponse:
        """`anpr` holds no authoritative identity, so it cannot block on one (`D-012`).

        `§12.1` resolves a damaged plate against `rto` alone, precisely because what this
        source holds is the damaged string itself. Answering "no candidates" here would
        be a source that cannot be asked reporting that there are none (`§14.2`).
        """
        raise OperationNotSupported(
            f"{SOURCE_ID} holds no authoritative identity column — §12.1 blocks against "
            f"rto, and this source is where the damaged plate came from (D-012)"
        )

    def health(self) -> HealthResponse:
        try:
            with self._open() as conn:
                counts = tuple(
                    RelationRowCount(
                        relation=name,
                        row_count=int(conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]),
                    )
                    for name in RELATION_COLUMNS
                )
        except SourceUnavailable as exc:
            return HealthResponse(
                source_id=SOURCE_ID,
                status=ServiceStatus.DEGRADED,
                engine=StorageEngine.SQLITE,
                database=str(self.database),
                schema_version=SCHEMA_VERSION,
                server_time=datetime.now(UTC),
                detail=str(exc),
            )
        return HealthResponse(
            source_id=SOURCE_ID,
            status=ServiceStatus.HEALTHY,
            engine=StorageEngine.SQLITE,
            database=str(self.database),
            schema_version=SCHEMA_VERSION,
            row_counts=counts,
            server_time=datetime.now(UTC),
        )

    def _open(self) -> sqlite3.Connection:
        path = self.database
        if not path.is_file():
            raise SourceUnavailable(f"{SOURCE_ID}: no database at {path} — run: bin/setu seed")
        try:
            return connect(path)
        except sqlite3.Error as exc:
            raise SourceUnavailable(f"{SOURCE_ID}: {exc}") from exc

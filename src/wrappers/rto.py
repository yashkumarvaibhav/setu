"""The `rto` wrapper — Regional Transport Office, PostgreSQL, JSON (`SETU-0015`, `§4.3`).

The only module that opens `rto`'s database. The mediator holds no credential for it
(`D-009`) and reaches it through the `§4.7` operations alone.

This source carries three things none of the other four do.

It is the **identity anchor**: the only source that can say what a vehicle *is*, and
therefore the only one that serves `GET /candidates` (`D-012`). `§12.1` stage 1 blocks a
damaged plate against this registry alone, and only a `RESOLVED` identity fans out to the
other four. A wrapper that answered `NOT_SUPPORTED` here would make two-stage resolution
impossible.

It is the only **multi-relation** source, so its descriptor carries real foreign keys and
`Ssim` (`C§4.7`) has a tree to traverse rather than a single flat table.

And `registered_on` is a genuine `DATE` — the only typed date in the federation (`H3`).
The descriptor says `ISO_DATE` because the column is a `DATE`, not because anything
inspected a value; `§11.2` reads the format from here and never infers it.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import psycopg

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
from sources.rto.schema import (
    FITNESS_COLUMNS,
    HYPOTHECATION_COLUMNS,
    OWNER_COLUMNS,
    OWNERSHIP_TRANSFER_COLUMNS,
    REGISTRATION_COLUMNS,
    apply_schema,
)
from sources.rto.store import connect
from sources.settings import Settings, load_settings

from .context import discover
from .profiling import profile_attribute, source_profile
from .source import SourceUnavailable, UnknownRelation
from .sql import Placeholder, identifier, translate

SOURCE_ID = "rto"
SCHEMA_VERSION = "rto-3"
WIRE_FORMAT = WireFormat.JSON
ROW_CAP = 5000

K_CAP = 600
"""`/candidates` cap (`D-012`, `D-025`).

Above `§6.1`'s 500-vehicle universe on purpose. The block is (canonical length, state
code), and `§6.4` draws every plate from one reserved state, so it selects nearly the
whole registry rather than a handful. A small cap would truncate on every request, and
`§12.1` treats a truncated set as `AMBIGUOUS` — so every OCR-damaged plate would resolve
to `AMBIGUOUS` and the `H12` demo would never fire, looking like a resolver bug.

This cap and `§6.1`'s scale are coupled. A test pins that: grow the registry past this
and identity resolution stops working.
"""

TEXT = AttributeType.STRING
INT = AttributeType.INTEGER
DATE = AttributeType.DATE
BOOL = AttributeType.BOOLEAN

RELATION_COLUMNS: dict[str, tuple[str, ...]] = {
    "owner": OWNER_COLUMNS,
    "registration": REGISTRATION_COLUMNS,
    "fitness": FITNESS_COLUMNS,
    "hypothecation": HYPOTHECATION_COLUMNS,
    "ownership_transfer": OWNERSHIP_TRANSFER_COLUMNS,
}

RECORD_RELATIONS: tuple[str, ...] = ("fitness", "hypothecation", "owner", "registration")
"""The Part A relations record matching and cleansing read. The Part C extension relation
is reached by context discovery, not matched, so it stays out of those snapshots."""

CONTEXT_SPEC: ContextSpec = {
    "registration": RelationContext(
        label=("registration_mark", "make", "model", "colour"),
        entities={
            "make": "status",
            "model": "status",
            "chassis_no": "identifier",
            "engine_no": "identifier",
        },
        plates=("registration_mark",),
    ),
    "owner": RelationContext(
        label=("owner_id", "owner_full_name", "city"),
        entities={
            "owner_full_name": "person",
            "father_name": "person",
            "city": "place",
            "mobile": "identifier",
        },
        seed_terms=("owner_full_name", "father_name", "city", "mobile"),
    ),
    "fitness": RelationContext(
        label=("registration_mark", "fitness_valid_upto", "puc_valid_upto"),
        entities={},
    ),
    "hypothecation": RelationContext(
        label=("registration_mark", "financier_name", "hp_active"),
        entities={"financier_name": "organisation"},
    ),
    "ownership_transfer": RelationContext(
        label=("transfer_id", "reason", "transferred_on"),
        entities={"transfer_id": "identifier", "reason": "status"},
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
    authority="Department of Transport",
    engine=StorageEngine.POSTGRESQL,
    wire_format=WIRE_FORMAT,
    schema_version=SCHEMA_VERSION,
    serves_candidates=True,
    relations=(
        RelationDescriptor(
            name="owner",
            primary_key=("owner_id",),
            attributes=(
                _attr("owner_id", INT, nullable=False, key=True),
                _attr(
                    "owner_full_name",
                    TEXT,
                    nullable=False,
                    description="ONE column. `morth.reported_by` splits the same person "
                    "into first_name and last_name; that granularity conflict (H4) is "
                    "what §9.7 resolves, so it must survive here.",
                ),
                _attr("father_name", TEXT),
                _attr("address_line", TEXT),
                _attr("city", TEXT),
                _attr("state", TEXT),
                _attr("pincode", TEXT),
                _attr("mobile", TEXT),
            ),
        ),
        RelationDescriptor(
            name="registration",
            primary_key=("registration_mark",),
            attributes=(
                _attr(
                    "registration_mark",
                    TEXT,
                    nullable=False,
                    key=True,
                    description="Hyphenated, uppercase (§4.6). The identity anchor.",
                ),
                _attr("chassis_no", TEXT, nullable=False),
                _attr("engine_no", TEXT, nullable=False),
                _attr("owner_id", INT, nullable=False, references=("owner", "owner_id")),
                _attr("make", TEXT),
                _attr("model", TEXT),
                _attr("variant", TEXT),
                _attr("fuel", TEXT),
                _attr("vehicle_class", TEXT),
                _attr(
                    "registered_on",
                    DATE,
                    nullable=False,
                    date_format=DateFormat.ISO_DATE,
                    description="A real DATE — the only typed date in the federation "
                    "(H3). insurance keeps DD-MM-YYYY in a VARCHAR on purpose.",
                ),
                _attr("rto_code", TEXT),
                _attr("colour", TEXT, description="Recorded paint colour; may contain desk typos."),
            ),
        ),
        RelationDescriptor(
            name="fitness",
            primary_key=("registration_mark",),
            attributes=(
                _attr(
                    "registration_mark",
                    TEXT,
                    nullable=False,
                    key=True,
                    references=("registration", "registration_mark"),
                ),
                _attr("fitness_valid_upto", DATE, date_format=DateFormat.ISO_DATE),
                _attr(
                    "puc_valid_upto",
                    DATE,
                    date_format=DateFormat.ISO_DATE,
                    description="puc = Pollution Under Control (H5) — an acronym the "
                    "§8 thesaurus has to expand before any name match works.",
                ),
            ),
        ),
        RelationDescriptor(
            name="hypothecation",
            primary_key=("registration_mark",),
            attributes=(
                _attr(
                    "registration_mark",
                    TEXT,
                    nullable=False,
                    key=True,
                    references=("registration", "registration_mark"),
                ),
                _attr("financier_name", TEXT),
                _attr(
                    "hp_active",
                    BOOL,
                    description="hp = hypothecation (H5). A real boolean, unlike "
                    "insurance.pol_status, which is a single opaque letter (H6).",
                ),
            ),
        ),
        RelationDescriptor(
            name="ownership_transfer",
            primary_key=("transfer_id",),
            description="Part C: a registration changing hands. Two foreign keys into "
            "owner — the previous owner and the current one.",
            attributes=(
                _attr("transfer_id", TEXT, nullable=False, key=True),
                _attr(
                    "registration_mark",
                    TEXT,
                    nullable=False,
                    references=("registration", "registration_mark"),
                ),
                _attr(
                    "from_owner_id",
                    INT,
                    nullable=False,
                    references=("owner", "owner_id"),
                ),
                _attr("to_owner_id", INT, nullable=False, references=("owner", "owner_id")),
                _attr(
                    "transferred_on",
                    DATE,
                    nullable=False,
                    date_format=DateFormat.ISO_DATE,
                ),
                _attr("reason", TEXT),
            ),
        ),
    ),
    shared_key=SharedKeyDescriptor(
        attribute="registration_mark",
        plate_format=PlateFormat.HYPHENATED_UPPER,
        relations=("registration", "fitness", "hypothecation"),
    ),
)


class RtoSource:
    """`rto` behind the `§4.7` protocol. Opens one PostgreSQL database and nothing else."""

    def __init__(self, app_root: Any = None, settings: Settings | None = None) -> None:
        self._app_root = app_root
        ensure_source_key(app_root, SOURCE_ID)
        self._settings = (
            settings if settings is not None else load_settings(app_root)
        )

        # Local and container startup both upgrade this source without reseeding.
        with self._open() as conn:
            apply_schema(conn)

    @property
    def source_id(self) -> str:
        return SOURCE_ID

    @property
    def database(self) -> str:
        return self._settings.rto_database

    def descriptor(self) -> SourceDescriptor:
        return DESCRIPTOR

    def profile(self) -> SourceProfile:
        profiles: list[AttributeProfile] = []
        with self._open() as conn, conn.cursor() as cur:
            for relation in DESCRIPTOR.relations:
                columns = RELATION_COLUMNS[relation.name]
                projection = ", ".join(identifier(c) for c in columns)
                cur.execute(f"SELECT {projection} FROM {identifier(relation.name)}")
                rows = cur.fetchall()
                for column in columns:
                    values: list[ProfileScalar | None] = [
                        _scalar(row[column]) for row in rows
                    ]
                    profiles.append(profile_attribute(relation.name, column, values))
        return source_profile(SOURCE_ID, SCHEMA_VERSION, datetime.now(UTC), profiles)

    def query(self, request: QueryRequest) -> QueryResponse:
        columns = RELATION_COLUMNS.get(request.relation)
        if columns is None:
            raise UnknownRelation(f"{SOURCE_ID} has no relation {request.relation!r}")
        clause = translate(request, Placeholder.FORMAT)
        with self._open() as conn, conn.cursor() as cur:
            count_sql = f"SELECT COUNT(*) AS n FROM {identifier(request.relation)}"
            if clause.where:
                count_sql += f" WHERE {clause.where}"
            cur.execute(count_sql, clause.params)
            row = cur.fetchone()
            matched = int(row["n"]) if row else 0
            # One past the cap, so a relation holding exactly ROW_CAP rows is not
            # reported as truncated.
            cur.execute(
                f"{clause.statement(request.relation, columns)} LIMIT {ROW_CAP + 1}",
                clause.params,
            )
            page = cur.fetchall()
        returned = page[:ROW_CAP]
        rows: tuple[dict[str, Cell], ...] = tuple(
            {column: _cell(record[column]) for column in columns} for record in returned
        )
        return QueryResponse(
            relation=request.relation,
            rows=rows,
            matched_row_count=matched,
            truncated=len(returned) < matched,
        )

    def records(self, *, cap: int = SOURCE_ROW_CAP) -> ProjectionSnapshot:
        rows: list[tuple[str, dict[str, Cell], dict[str, Cell]]] = []
        with self._open() as conn, conn.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            for relation in RECORD_RELATIONS:
                columns = RELATION_COLUMNS[relation]
                key = "owner_id" if relation == "owner" else "registration_mark"
                cur.execute(
                    f"SELECT {', '.join(columns)} FROM {identifier(relation)} "
                    f"ORDER BY {key} LIMIT %s", (cap + 1 - len(rows),),
                )
                rows.extend((relation, {key: _cell(row[key])},
                             {column: _cell(row[column]) for column in columns})
                            for row in cur.fetchall())
                if len(rows) > cap:
                    break
        return make_snapshot(SOURCE_ID, rows, cap=cap)

    def context(self, request: ContextRequest) -> ContextResponse:
        """Part C: this database's own PK/FK neighbourhood of the query (`wrappers.context`)."""
        return discover(self, CONTEXT_SPEC, request)

    def candidates(self, request: CandidateRequest) -> CandidateResponse:
        """`§12.1` stage 1 — blocking for an OCR-damaged plate (`D-012`).

        `plate_length` counts the **canonical** form (`D-025`), so the length test is
        applied to this source's mark with its hyphens removed rather than to the stored
        string. Computed in SQL rather than by fetching and filtering: the whole point of
        `/candidates` is that the mediator never scans a source itself.

        Returns identity values in this source's own spelling, hyphenated, as `§4.7`
        requires — never rows. The caller canonicalises them before measuring distance.
        """
        with self._open() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT registration_mark FROM registration "
                "WHERE LENGTH(REPLACE(registration_mark, '-', '')) = %s "
                "  AND LEFT(REPLACE(registration_mark, '-', ''), 2) = %s "
                "ORDER BY registration_mark "
                "LIMIT %s",
                (request.plate_length, request.state_code, K_CAP + 1),
            )
            found = [str(row["registration_mark"]) for row in cur.fetchall()]
        return CandidateResponse(
            candidates=tuple(found[:K_CAP]),
            k_cap=K_CAP,
            truncated=len(found) > K_CAP,
        )

    def health(self) -> HealthResponse:
        try:
            with self._open() as conn, conn.cursor() as cur:
                counts: list[RelationRowCount] = []
                for name in RELATION_COLUMNS:
                    cur.execute(f"SELECT COUNT(*) AS n FROM {identifier(name)}")
                    row = cur.fetchone()
                    counts.append(
                        RelationRowCount(relation=name, row_count=int(row["n"]) if row else 0)
                    )
        except SourceUnavailable as exc:
            return HealthResponse(
                source_id=SOURCE_ID,
                status=ServiceStatus.DEGRADED,
                engine=StorageEngine.POSTGRESQL,
                database=self.database,
                schema_version=SCHEMA_VERSION,
                server_time=datetime.now(UTC),
                detail=str(exc),
            )
        return HealthResponse(
            source_id=SOURCE_ID,
            status=ServiceStatus.HEALTHY,
            engine=StorageEngine.POSTGRESQL,
            database=self.database,
            schema_version=SCHEMA_VERSION,
            row_counts=tuple(counts),
            server_time=datetime.now(UTC),
        )

    def _open(self) -> Any:
        try:
            return connect(self._settings, timeout_s=5.0)
        except (psycopg.Error, RuntimeError) as exc:
            raise SourceUnavailable(f"{SOURCE_ID}: {exc}".split("\n")[0]) from exc


def _cell(value: Any) -> Cell:
    """A DATE comes back as a `date` object; the wire carries its ISO spelling.

    Rendered rather than coerced: the descriptor declares `ISO_DATE` for this column, so
    the receiving end parses against a format it was told, not one it guessed (`§11.2`).
    """
    if isinstance(value, date) and not isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return str(value)


def _scalar(value: Any) -> ProfileScalar | None:
    cell = _cell(value)
    return cell if cell is not None else None

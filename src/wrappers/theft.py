"""The `theft` wrapper — NCRB / scrapping facilities, SQLite, **CSV over HTTP** (`SETU-0016`).

The only module that opens `theft`'s database — a **separate SQLite file** from `anpr`'s,
never two schemas in one store. The mediator holds no credential for it (`D-009`).

This is the source that makes `§11.4` type coercion real rather than theoretical (`H9`).
Everything leaves as untyped text with a header row: `hulk_weight_kg` is a `REAL` in the
store and a string on the wire, and there is no type information in a CSV document at all.

Step 4 of the spec is the subtle part, and it is worth stating plainly: **the descriptor
declares the true types anyway.** The gap between what the descriptor says a column is and
what the wire can carry is precisely what `§11.4` coerces across. A wrapper that downgraded
its descriptor to `STRING` to "match" its wire format would close that gap by throwing away
the only information that could reopen it, and every consumer would then be guessing.

`recovery_status` is one of the three columns `H13` names — `theft.recovery_status`,
`morth.status` and `insurance.pol_status` all score high on name similarity and mean three
unrelated things. It is passed through in this source's own vocabulary
(`NOT_RECOVERED` / `RECOVERED` / `PARTIAL`), never translated toward either of the others.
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
from sources.settings import Settings, load_settings
from sources.theft.schema import (
    RECOVERY_EVENT_COLUMNS,
    SCRAP_INSPECTION_COLUMNS,
    SCRAPPAGE_COLUMNS,
    THEFT_INVESTIGATION_COLUMNS,
    THEFT_REPORT_COLUMNS,
    apply_schema,
)
from sources.theft.store import connect

from .context import discover
from .profiling import profile_attribute, source_profile
from .source import OperationNotSupported, SourceUnavailable, UnknownRelation
from .sql import Placeholder, translate

SOURCE_ID = "theft"
SCHEMA_VERSION = "theft-2"
WIRE_FORMAT = WireFormat.CSV
ROW_CAP = 5000

TEXT = AttributeType.STRING
REAL = AttributeType.FLOAT

RELATION_COLUMNS: dict[str, tuple[str, ...]] = {
    "theft_report": THEFT_REPORT_COLUMNS,
    "scrappage": SCRAPPAGE_COLUMNS,
    "theft_investigation": THEFT_INVESTIGATION_COLUMNS,
    "recovery_event": RECOVERY_EVENT_COLUMNS,
    "scrap_inspection": SCRAP_INSPECTION_COLUMNS,
}

RECORD_RELATIONS: tuple[str, ...] = ("scrappage", "theft_report")
"""The Part A relations record matching and cleansing read. The Part C extension relations
are reached by context discovery, not matched, so they stay out of those snapshots."""

CONTEXT_SPEC: ContextSpec = {
    "theft_report": RelationContext(
        label=("fir_no", "police_station", "district", "recovery_status"),
        entities={
            "fir_no": "identifier",
            "police_station": "organisation",
            "district": "place",
            "recovery_status": "status",
        },
        plates=("veh_reg_num",),
    ),
    "scrappage": RelationContext(
        label=("cert_no", "facility_name", "scrapped_on"),
        entities={"cert_no": "identifier", "facility_name": "organisation"},
        plates=("veh_reg_num",),
    ),
    "theft_investigation": RelationContext(
        label=("investigation_id", "stage", "investigating_officer"),
        entities={"investigating_officer": "person", "stage": "status"},
    ),
    "recovery_event": RelationContext(
        label=("recovery_id", "recovery_location", "vehicle_condition"),
        entities={"recovery_location": "place", "vehicle_condition": "status"},
    ),
    "scrap_inspection": RelationContext(
        label=("inspection_id", "inspector_name", "outcome"),
        entities={"inspector_name": "person", "outcome": "status"},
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
    authority="National Crime Records Bureau / Authorised Scrapping Facilities",
    engine=StorageEngine.SQLITE,
    wire_format=WIRE_FORMAT,
    schema_version=SCHEMA_VERSION,
    serves_candidates=False,
    relations=(
        RelationDescriptor(
            name="theft_report",
            primary_key=("fir_no",),
            attributes=(
                _attr(
                    "fir_no",
                    TEXT,
                    nullable=False,
                    key=True,
                    description="fir = First Information Report (H5) — an acronym the §8 "
                    "thesaurus expands before any name match works.",
                ),
                _attr(
                    "veh_reg_num",
                    TEXT,
                    nullable=False,
                    description="Lowercase, compact (§4.6). The only source that lowercases.",
                ),
                _attr(
                    "reported_on",
                    TEXT,
                    nullable=False,
                    date_format=DateFormat.YMD_SLASH,
                    description="YYYY/MM/DD — the third date spelling (H3).",
                ),
                _attr("police_station", TEXT),
                _attr("district", TEXT),
                _attr(
                    "recovery_status",
                    TEXT,
                    description="NOT_RECOVERED | RECOVERED | PARTIAL, this source's own "
                    "vocabulary (H6). One of the three columns called 'status' that mean "
                    "different things (H13) — never translated toward the other two here.",
                ),
            ),
        ),
        RelationDescriptor(
            name="scrappage",
            primary_key=("cert_no",),
            attributes=(
                _attr("cert_no", TEXT, nullable=False, key=True),
                _attr("veh_reg_num", TEXT, nullable=False),
                _attr("scrapped_on", TEXT, nullable=False, date_format=DateFormat.YMD_SLASH),
                _attr("facility_code", TEXT),
                _attr("facility_name", TEXT),
                _attr(
                    "hulk_weight_kg",
                    REAL,
                    description="A REAL in the store and a string on the wire — the "
                    "declared/wire gap §11.4 coerces across (H9). Declaring it STRING to "
                    "match CSV would throw away the only thing that can reopen the gap.",
                ),
            ),
        ),
        RelationDescriptor(
            name="theft_investigation",
            primary_key=("investigation_id",),
            description="Part C: the investigation opened on one FIR.",
            attributes=(
                _attr("investigation_id", TEXT, nullable=False, key=True),
                _attr(
                    "fir_no",
                    TEXT,
                    nullable=False,
                    references=("theft_report", "fir_no"),
                ),
                _attr("investigating_officer", TEXT),
                _attr("stage", TEXT),
                _attr("last_update_on", TEXT, date_format=DateFormat.YMD_SLASH),
                _attr("summary", TEXT),
            ),
        ),
        RelationDescriptor(
            name="recovery_event",
            primary_key=("recovery_id",),
            description="Part C: where and in what condition a stolen vehicle was recovered.",
            attributes=(
                _attr("recovery_id", TEXT, nullable=False, key=True),
                _attr(
                    "fir_no",
                    TEXT,
                    nullable=False,
                    references=("theft_report", "fir_no"),
                ),
                _attr("recovered_on", TEXT, date_format=DateFormat.YMD_SLASH),
                _attr("recovery_location", TEXT),
                _attr("vehicle_condition", TEXT),
            ),
        ),
        RelationDescriptor(
            name="scrap_inspection",
            primary_key=("inspection_id",),
            description="Part C: the inspection that preceded one scrappage certificate.",
            attributes=(
                _attr("inspection_id", TEXT, nullable=False, key=True),
                _attr(
                    "cert_no",
                    TEXT,
                    nullable=False,
                    references=("scrappage", "cert_no"),
                ),
                _attr("inspector_name", TEXT),
                _attr("inspected_on", TEXT, date_format=DateFormat.YMD_SLASH),
                _attr("outcome", TEXT),
                _attr("notes", TEXT),
            ),
        ),
    ),
    shared_key=SharedKeyDescriptor(
        attribute="veh_reg_num",
        plate_format=PlateFormat.COMPACT_LOWER,
        relations=("theft_report", "scrappage"),
    ),
)


class TheftSource:
    """`theft` behind the `§4.7` protocol. Opens one SQLite file — never `anpr`'s."""

    def __init__(self, app_root: Path, settings: Settings | None = None) -> None:
        self._app_root = app_root
        self._settings = settings if settings is not None else load_settings(app_root)
        ensure_source_key(app_root, SOURCE_ID)
        # A retained Part A/B store gains the Part C tables in place. Additive only
        # (`CREATE TABLE IF NOT EXISTS`): no existing row or table is touched, and a store that
        # does not exist yet is left for `bin/setu seed` to create.
        if self.database.is_file():
            with closing(connect(self.database)) as conn, conn:
                apply_schema(conn)

    @property
    def source_id(self) -> str:
        return SOURCE_ID

    @property
    def database(self) -> Path:
        return self._settings.theft_file(self._app_root)

    def edit_connection(self) -> sqlite3.Connection:
        """One existing-store connection for the native editor; never creates a file."""
        if not self.database.is_file():
            raise SourceUnavailable(f"{SOURCE_ID}: store unavailable")
        return connect(self.database, must_exist=True)

    def descriptor(self) -> SourceDescriptor:
        return DESCRIPTOR

    def profile(self) -> SourceProfile:
        profiles: list[AttributeProfile] = []
        with self._open() as conn:
            for relation in DESCRIPTOR.relations:
                columns = RELATION_COLUMNS[relation.name]
                rows = conn.execute(f"SELECT {', '.join(columns)} FROM {relation.name}").fetchall()
                for index, column in enumerate(columns):
                    values: list[ProfileScalar | None] = [row[index] for row in rows]
                    profiles.append(profile_attribute(relation.name, column, values))
        return source_profile(SOURCE_ID, SCHEMA_VERSION, datetime.now(UTC), profiles)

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
            page = conn.execute(
                f"{clause.statement(request.relation, columns)} LIMIT {ROW_CAP + 1}",
                clause.params,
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
                key = "fir_no" if relation == "theft_report" else "cert_no"
                columns = RELATION_COLUMNS[relation]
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
        """`theft` holds no authoritative identity (`D-012`).

        It knows a registration number only as one that was reported stolen or scrapped,
        which is a tiny fraction of the universe — 45 vehicles of 560. Blocking here
        would return almost nothing and look like a confident answer.
        """
        raise OperationNotSupported(
            f"{SOURCE_ID} holds no authoritative identity column — it knows only the "
            f"vehicles reported stolen or scrapped, so a block here would return a "
            f"near-empty set and look decisive (D-012). §12.1 blocks against rto."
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

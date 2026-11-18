"""The `insurance` wrapper — IIB consortium, MariaDB, **XML** (`SETU-0014`, `§4.2`).

The only module that opens `insurance`'s database. The mediator holds no credential for
it (`D-009`).

This is the source that speaks XML (`D-003`), and the one whose dates are deliberately
not dates. `start_dt` and `end_dt` are `VARCHAR(10)` holding `DD-MM-YYYY`, so the
descriptor declares them `STRING` with `date_format=DMY_DASH` — a representation conflict
(`H3`) that `§11.2` resolves. The serializer must hand them through untouched: reformatting
a date on the way out would hide the conflict at exactly the layer built to expose it, and
`03-09-2026` reformatted by a component that guessed the format is a wrong day, not a
tidier one.

`pol_status` stays a single opaque letter — `A`, `L`, `C`, `X` (`H6`). It is not expanded
here. `§11.3` maps vocabularies with a rule that is recorded and auditable; a wrapper that
expanded `A` to `ACTIVE` would be doing that mapping with no record that it had.

**This engine compares strings case-insensitively.** The tables collate
`utf8mb4_uca1400_ai_ci`, MariaDB's default, so ``vehicle_regn = 'zz0aaa0010'`` matches the
stored ``ZZ0AAA0010`` while `rto` on PostgreSQL and `theft` on SQLite would both miss. That
asymmetry is real and is left alone deliberately: `§4.7` has this wrapper speak for the
source **as it is**, and forcing a ``BINARY`` comparison here would make the wrapper answer
differently from anyone querying the same database directly — which is exactly the kind of
quiet divergence `/descriptor` exists to prevent.

It changes no answer on the ordinary path, because `§10.2` inverts a canonical predicate
through the declared ``COMPACT_UPPER`` format and so never sends the wrong case. What it does
mean is that a cross-source test cannot use *case alone* to show that this source rejects
another's spelling — separators distinguish here, case does not.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pymysql  # type: ignore[import-untyped]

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
from sources.insurance.schema import (
    CLAIM_ASSESSMENT_COLUMNS,
    CLAIM_COLUMNS,
    INSURER_COLUMNS,
    POLICY_COLUMNS,
    SURVEYOR_COLUMNS,
    apply_schema,
)
from sources.insurance.store import connect
from sources.settings import Settings, load_settings

from .context import discover
from .profiling import profile_attribute, source_profile
from .source import OperationNotSupported, SourceUnavailable, UnknownRelation
from .sql import Placeholder, identifier, translate

SOURCE_ID = "insurance"
SCHEMA_VERSION = "insurance-2"
WIRE_FORMAT = WireFormat.XML
ROW_CAP = 5000

TEXT = AttributeType.STRING
INT = AttributeType.INTEGER
DEC = AttributeType.DECIMAL

RELATION_COLUMNS: dict[str, tuple[str, ...]] = {
    "insurer": INSURER_COLUMNS,
    "policy": POLICY_COLUMNS,
    "claim": CLAIM_COLUMNS,
    "surveyor": SURVEYOR_COLUMNS,
    "claim_assessment": CLAIM_ASSESSMENT_COLUMNS,
}

RECORD_RELATIONS: tuple[str, ...] = ("claim", "insurer", "policy")
"""The Part A relations record matching and cleansing read. The Part C extension relations
are reached by context discovery, not matched, so they stay out of those snapshots."""

CONTEXT_SPEC: ContextSpec = {
    "policy": RelationContext(
        label=("policy_no", "cover_type", "pol_status", "end_dt"),
        entities={"policy_no": "identifier", "cover_type": "status"},
        plates=("vehicle_regn",),
    ),
    "insurer": RelationContext(
        label=("insurer_code", "insurer_name"),
        entities={"insurer_name": "organisation"},
        seed_terms=("insurer_name", "insurer_code"),
        hub=True,
    ),
    "claim": RelationContext(
        label=("claim_id", "claim_status", "claim_amount_inr"),
        entities={"claim_id": "identifier", "claim_status": "status"},
    ),
    "surveyor": RelationContext(
        label=("surveyor_id", "surveyor_name", "city"),
        entities={"surveyor_name": "person", "city": "place"},
        seed_terms=("surveyor_name",),
    ),
    "claim_assessment": RelationContext(
        label=("assessment_id", "finding", "assessed_amount_inr"),
        entities={"assessment_id": "identifier"},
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
    authority="Insurance Information Bureau consortium",
    engine=StorageEngine.MARIADB,
    wire_format=WIRE_FORMAT,
    schema_version=SCHEMA_VERSION,
    serves_candidates=False,
    relations=(
        RelationDescriptor(
            name="insurer",
            primary_key=("insurer_code",),
            attributes=(
                _attr("insurer_code", TEXT, nullable=False, key=True),
                _attr("insurer_name", TEXT),
                _attr("irdai_licence", TEXT),
            ),
        ),
        RelationDescriptor(
            name="policy",
            primary_key=("policy_no",),
            attributes=(
                _attr("policy_no", TEXT, nullable=False, key=True),
                _attr(
                    "vehicle_regn",
                    TEXT,
                    nullable=False,
                    description="Compact, uppercase (§4.6) — no separators, unlike rto.",
                ),
                _attr("insurer_code", TEXT, nullable=False, references=("insurer", "insurer_code")),
                _attr("cover_type", TEXT),
                _attr(
                    "start_dt",
                    TEXT,
                    nullable=False,
                    date_format=DateFormat.DMY_DASH,
                    description="A VARCHAR(10) holding DD-MM-YYYY, deliberately NOT a DATE "
                    "(H3). Declared here so §11.2 parses against a format it was told; "
                    "03-09-2026 and 09-03-2026 are both valid and mean different days.",
                ),
                _attr("end_dt", TEXT, nullable=False, date_format=DateFormat.DMY_DASH),
                _attr("premium_inr", DEC),
                _attr(
                    "pol_status",
                    TEXT,
                    description="A single opaque letter: A active, L lapsed, C cancelled, "
                    "X expired (H6). Not expanded here — §11.3 maps vocabularies with a "
                    "recorded rule, and expanding it in a wrapper would map it with none.",
                ),
            ),
        ),
        RelationDescriptor(
            name="claim",
            primary_key=("claim_id",),
            attributes=(
                _attr("claim_id", TEXT, nullable=False, key=True),
                _attr("policy_no", TEXT, references=("policy", "policy_no")),
                _attr("claim_dt", TEXT, date_format=DateFormat.DMY_DASH),
                _attr("claim_amount_inr", DEC),
                _attr("claim_status", TEXT),
            ),
        ),
        RelationDescriptor(
            name="surveyor",
            primary_key=("surveyor_id",),
            description="Part C: a loss surveyor, employed by one insurer.",
            attributes=(
                _attr("surveyor_id", TEXT, nullable=False, key=True),
                _attr("surveyor_name", TEXT),
                _attr("city", TEXT),
                _attr(
                    "insurer_code",
                    TEXT,
                    nullable=False,
                    references=("insurer", "insurer_code"),
                ),
            ),
        ),
        RelationDescriptor(
            name="claim_assessment",
            primary_key=("assessment_id",),
            description="Part C: a surveyor's assessment of one claim.",
            attributes=(
                _attr("assessment_id", TEXT, nullable=False, key=True),
                _attr("claim_id", TEXT, nullable=False, references=("claim", "claim_id")),
                _attr(
                    "surveyor_id",
                    TEXT,
                    nullable=False,
                    references=("surveyor", "surveyor_id"),
                ),
                _attr("assessed_amount_inr", DEC),
                _attr("finding", TEXT),
                _attr("assessed_on", TEXT, date_format=DateFormat.DMY_DASH),
            ),
        ),
    ),
    shared_key=SharedKeyDescriptor(
        attribute="vehicle_regn",
        plate_format=PlateFormat.COMPACT_UPPER,
        relations=("policy",),
    ),
)


class InsuranceSource:
    """`insurance` behind the `§4.7` protocol. Opens one MariaDB database and nothing else."""

    def __init__(self, app_root: Any = None, settings: Settings | None = None) -> None:
        self._app_root = app_root
        ensure_source_key(app_root, SOURCE_ID)
        self._settings = settings if settings is not None else load_settings(app_root)

        conn = self._open()
        try:
            apply_schema(conn)
            conn.commit()
        finally:
            conn.close()

    @property
    def source_id(self) -> str:
        return SOURCE_ID

    @property
    def database(self) -> str:
        return self._settings.insurance_database

    def descriptor(self) -> SourceDescriptor:
        return DESCRIPTOR

    def profile(self) -> SourceProfile:
        profiles: list[AttributeProfile] = []
        conn = self._open()
        try:
            with conn.cursor() as cur:
                for relation in DESCRIPTOR.relations:
                    columns = RELATION_COLUMNS[relation.name]
                    projection = ", ".join(identifier(c) for c in columns)
                    cur.execute(f"SELECT {projection} FROM {identifier(relation.name)}")
                    rows = cur.fetchall()
                    for column in columns:
                        values: list[ProfileScalar | None] = [_scalar(row[column]) for row in rows]
                        profiles.append(profile_attribute(relation.name, column, values))
        finally:
            conn.close()
        return source_profile(SOURCE_ID, SCHEMA_VERSION, datetime.now(UTC), profiles)

    def query(self, request: QueryRequest) -> QueryResponse:
        columns = RELATION_COLUMNS.get(request.relation)
        if columns is None:
            raise UnknownRelation(f"{SOURCE_ID} has no relation {request.relation!r}")
        clause = translate(request, Placeholder.FORMAT)
        conn = self._open()
        try:
            with conn.cursor() as cur:
                count_sql = f"SELECT COUNT(*) AS n FROM {identifier(request.relation)}"
                if clause.where:
                    count_sql += f" WHERE {clause.where}"
                cur.execute(count_sql, clause.params)
                row = cur.fetchone()
                matched = int(row["n"]) if row else 0
                cur.execute(
                    f"{clause.statement(request.relation, columns)} LIMIT {ROW_CAP + 1}",
                    clause.params,
                )
                page = cur.fetchall()
        finally:
            conn.close()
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
        conn = self._open()
        try:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                cur.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
                for relation in RECORD_RELATIONS:
                    key = {"claim": "claim_id", "insurer": "insurer_code", "policy": "policy_no"}[
                        relation
                    ]
                    columns = RELATION_COLUMNS[relation]
                    cur.execute(
                        f"SELECT {', '.join(identifier(c) for c in columns)} "
                        f"FROM {identifier(relation)} "
                        f"ORDER BY {identifier(key)} LIMIT %s",
                        (cap + 1 - len(rows),),
                    )
                    rows.extend(
                        (
                            relation,
                            {key: _cell(row[key])},
                            {column: _cell(row[column]) for column in columns},
                        )
                        for row in cur.fetchall()
                    )
                    if len(rows) > cap:
                        break
        finally:
            conn.rollback()
            conn.close()
        return make_snapshot(SOURCE_ID, rows, cap=cap)

    def context(self, request: ContextRequest) -> ContextResponse:
        """Part C: this database's own PK/FK neighbourhood of the query (`wrappers.context`)."""
        return discover(self, CONTEXT_SPEC, request)

    def candidates(self, request: CandidateRequest) -> CandidateResponse:
        """`insurance` holds no authoritative identity (`D-012`).

        It knows a registration number only as something a policy was written against,
        and it holds no row at all for a vehicle that was never insured — which is the
        `UNINSURED` cohort. Blocking here would miss exactly the vehicles `§12` is
        trying to identify.
        """
        raise OperationNotSupported(
            f"{SOURCE_ID} holds no authoritative identity column — a vehicle that was "
            f"never insured has no row here at all, so a block against this source would "
            f"miss the very vehicles §12 is resolving (D-012). §12.1 blocks against rto."
        )

    def health(self) -> HealthResponse:
        try:
            conn = self._open()
        except SourceUnavailable as exc:
            return HealthResponse(
                source_id=SOURCE_ID,
                status=ServiceStatus.DEGRADED,
                engine=StorageEngine.MARIADB,
                database=self.database,
                schema_version=SCHEMA_VERSION,
                server_time=datetime.now(UTC),
                detail=str(exc),
            )
        try:
            with conn.cursor() as cur:
                counts: list[RelationRowCount] = []
                for name in RELATION_COLUMNS:
                    cur.execute(f"SELECT COUNT(*) AS n FROM {identifier(name)}")
                    row = cur.fetchone()
                    counts.append(
                        RelationRowCount(relation=name, row_count=int(row["n"]) if row else 0)
                    )
        finally:
            conn.close()
        return HealthResponse(
            source_id=SOURCE_ID,
            status=ServiceStatus.HEALTHY,
            engine=StorageEngine.MARIADB,
            database=self.database,
            schema_version=SCHEMA_VERSION,
            row_counts=tuple(counts),
            server_time=datetime.now(UTC),
        )

    def _open(self) -> Any:
        try:
            return connect(self._settings, timeout_s=5.0)
        except (pymysql.err.Error, RuntimeError) as exc:
            raise SourceUnavailable(f"{SOURCE_ID}: {exc}".split("\n")[0]) from exc


def _cell(value: Any) -> Cell:
    """`DECIMAL` arrives as a `Decimal`, which JSON and XML cannot carry natively.

    Rendered as text rather than coerced to float: `premium_inr` is `DECIMAL(10,2)` and
    turning it into a binary float is a silent precision change in a money column. The
    descriptor declares `DECIMAL`, so `§11.4` coerces it back with full knowledge.

    The date columns are text already and pass through untouched — reformatting them here
    would hide `H3` at the layer built to expose it.
    """
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return str(value)


def _scalar(value: Any) -> ProfileScalar | None:
    cell = _cell(value)
    return cell if cell is not None else None

"""The `morth` wrapper — Ministry register, filesystem JSON, and the only writer.

`SETU-0017`, `§4.5`, `§17.3`. The only module that opens `morth`'s store. The mediator
holds no credential for it (`D-009`).

Two things make this wrapper different from the other four.

**It is not relational.** The store is a directory of JSON documents (`H8`), and the
descriptor flattens each document type into a relation so one query surface covers all
five sources (`§4.7`). `reported_by` — an object — is projected to
``reported_by_first_name`` and ``reported_by_last_name``, and each projected attribute
records its ``document_path``. That record is what keeps the projection auditable against
the document, and it is how `§9` sees the `H4` granularity conflict at all: one
``owner_full_name`` in `rto` against two name columns here.

There is no SQL. A predicate is applied in Python over the loaded documents, which is
what `§10.4` means by "each wrapper translates that into its own dialect" for a source
whose dialect is a directory scan.

**It accepts a write** (`§17.3`) — `POST /case`, idempotent on
``(vehicle_id, category, sighting_window)``. That route is added here rather than in the
shared framework, because the other four wrappers must never serve it and a route they
carry but refuse is a route somebody eventually implements.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from common.apitoken import matches
from common.context import ContextRequest, ContextResponse, ContextSpec, RelationContext
from common.descriptor import (
    AttributeDescriptor,
    AttributeReference,
    RelationDescriptor,
    SharedKeyDescriptor,
    SourceDescriptor,
)
from common.enforcement import FileCaseRequest, FileCaseResponse
from common.health import HealthResponse, RelationRowCount, ServiceStatus
from common.profile import AttributeProfile, ProfileScalar, SourceProfile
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
from common.records import SOURCE_ROW_CAP, ProjectionSnapshot, make_snapshot
from common.source_access import KEY_HEADER, ensure_source_key, source_key
from common.vocabulary import (
    AttributeType,
    DateFormat,
    PlateFormat,
    StorageEngine,
    WireFormat,
)
from sources.morth.schema import (
    CASE_ACTION,
    CHALLAN,
    CHALLAN_PAYMENT,
    CONTEXT_COLLECTIONS,
    ENFORCEMENT_CASE,
    OFFICER,
)
from sources.morth.store import MANIFEST_NAME, registry_lock
from sources.settings import Settings, load_settings

from .context import discover
from .framework import create_app
from .profiling import profile_attribute, source_profile
from .source import OperationNotSupported, SourceUnavailable, UnknownRelation

SOURCE_ID = "morth"
SCHEMA_VERSION = "morth-2"
WIRE_FORMAT = WireFormat.JSON
ROW_CAP = 5000

TEXT = AttributeType.STRING
NUM = AttributeType.DECIMAL
BOOL = AttributeType.BOOLEAN

# Flat attribute name → path inside the document (`H8`). A single mapping, so the
# projection, the descriptor and the query surface cannot disagree about it.
CASE_PROJECTION: dict[str, tuple[str, ...]] = {
    "case_ref": ("case_ref",),
    "vehicle_id": ("vehicle_id",),
    "opened_on": ("opened_on",),
    "category": ("category",),
    "severity": ("severity",),
    "status": ("status",),
    "reported_by_first_name": ("reported_by", "first_name"),
    "reported_by_last_name": ("reported_by", "last_name"),
}
CHALLAN_PROJECTION: dict[str, tuple[str, ...]] = {
    "challan_no": ("challan_no",),
    "vehicle_id": ("vehicle_id",),
    "issued_on": ("issued_on",),
    "section": ("section",),
    "amount_inr": ("amount_inr",),
    "paid": ("paid",),
}
OFFICER_PROJECTION: dict[str, tuple[str, ...]] = {
    "officer_id": ("officer_id",),
    "officer_name": ("officer_name",),
    "rank": ("rank",),
    "zone": ("zone",),
    "posted_on": ("posted_on",),
}
CASE_ACTION_PROJECTION: dict[str, tuple[str, ...]] = {
    "action_id": ("action_id",),
    "case_ref": ("case_ref",),
    "officer_id": ("officer_id",),
    "action": ("action",),
    "taken_on": ("taken_on",),
    "remarks": ("remarks",),
}
CHALLAN_PAYMENT_PROJECTION: dict[str, tuple[str, ...]] = {
    "receipt_no": ("receipt_no",),
    "challan_no": ("challan_no",),
    "attempted_on": ("attempted_on",),
    "payment_mode": ("payment_mode",),
    "amount_inr": ("amount_inr",),
    "status": ("status",),
}
PROJECTION: dict[str, dict[str, tuple[str, ...]]] = {
    ENFORCEMENT_CASE: CASE_PROJECTION,
    CHALLAN: CHALLAN_PROJECTION,
    OFFICER: OFFICER_PROJECTION,
    CASE_ACTION: CASE_ACTION_PROJECTION,
    CHALLAN_PAYMENT: CHALLAN_PAYMENT_PROJECTION,
}

RECORD_RELATIONS: tuple[str, ...] = (CHALLAN, ENFORCEMENT_CASE)
"""The Part A collections record matching and cleansing read. The Part C extension
collections are reached by context discovery, not matched, so they stay out of those
snapshots."""

CONTEXT_SPEC: ContextSpec = {
    ENFORCEMENT_CASE: RelationContext(
        label=("case_ref", "category", "severity", "status"),
        entities={"case_ref": "identifier", "category": "status"},
        plates=("vehicle_id",),
    ),
    CHALLAN: RelationContext(
        label=("challan_no", "section", "amount_inr", "paid"),
        entities={"challan_no": "identifier", "section": "status"},
        plates=("vehicle_id",),
    ),
    OFFICER: RelationContext(
        label=("officer_id", "officer_name", "rank", "zone"),
        entities={"officer_name": "person", "zone": "place"},
        seed_terms=("officer_name",),
        hub=True,
    ),
    CASE_ACTION: RelationContext(
        label=("action_id", "action", "taken_on"),
        entities={"action": "status"},
    ),
    CHALLAN_PAYMENT: RelationContext(
        label=("receipt_no", "payment_mode", "status"),
        entities={"receipt_no": "identifier", "status": "status"},
    ),
}
"""How this source's collections read as context (`common.context.RelationContext`)."""


def _attr(
    name: str,
    declared: AttributeType,
    *,
    nullable: bool = True,
    key: bool = False,
    references: tuple[str, str] | None = None,
    date_format: DateFormat | None = None,
    document_path: str | None = None,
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
        document_path=document_path,
        description=description,
    )


DESCRIPTOR = SourceDescriptor(
    source_id=SOURCE_ID,
    authority="Ministry of Road Transport & Highways",
    engine=StorageEngine.FILESYSTEM_JSON,
    wire_format=WIRE_FORMAT,
    schema_version=SCHEMA_VERSION,
    serves_candidates=False,
    relations=(
        RelationDescriptor(
            name=ENFORCEMENT_CASE,
            primary_key=("case_ref",),
            document_path="enforcement_case",
            attributes=(
                _attr("case_ref", TEXT, nullable=False, key=True, document_path="case_ref"),
                _attr(
                    "vehicle_id",
                    TEXT,
                    nullable=False,
                    document_path="vehicle_id",
                    description="Compact, uppercase (§4.6) — the same spelling as "
                    "insurance, and this source's own name for the shared key.",
                ),
                _attr(
                    "opened_on",
                    TEXT,
                    nullable=False,
                    date_format=DateFormat.DMY_SLASH,
                    document_path="opened_on",
                    description="DD/MM/YYYY — the fourth date spelling (H3). Same field "
                    "order as insurance's DD-MM-YYYY, different separator.",
                ),
                _attr("category", TEXT, nullable=False, document_path="category"),
                _attr("severity", TEXT, nullable=False, document_path="severity"),
                _attr(
                    "status",
                    TEXT,
                    nullable=False,
                    document_path="status",
                    description="OPEN | UNDER_REVIEW | CLOSED. One of the three columns "
                    "called 'status' that mean different things (H13).",
                ),
                _attr(
                    "reported_by_first_name",
                    TEXT,
                    document_path="reported_by.first_name",
                    description="Projected out of a nested object (H8). TWO name columns "
                    "where rto has one owner_full_name — the H4 granularity conflict §9.7 "
                    "resolves, and it is visible only because the projection is declared.",
                ),
                _attr(
                    "reported_by_last_name",
                    TEXT,
                    document_path="reported_by.last_name",
                ),
            ),
        ),
        RelationDescriptor(
            name=CHALLAN,
            primary_key=("challan_no",),
            document_path="challan",
            attributes=(
                _attr("challan_no", TEXT, nullable=False, key=True, document_path="challan_no"),
                _attr("vehicle_id", TEXT, nullable=False, document_path="vehicle_id"),
                _attr(
                    "issued_on",
                    TEXT,
                    nullable=False,
                    date_format=DateFormat.DMY_SLASH,
                    document_path="issued_on",
                ),
                _attr("section", TEXT, document_path="section"),
                _attr("amount_inr", NUM, document_path="amount_inr"),
                _attr("paid", BOOL, document_path="paid"),
            ),
        ),
        RelationDescriptor(
            name=OFFICER,
            primary_key=("officer_id",),
            document_path="officer",
            description="Part C: an enforcement officer. A document store has no foreign "
            "keys; case_action.officer_id references this key.",
            attributes=(
                _attr("officer_id", TEXT, nullable=False, key=True, document_path="officer_id"),
                _attr("officer_name", TEXT, nullable=False, document_path="officer_name"),
                _attr("rank", TEXT, document_path="rank"),
                _attr("zone", TEXT, document_path="zone"),
                _attr(
                    "posted_on",
                    TEXT,
                    nullable=False,
                    date_format=DateFormat.DMY_SLASH,
                    document_path="posted_on",
                ),
            ),
        ),
        RelationDescriptor(
            name=CASE_ACTION,
            primary_key=("action_id",),
            document_path="case_action",
            description="Part C: one step an officer took on an enforcement case.",
            attributes=(
                _attr("action_id", TEXT, nullable=False, key=True, document_path="action_id"),
                _attr(
                    "case_ref",
                    TEXT,
                    nullable=False,
                    references=(ENFORCEMENT_CASE, "case_ref"),
                    document_path="case_ref",
                ),
                _attr(
                    "officer_id",
                    TEXT,
                    nullable=False,
                    references=(OFFICER, "officer_id"),
                    document_path="officer_id",
                ),
                _attr("action", TEXT, nullable=False, document_path="action"),
                _attr(
                    "taken_on",
                    TEXT,
                    nullable=False,
                    date_format=DateFormat.DMY_SLASH,
                    document_path="taken_on",
                ),
                _attr("remarks", TEXT, nullable=False, document_path="remarks"),
            ),
        ),
        RelationDescriptor(
            name=CHALLAN_PAYMENT,
            primary_key=("receipt_no",),
            document_path="challan_payment",
            description="Part C: an attempt to pay a challan.",
            attributes=(
                _attr("receipt_no", TEXT, nullable=False, key=True, document_path="receipt_no"),
                _attr(
                    "challan_no",
                    TEXT,
                    nullable=False,
                    references=(CHALLAN, "challan_no"),
                    document_path="challan_no",
                ),
                _attr(
                    "attempted_on",
                    TEXT,
                    nullable=False,
                    date_format=DateFormat.DMY_SLASH,
                    document_path="attempted_on",
                ),
                _attr("payment_mode", TEXT, nullable=False, document_path="payment_mode"),
                _attr("amount_inr", NUM, nullable=False, document_path="amount_inr"),
                _attr("status", TEXT, nullable=False, document_path="status"),
            ),
        ),
    ),
    shared_key=SharedKeyDescriptor(
        attribute="vehicle_id",
        plate_format=PlateFormat.COMPACT_UPPER,
        relations=(ENFORCEMENT_CASE, CHALLAN),
    ),
)


class MorthSource:
    """`morth` behind the `§4.7` protocol, plus the `§17.3` write."""

    def __init__(self, app_root: Path, settings: Settings | None = None) -> None:
        self._app_root = app_root
        self._settings = settings if settings is not None else load_settings(app_root)
        ensure_source_key(app_root, SOURCE_ID)

    @property
    def source_id(self) -> str:
        return SOURCE_ID

    @property
    def database(self) -> Path:
        return self._settings.morth_dir(self._app_root)

    def descriptor(self) -> SourceDescriptor:
        return DESCRIPTOR

    def profile(self) -> SourceProfile:
        profiles: list[AttributeProfile] = []
        for relation, projection in PROJECTION.items():
            rows = self._flat_rows(relation)
            for column in projection:
                values: list[ProfileScalar | None] = [row.get(column) for row in rows]
                profiles.append(profile_attribute(relation, column, values))
        return source_profile(SOURCE_ID, SCHEMA_VERSION, datetime.now(UTC), profiles)

    def query(self, request: QueryRequest) -> QueryResponse:
        if request.relation not in PROJECTION:
            raise UnknownRelation(f"{SOURCE_ID} has no relation {request.relation!r}")
        matched = [row for row in self._flat_rows(request.relation) if _holds(row, request)]
        returned = matched[:ROW_CAP]
        return QueryResponse(
            relation=request.relation,
            rows=tuple(dict(row) for row in returned),
            matched_row_count=len(matched),
            truncated=len(returned) < len(matched),
        )

    def records(self, *, cap: int = SOURCE_ROW_CAP) -> ProjectionSnapshot:
        rows: list[tuple[str, dict[str, Cell], dict[str, Cell]]] = []
        with registry_lock(self._require_store()):
            for relation in RECORD_RELATIONS:
                key = "case_ref" if relation == ENFORCEMENT_CASE else "challan_no"
                page = sorted(self._flat_rows(relation), key=lambda row: str(row[key]))
                rows.extend((relation, {key: row[key]}, row) for row in page[: cap + 1 - len(rows)])
                if len(rows) > cap:
                    break
        return make_snapshot(SOURCE_ID, rows, cap=cap)

    def context(self, request: ContextRequest) -> ContextResponse:
        """Part C: this store's own key-reference neighbourhood of the query."""
        return discover(self, CONTEXT_SPEC, request)

    def candidates(self, request: CandidateRequest) -> CandidateResponse:
        """`morth` holds no authoritative identity (`D-012`).

        It knows a vehicle only as one an enforcement case was opened against, which is
        the outcome `§12` is working toward rather than an input to it. Blocking against
        the register of vehicles already accused would be circular.
        """
        raise OperationNotSupported(
            f"{SOURCE_ID} holds no authoritative identity column — it knows only vehicles "
            f"a case was already opened against, so blocking here would be circular "
            f"(D-012). §12.1 blocks against rto."
        )

    def health(self) -> HealthResponse:
        root = self.database
        if not root.is_dir():
            return HealthResponse(
                source_id=SOURCE_ID,
                status=ServiceStatus.DEGRADED,
                engine=StorageEngine.FILESYSTEM_JSON,
                database=str(root),
                schema_version=SCHEMA_VERSION,
                server_time=datetime.now(UTC),
                detail=f"no store directory at {root} — run: bin/setu seed",
            )
        counts = tuple(
            RelationRowCount(
                relation=relation,
                row_count=len(list((root / relation).glob("*.json")))
                if (root / relation).is_dir()
                else 0,
            )
            for relation in PROJECTION
        )
        missing = [
            c.relation
            for c in counts
            if c.relation not in CONTEXT_COLLECTIONS and not (root / c.relation).is_dir()
        ]
        if missing:
            return HealthResponse(
                source_id=SOURCE_ID,
                status=ServiceStatus.DEGRADED,
                engine=StorageEngine.FILESYSTEM_JSON,
                database=str(root),
                schema_version=SCHEMA_VERSION,
                row_counts=counts,
                server_time=datetime.now(UTC),
                detail=f"collection(s) missing: {', '.join(missing)}",
            )
        return HealthResponse(
            source_id=SOURCE_ID,
            status=ServiceStatus.HEALTHY,
            engine=StorageEngine.FILESYSTEM_JSON,
            database=str(root),
            schema_version=SCHEMA_VERSION,
            row_counts=counts,
            server_time=datetime.now(UTC),
        )

    # ── §17.3: the one write ────────────────────────────────────────────────────

    def file_case(self, request: FileCaseRequest) -> FileCaseResponse:
        with registry_lock(self._require_store()):
            return self._file_case(request)

    def _file_case(self, request: FileCaseRequest) -> FileCaseResponse:
        """Record an enforcement case, or return the one already on file (`§17.3`).

        Idempotent on ``(vehicle_id, category, sighting_window)``: a vehicle passing six
        cameras in one window is one offence. The check scans the stored documents rather
        than a side index — the documents are the store, and an index beside them is a
        second copy that can disagree about whether a case exists.
        """
        if not request.evidence_bundle:
            raise ValueError(
                "refusing to file a case with an empty evidence_bundle — §17.3 sends the "
                "Ministry the reasoning, and a case nobody can check is an accusation"
            )
        vehicle_id = _to_source_spelling(request.vehicle_id)
        root = self._require_store()
        existing = self._find_case(root, vehicle_id, request.category, request.sighting_window)
        if existing is not None:
            return FileCaseResponse(
                case_ref=str(existing["case_ref"]),
                created=False,
                vehicle_id=vehicle_id,
                category=request.category,
                severity=str(existing["severity"]),  # type: ignore[arg-type]
            )
        first, last = _split_name(request.reported_by)
        manifest = self._read_manifest(root)
        sequence = int(manifest.get("next_case_seq", 1))
        # The native editor may insert an explicit case_ref: never reuse or overwrite one.
        while (root / ENFORCEMENT_CASE / f"MORTH-{datetime.now(UTC).year}-{sequence:06d}.json"
               ).exists():
            sequence += 1
        case_ref = f"MORTH/{datetime.now(UTC).year}/{sequence:06d}"
        document = {
            "case_ref": case_ref,
            "vehicle_id": vehicle_id,
            "opened_on": datetime.now(UTC).strftime("%d/%m/%Y"),
            "category": request.category,
            "severity": request.severity,
            "status": "OPEN",
            "reported_by": {"first_name": first, "last_name": last},
            "evidence_bundle": {
                **request.evidence_bundle,
                "sighting_window": request.sighting_window,
            },
        }
        path = root / ENFORCEMENT_CASE / f"{case_ref.replace('/', '-')}.json"
        with path.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(document, indent=2, sort_keys=True) + "\n")
        manifest["next_case_seq"] = sequence + 1
        collections = manifest.get("collections")
        if isinstance(collections, dict) and ENFORCEMENT_CASE in collections:
            entry = collections[ENFORCEMENT_CASE]
            if isinstance(entry, dict):
                entry["count"] = len(list((root / ENFORCEMENT_CASE).glob("*.json")))
        (root / MANIFEST_NAME).write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return FileCaseResponse(
            case_ref=case_ref,
            created=True,
            vehicle_id=vehicle_id,
            category=request.category,
            severity=request.severity,
        )

    # ── store access ────────────────────────────────────────────────────────────

    def _require_store(self) -> Path:
        root = self.database
        if not root.is_dir():
            raise SourceUnavailable(f"{SOURCE_ID}: no store at {root} — run: bin/setu seed")
        for relation in PROJECTION:
            # A Part C collection absent from a retained store is empty, not a failure.
            if relation not in CONTEXT_COLLECTIONS and not (root / relation).is_dir():
                raise SourceUnavailable(f"{SOURCE_ID}: collection missing: {root / relation}")
        return root

    def _documents(self, relation: str) -> list[dict[str, Any]]:
        root = self._require_store()
        out: list[dict[str, Any]] = []
        for path in sorted((root / relation).glob("*.json")):
            try:
                document = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise SourceUnavailable(f"{SOURCE_ID}: {path.name} is not JSON: {exc}") from exc
            if isinstance(document, dict):
                out.append(document)
        return out

    def _flat_rows(self, relation: str) -> list[dict[str, Cell]]:
        """Documents projected to the flat relation the descriptor declares (`H8`)."""
        projection = PROJECTION[relation]
        return [
            {name: _at(document, path) for name, path in projection.items()}
            for document in self._documents(relation)
        ]

    def _find_case(
        self, root: Path, vehicle_id: str, category: str, window: str
    ) -> dict[str, Any] | None:
        for document in self._documents(ENFORCEMENT_CASE):
            bundle = document.get("evidence_bundle")
            stored_window = bundle.get("sighting_window") if isinstance(bundle, dict) else None
            if (
                document.get("vehicle_id") == vehicle_id
                and document.get("category") == category
                and stored_window == window
            ):
                return document
        return None

    def _read_manifest(self, root: Path) -> dict[str, Any]:
        path = root / MANIFEST_NAME
        if not path.is_file():
            raise SourceUnavailable(f"{SOURCE_ID}: no manifest at {path} — run: bin/setu seed")
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise SourceUnavailable(f"{SOURCE_ID}: manifest is not an object")
        return manifest


def _why(exc: ValidationError) -> str:
    """One line per rejected field, naming the field and the reason."""
    return "; ".join(
        f"{'.'.join(str(part) for part in error['loc']) or 'body'}: {error['msg']}"
        for error in exc.errors(include_url=False)
    )


def _to_source_spelling(canonical: str) -> str:
    """Canonical form to this source's own spelling (`§4.6`): compact, uppercase.

    Compact-upper *is* canonical (`D-005`), so this is identity on a well-formed
    plate. Non-alphanumerics are stripped rather than only spaces and hyphens, so
    the write path cannot disagree with `§11.1` if a caller passes punctuation.
    The wrapper does not import the mediator (`ARCHITECTURE.md`).
    """
    return "".join(ch for ch in canonical if ch.isalnum()).upper()


def _split_name(full_name: str) -> tuple[str, str]:
    """`§9.7`, `H4` — one name in, two name fields out.

    A mapped transformation, not a field copy. The rule is declared here, in one place,
    rather than left to whichever caller writes a document: a single-word name keeps the
    last name empty rather than duplicating the first, because inventing a surname is a
    fabricated fact in a government record.
    """
    parts = full_name.strip().split()
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " ".join(parts[1:])


def _at(document: dict[str, Any], path: tuple[str, ...]) -> Cell:
    value: Any = document
    for step in path:
        if not isinstance(value, dict):
            return None
        value = value.get(step)
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return json.dumps(value, separators=(",", ":"))


def _holds(row: dict[str, Cell], request: QueryRequest) -> bool:
    """The predicate vocabulary applied over documents — this source's own dialect."""
    for predicate in request.predicates:
        value = row.get(predicate.attribute)
        match predicate:
            case EqualityPredicate(value=wanted):
                if value != wanted:
                    return False
            case MembershipPredicate(values=wanted):
                if value not in wanted:
                    return False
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


def build_app(app_root: Path, settings: Settings | None = None) -> FastAPI:
    """The five read operations, plus the one write only this source has (`§17.3`)."""
    source = MorthSource(app_root, settings)
    app = create_app(source, WIRE_FORMAT)

    @app.post("/case")
    async def file_case(request: Request) -> JSONResponse:
        # The same source-scoped write key as the native editor (SETU-0064).
        if not matches(request.headers.get(KEY_HEADER), source_key(app_root, SOURCE_ID)):
            return JSONResponse(
                {"error": {"code": "UNAUTHORIZED", "message": "Missing or rejected write key"}},
                401,
            )
        try:
            body = await request.json()
        except ValueError:
            return JSONResponse(
                {"error": {"code": "BAD_REQUEST", "message": "body is not JSON"}}, 400
            )
        try:
            parsed = FileCaseRequest.model_validate(body)
        except ValidationError as exc:
            # Rendered to text rather than dumped: pydantic's error dicts carry the
            # original exception in `ctx`, which is not JSON-serializable, and the
            # caller needs the field named more than it needs the structure.
            return JSONResponse({"error": {"code": "BAD_REQUEST", "message": _why(exc)}}, 400)
        try:
            answer = source.file_case(parsed)
        except ValueError as exc:
            return JSONResponse({"error": {"code": "BAD_REQUEST", "message": str(exc)}}, 400)
        except SourceUnavailable as exc:
            return JSONResponse({"error": {"code": "SOURCE_UNAVAILABLE", "message": str(exc)}}, 503)
        return JSONResponse(
            json.loads(answer.model_dump_json()),
            status_code=201 if answer.created else 200,
        )

    return app

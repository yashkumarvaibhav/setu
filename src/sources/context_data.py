"""Add deterministic Part C fixtures to one existing registry without reseeding it."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from sources.demo import SOURCES
from sources.generator.build import Corpus, generate_corpus
from sources.settings import Settings, load_settings

type Row = Mapping[str, Any]
type ReadRow = Callable[[str, str, Row], Row | None]


class ContextDataError(ValueError):
    """The store is missing or a fixture key is already occupied by different data."""


@dataclass(frozen=True)
class ContextDataReport:
    inserted: int
    existing: int
    skipped: int

    def __str__(self) -> str:
        return (
            f"inserted {self.inserted} Part C rows, {self.existing} already present, "
            f"{self.skipped} skipped (missing or changed parent)"
        )


@dataclass(frozen=True)
class _Table:
    key: str
    rows: Sequence[Row]
    parents: tuple[tuple[str, str], ...] = ()  # local FK column, parent relation
    extension: bool = False


def _project(rows: Sequence[Row], *columns: str) -> list[Row]:
    return [{column: row[column] for column in columns} for row in rows]


def _tables(corpus: Corpus, source: str) -> dict[str, _Table]:
    """List local parent evidence and child rows in insertion order."""
    ctx = corpus.context
    if source == "anpr":
        # Images may have been bound since seeding. Use the capture facts the violation used.
        captures = _project(
            corpus.plate_reads, "read_id", "plate_text", "camera_id", "captured_at", "speed_kmph"
        )
        return {
            "plate_reads": _Table("read_id", captures),
            "speed_violation": _Table(
                "violation_id", ctx.speed_violation, (("read_id", "plate_reads"),), extension=True
            ),
            "violation_notice": _Table(
                "notice_id", ctx.violation_notice, (("violation_id", "speed_violation"),),
                extension=True,
            ),
        }
    if source == "insurance":
        policies = _project(corpus.policies, "policy_no", "vehicle_regn", "insurer_code")
        claims = [
            {**row, "claim_amount_inr": Decimal(str(row["claim_amount_inr"]))}
            for row in corpus.claims
        ]
        assessments = [
            {**row, "assessed_amount_inr": Decimal(str(row["assessed_amount_inr"]))}
            for row in ctx.claim_assessment
        ]
        return {
            "insurer": _Table("insurer_code", corpus.insurers),
            "policy": _Table("policy_no", policies, (("insurer_code", "insurer"),)),
            "claim": _Table("claim_id", claims, (("policy_no", "policy"),)),
            "surveyor": _Table(
                "surveyor_id", ctx.surveyor, (("insurer_code", "insurer"),), extension=True
            ),
            "claim_assessment": _Table(
                "assessment_id", assessments, (("claim_id", "claim"), ("surveyor_id", "surveyor")),
                extension=True,
            ),
        }
    if source == "rto":
        registrations = [
            {**row, "registered_on": date.fromisoformat(row["registered_on"])}
            for row in _project(
                corpus.registrations, "registration_mark", "owner_id", "chassis_no", "registered_on"
            )
        ]
        transfers = [
            {**row, "transferred_on": date.fromisoformat(row["transferred_on"])}
            for row in ctx.ownership_transfer
        ]
        return {
            "owner": _Table("owner_id", corpus.owners),
            "registration": _Table("registration_mark", registrations, (("owner_id", "owner"),)),
            "ownership_transfer": _Table(
                "transfer_id", transfers,
                (("registration_mark", "registration"), ("from_owner_id", "owner"),
                 ("to_owner_id", "owner")),
                extension=True,
            ),
        }
    if source == "theft":
        scrap = [
            {**row, "hulk_weight_kg": float(row["hulk_weight_kg"])} for row in corpus.scrappage
        ]
        return {
            "theft_report": _Table("fir_no", corpus.theft_reports),
            "scrappage": _Table("cert_no", scrap),
            "theft_investigation": _Table(
                "investigation_id", ctx.theft_investigation, (("fir_no", "theft_report"),),
                extension=True,
            ),
            "recovery_event": _Table(
                "recovery_id", ctx.recovery_event, (("fir_no", "theft_report"),), extension=True
            ),
            "scrap_inspection": _Table(
                "inspection_id", ctx.scrap_inspection, (("cert_no", "scrappage"),), extension=True
            ),
        }
    from sources.morth.schema import CONTEXT_COLLECTIONS, KEY_FIELD, REFERENCES

    return {
        "enforcement_case": _Table("case_ref", corpus.enforcement_cases),
        "challan": _Table("challan_no", corpus.challans),
        **{
            table: _Table(KEY_FIELD[table], getattr(ctx, table),
                          tuple(REFERENCES.get(table, {}).items()), extension=True)
            for table in CONTEXT_COLLECTIONS
        },
    }


def _matching(current: Row, wanted: Row) -> bool:
    return all(column in current and current[column] == value for column, value in wanted.items())


def _plan(
    tables: dict[str, _Table], read: ReadRow,
) -> tuple[list[tuple[str, Row]], ContextDataReport]:
    """Preflight every extension key. Only parents backed by the fixture can be reused."""
    fixture_rows = {
        table: {row[info.key]: row for row in info.rows} for table, info in tables.items()
    }
    trusted: dict[tuple[str, object], bool] = {}

    def parents_match(info: _Table, row: Row) -> bool:
        return all(parent_matches(parent, row[column]) for column, parent in info.parents)

    def parent_matches(table: str, key: object) -> bool:
        address = table, key
        if address not in trusted:
            info = tables[table]
            row = fixture_rows[table].get(key)
            # The extension parents have already been evaluated in order. Do not fall back
            # to accepting an existing child whose own ancestry has changed.
            current = read(table, info.key, row) if row is not None and not info.extension else None
            trusted[address] = (
                row is not None and current is not None and _matching(current, row)
                and parents_match(info, row)
            )
        return trusted[address]

    pending: list[tuple[str, Row]] = []
    existing = 0
    skipped = 0
    for table, info in tables.items():
        if not info.extension:
            continue
        for row in info.rows:
            key = row[info.key]
            old = read(table, info.key, row)
            if old is not None and not _matching(old, row):
                raise ContextDataError(
                    f"{table} {key!r}: Part C fixture key holds different data. "
                    "Existing rows preserved."
                )
            parents_valid = parents_match(info, row)
            trusted[table, key] = parents_valid
            if old is not None:
                existing += 1
            elif not parents_valid:
                skipped += 1
            else:
                pending.append((table, row))
    return pending, ContextDataReport(len(pending), existing, skipped)


def _add_sql(
    conn: Any, tables: dict[str, _Table], placeholder: str, *, lock_rows: bool = False,
) -> ContextDataReport:
    with closing(conn.cursor()) as cursor:
        def read(table: str, key: str, row: Row) -> Row | None:
            # Identifiers come only from the local fixture relation and column definitions.
            cursor.execute(
                f"SELECT {', '.join(row)} FROM {table} WHERE {key}={placeholder}"
                + (" FOR UPDATE" if lock_rows else ""),
                (row[key],),
            )
            found = cursor.fetchone()
            return None if found is None else dict(found)

        pending, report = _plan(tables, read)
        for table, row in pending:
            columns = ", ".join(row)
            slots = ", ".join(placeholder for _ in row)
            cursor.execute(f"INSERT INTO {table} ({columns}) VALUES ({slots})", tuple(row.values()))
    return report


def _write_json(path: Path, row: Row, *, replace: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".part-c-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(dict(row), handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        if replace:
            os.replace(name, path)
        else:
            os.link(name, path)  # publish a complete file and never overwrite a case or child
    finally:
        Path(name).unlink(missing_ok=True)


def _add_morth(store: Path, tables: dict[str, _Table]) -> ContextDataReport:
    from sources.morth.schema import (
        COLLECTIONS,
        CONTEXT_COLLECTIONS,
        KEY_FIELD,
        document_id,
        validate,
    )
    from sources.morth.store import MANIFEST_NAME, registry_lock

    manifest_path = store / MANIFEST_NAME
    if not manifest_path.is_file() or any(not (store / name).is_dir() for name in COLLECTIONS):
        raise ContextDataError("context-data requires an existing MoRTH store")

    def fixture_path(table: str, row: Row) -> Path:
        return store / table / f"{document_id(table, dict(row))}.json"

    def read(table: str, _key: str, row: Row) -> Row | None:
        path = fixture_path(table, row)
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        document = json.loads(raw)
        if not isinstance(document, dict):
            raise ContextDataError(f"{path.name}: expected a JSON object")
        return document

    with registry_lock(store):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict) or not isinstance(manifest.get("collections"), dict):
            raise ContextDataError("context-data requires an existing MoRTH collection manifest")
        collections = manifest["collections"]
        pending, report = _plan(tables, read)
        for table, row in pending:
            validate(table, dict(row))
        for table, row in pending:
            _write_json(fixture_path(table, row), row)
        changed = False
        for table in CONTEXT_COLLECTIONS:
            entry = {"count": len(list((store / table).glob("*.json"))),
                     "key_field": KEY_FIELD[table], "path": table}
            if collections.get(table) != entry:
                collections[table] = entry
                changed = True
        if changed:
            _write_json(manifest_path, manifest, replace=True)
        return report


def _add_sqlite(
    root: Path, source: str, settings: Settings, tables: dict[str, _Table],
) -> ContextDataReport:
    if source == "anpr":
        from sources.anpr.schema import apply_schema
        from sources.anpr.store import connect

        path = settings.anpr_file(root)
    else:
        from sources.theft.schema import apply_schema
        from sources.theft.store import connect

        path = settings.theft_file(root)
    if not path.is_file():
        raise ContextDataError(f"context-data requires an existing {source} store")
    with closing(connect(path, must_exist=True)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        apply_schema(conn)
        return _add_sql(conn, tables, "?")


def install_context_data(root: Path, source: str) -> ContextDataReport:
    """Migrate and populate only the chosen registry. Live wrappers must be stopped."""
    if source not in SOURCES:
        raise ContextDataError("context-data requires one registry name")
    settings = load_settings(root)
    tables = _tables(generate_corpus(), source)
    if source in {"anpr", "theft"}:
        return _add_sqlite(root, source, settings, tables)
    if source == "morth":
        return _add_morth(settings.morth_dir(root), tables)
    if source == "rto":
        from sources.rto.schema import apply_schema
        from sources.rto.store import connect

        with connect(settings) as conn:
            apply_schema(conn)
            return _add_sql(conn, tables, "%s", lock_rows=True)

    from sources.insurance.schema import apply_schema as insurance_schema
    from sources.insurance.store import connect as connect_insurance

    with closing(connect_insurance(settings)) as conn:
        # MariaDB DDL commits implicitly. Complete the additive schema migration before
        # starting the separate transaction that preflights and inserts fixture rows.
        insurance_schema(conn)
        conn.begin()
        try:
            report = _add_sql(conn, tables, "%s", lock_rows=True)
            conn.commit()
            return report
        except Exception:
            conn.rollback()
            raise

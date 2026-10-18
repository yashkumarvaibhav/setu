"""Explicit source-local demo installation. Never called on an existing-volume restart."""

from __future__ import annotations

from importlib import import_module
from pathlib import Path
from typing import Any

from sources.settings import load_settings

SOURCES = frozenset({"anpr", "insurance", "rto", "theft", "morth"})


class DemoConflict(ValueError):
    """A demo key already holds different data; preserve it and refuse installation."""


def install_demo(root: Path, source: str) -> int:
    if source not in SOURCES:
        raise ValueError("demo-data requires one registry name")
    # Generation opens no store. Only the selected owning adapter can write.
    from sources.generator.part_b import generate_part_b

    native = generate_part_b().datasets[source]
    adapter = import_module(f"sources.{source}.demo")
    return int(adapter.install(root, load_settings(root), native))


def append_sql(
    conn: Any,
    tables: dict[str, list[dict[str, Any]]],
    placeholder: str,
    *,
    for_update: bool = False,
) -> int:
    """Caller owns ONE connection and transaction. Preflight every key before inserts."""
    pending: list[tuple[str, tuple[object, ...]]] = []
    with_cursor = conn.cursor()
    try:
        for table, rows in tables.items():
            for row in rows:
                columns = tuple(row)
                key = columns[0]
                projection = ", ".join(columns)
                with_cursor.execute(
                    f"SELECT {projection} FROM {table} WHERE {key}={placeholder}"
                    + (" FOR UPDATE" if for_update else ""),
                    (row[key],),
                )
                old = with_cursor.fetchone()
                if old is not None:
                    if any(old[c] != row[c] for c in columns):
                        raise DemoConflict(f"{table}: demo key conflict; existing data preserved")
                else:
                    slots = ", ".join([placeholder] * len(columns))
                    pending.append(
                        (
                            f"INSERT INTO {table} ({projection}) VALUES ({slots})",
                            tuple(row[c] for c in columns),
                        )
                    )
        for statement, values in pending:
            with_cursor.execute(statement, values)
        return len(pending)
    finally:
        with_cursor.close()

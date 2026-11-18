"""Load this source's corpus slice into its PostgreSQL database (`SETU-0008`, `§4.3`, `§6.3`).

Reads only `rto` JSON. Writes only this source's database. Does not import another
source, does not split `owner_full_name`, and does not turn `registered_on` into text.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, TextIO

from sources.settings import Settings, load_settings

from .schema import (
    DATE_COLUMNS,
    FITNESS_COLUMNS,
    HYPOTHECATION_COLUMNS,
    OWNER_COLUMNS,
    OWNERSHIP_TRANSFER_COLUMNS,
    REGISTRATION_COLUMNS,
    apply_schema,
)
from .store import connect, ensure

CORPUS_RELATIVE = Path("var") / "corpus" / "rto"


class LoadError(RuntimeError):
    """The rto corpus slice is missing, malformed, or carries an unparsable date."""


@dataclass(frozen=True)
class LoadReport:
    owner: int
    registration: int
    fitness: int
    hypothecation: int
    ownership_transfer: int = 0


def app_root_from_this_file() -> Path:
    # src/sources/rto/load.py → rto → sources → src → app
    return Path(__file__).resolve().parents[3]


def load(*, settings: Settings, corpus_dir: Path) -> LoadReport:
    """Replace the four tables with this corpus slice. Idempotent."""
    owners = _read_array(corpus_dir / "owner.json")
    registrations = _read_array(corpus_dir / "registration.json")
    fitness = _read_array(corpus_dir / "fitness.json")
    hypothecation = _read_array(corpus_dir / "hypothecation.json")
    # Part C extension relation is optional: an older corpus slice loads with it empty.
    transfers_path = corpus_dir / "ownership_transfer.json"
    transfers = _read_array(transfers_path) if transfers_path.is_file() else []
    conn = connect(settings)
    try:
        apply_schema(conn)
        with conn.cursor() as cur:
            # Reverse of the insert order: the FKs point inward at `registration`,
            # which points at `owner`.
            cur.execute("DELETE FROM ownership_transfer")
            cur.execute("DELETE FROM hypothecation")
            cur.execute("DELETE FROM fitness")
            cur.execute("DELETE FROM registration")
            cur.execute("DELETE FROM owner")
            n_owner = _insert(cur, "owner", OWNER_COLUMNS, owners)
            n_registration = _insert(cur, "registration", REGISTRATION_COLUMNS, registrations)
            n_fitness = _insert(cur, "fitness", FITNESS_COLUMNS, fitness)
            n_hypothecation = _insert(cur, "hypothecation", HYPOTHECATION_COLUMNS, hypothecation)
            n_transfers = _insert(
                cur, "ownership_transfer", OWNERSHIP_TRANSFER_COLUMNS, transfers
            )
            # `owner_id` is SERIAL but the corpus supplies its own ids, so the
            # sequence is still at 1 after a load. Leave it past the highest id
            # or the next DEFAULT insert collides with a corpus row.
            cur.execute(
                "SELECT setval("
                "  pg_get_serial_sequence('owner', 'owner_id'),"
                "  COALESCE((SELECT MAX(owner_id) FROM owner), 1)"
                ")"
            )
        conn.commit()
        return LoadReport(
            owner=n_owner,
            registration=n_registration,
            fitness=n_fitness,
            hypothecation=n_hypothecation,
            ownership_transfer=n_transfers,
        )
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def load_app(app_root: Path, settings: Settings | None = None) -> LoadReport:
    """Load `var/corpus/rto` into the provisioned rto database."""
    cfg = settings if settings is not None else load_settings(app_root)
    ensure(cfg)
    return load(settings=cfg, corpus_dir=app_root / CORPUS_RELATIVE)


def _read_array(path: Path) -> list[dict[str, object]]:
    if not path.is_file():
        raise LoadError(f"rto corpus file missing: {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise LoadError(f"rto corpus file is not a JSON array: {path}")
    rows: list[dict[str, object]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise LoadError(f"{path} row {index} is not an object")
        rows.append(item)
    return rows


def _as_date(table: str, column: str, index: int, value: object) -> date | None:
    """`H3` — this source stores real DATEs, so the corpus string is parsed here.

    Letting PostgreSQL coerce the text would accept the same values but report a
    malformed one as a statement failure with no row number.
    """
    if value is None:
        return None
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise LoadError(f"{table} row {index} {column} is not a date string: {value!r}")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise LoadError(f"{table} row {index} {column} is not ISO-8601: {value!r}") from exc


def _insert(
    cur: Any,
    table: str,
    columns: tuple[str, ...],
    rows: Sequence[Mapping[str, object]],
) -> int:
    placeholders = ", ".join("%(" + name + ")s" for name in columns)
    col_sql = ", ".join(columns)
    date_columns = DATE_COLUMNS[table]
    payload: list[dict[str, object]] = []
    for index, row in enumerate(rows):
        try:
            record: dict[str, object] = {
                name: (row.get(name) if name in ("colour",) else row[name]) for name in columns
            }
        except KeyError as exc:
            raise LoadError(f"{table} row {index} missing {exc}") from exc
        for column in date_columns:
            record[column] = _as_date(table, column, index, record[column])
        payload.append(record)
    cur.executemany(
        f"INSERT INTO {table} ({col_sql}) VALUES ({placeholders})",
        payload,
    )
    return len(payload)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.sources.rto",
        description="Load the rto corpus slice into this source's PostgreSQL database.",
    )
    parser.add_argument("--root", type=Path, default=None, help=argparse.SUPPRESS)
    parser.add_argument(
        "--corpus",
        type=Path,
        default=None,
        help="directory holding owner.json, registration.json, fitness.json, hypothecation.json",
    )
    return parser


def main(argv: Sequence[str] | None = None, *, out: TextIO = sys.stdout) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    root = args.root.resolve() if args.root is not None else app_root_from_this_file()
    settings = load_settings(root)
    ensure(settings)
    corpus = args.corpus.resolve() if args.corpus is not None else root / CORPUS_RELATIVE
    report = load(settings=settings, corpus_dir=corpus)
    out.write(
        "rto loaded "
        f"owner={report.owner} "
        f"registration={report.registration} "
        f"fitness={report.fitness} "
        f"hypothecation={report.hypothecation} "
        f"ownership_transfer={report.ownership_transfer}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

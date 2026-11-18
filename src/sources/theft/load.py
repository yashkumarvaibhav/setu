"""Load this source's corpus slice into its SQLite file (`SETU-0009`, `§4.4`, `§6.3`).

Reads only the theft CSV files. Writes only the theft database. Does not import
another source and does not invent a foreign key between theft_report and scrappage.
"""

from __future__ import annotations

import argparse
import csv
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from sources.settings import Settings, load_settings

from .schema import (
    RECOVERY_EVENT_COLUMNS,
    SCRAP_INSPECTION_COLUMNS,
    SCRAPPAGE_COLUMNS,
    THEFT_INVESTIGATION_COLUMNS,
    THEFT_REPORT_COLUMNS,
    apply_schema,
)
from .store import connect, ensure

CORPUS_RELATIVE = Path("var") / "corpus" / "theft"


class LoadError(RuntimeError):
    """The theft corpus slice is missing or not a CSV table."""


@dataclass(frozen=True)
class LoadReport:
    theft_report: int
    scrappage: int
    theft_investigation: int = 0
    recovery_event: int = 0
    scrap_inspection: int = 0


def app_root_from_this_file() -> Path:
    # src/sources/theft/load.py → theft → sources → src → app
    return Path(__file__).resolve().parents[3]


def load(*, db_path: Path, corpus_dir: Path) -> LoadReport:
    """Replace the two tables with this corpus slice. Idempotent."""
    reports = _read_csv(corpus_dir / "theft_report.csv")
    scraps = [_coerce_scrappage(row) for row in _read_csv(corpus_dir / "scrappage.csv")]
    # Part C extension relations are optional: an older corpus slice loads with them empty.
    investigations = _read_optional_csv(corpus_dir / "theft_investigation.csv")
    recoveries = _read_optional_csv(corpus_dir / "recovery_event.csv")
    inspections = _read_optional_csv(corpus_dir / "scrap_inspection.csv")
    conn = connect(db_path)
    try:
        with conn:
            apply_schema(conn)
            conn.execute("DELETE FROM scrap_inspection")
            conn.execute("DELETE FROM recovery_event")
            conn.execute("DELETE FROM theft_investigation")
            conn.execute("DELETE FROM theft_report")
            conn.execute("DELETE FROM scrappage")
            n_reports = _insert(conn, "theft_report", THEFT_REPORT_COLUMNS, reports)
            n_scrap = _insert(conn, "scrappage", SCRAPPAGE_COLUMNS, scraps)
            n_investigations = _insert(
                conn, "theft_investigation", THEFT_INVESTIGATION_COLUMNS, investigations
            )
            n_recoveries = _insert(conn, "recovery_event", RECOVERY_EVENT_COLUMNS, recoveries)
            n_inspections = _insert(
                conn, "scrap_inspection", SCRAP_INSPECTION_COLUMNS, inspections
            )
        return LoadReport(
            theft_report=n_reports,
            scrappage=n_scrap,
            theft_investigation=n_investigations,
            recovery_event=n_recoveries,
            scrap_inspection=n_inspections,
        )
    finally:
        conn.close()


def load_app(app_root: Path, settings: Settings | None = None) -> LoadReport:
    """Load `var/corpus/theft` into the provisioned theft file."""
    cfg = settings if settings is not None else load_settings(app_root)
    ensure(app_root, cfg)
    return load(db_path=cfg.theft_file(app_root), corpus_dir=app_root / CORPUS_RELATIVE)


def _read_optional_csv(path: Path) -> list[dict[str, str]]:
    """A Part C extension file; absent in a corpus slice generated before Part C."""
    return _read_csv(path) if path.is_file() else []


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise LoadError(f"theft corpus file missing: {path}")
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise LoadError(f"theft corpus file has no header: {path}")
        return list(reader)


def _coerce_scrappage(row: Mapping[str, str]) -> dict[str, object]:
    payload: dict[str, object] = dict(row)
    raw = row.get("hulk_weight_kg", "")
    payload["hulk_weight_kg"] = float(raw) if raw != "" else None
    return payload


def _insert(
    conn: sqlite3.Connection,
    table: str,
    columns: tuple[str, ...],
    rows: Sequence[Mapping[str, object]],
) -> int:
    placeholders = ", ".join(":" + name for name in columns)
    col_sql = ", ".join(columns)
    payload: list[dict[str, object]] = []
    for index, row in enumerate(rows):
        try:
            payload.append({name: row[name] for name in columns})
        except KeyError as exc:
            raise LoadError(f"{table} row {index} missing {exc}") from exc
    conn.executemany(f"INSERT INTO {table} ({col_sql}) VALUES ({placeholders})", payload)
    return len(payload)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.sources.theft",
        description="Load the theft corpus slice into this source's SQLite file.",
    )
    parser.add_argument("--root", type=Path, default=None, help=argparse.SUPPRESS)
    parser.add_argument(
        "--corpus",
        type=Path,
        default=None,
        help="directory holding theft_report.csv and scrappage.csv",
    )
    return parser


def main(argv: Sequence[str] | None = None, *, out: TextIO = sys.stdout) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    root = args.root.resolve() if args.root is not None else app_root_from_this_file()
    settings = load_settings(root)
    corpus = args.corpus.resolve() if args.corpus is not None else root / CORPUS_RELATIVE
    report = load(db_path=settings.theft_file(root), corpus_dir=corpus)
    out.write(
        "theft loaded "
        f"theft_report={report.theft_report} "
        f"scrappage={report.scrappage} "
        f"theft_investigation={report.theft_investigation} "
        f"recovery_event={report.recovery_event} "
        f"scrap_inspection={report.scrap_inspection}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

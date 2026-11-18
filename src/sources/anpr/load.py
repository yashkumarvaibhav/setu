"""Load this source's corpus slice into its SQLite file (`SETU-0006`, `§4.1`, `§6.3`).

Reads only `anpr` JSON. Writes only the anpr database. Does not import another
source and does not normalize plates — they are stored as the corpus spelled them.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from sources.settings import Settings, load_settings

from .schema import (
    CAMERAS_COLUMNS,
    OBSERVED_VEHICLE_COLUMNS,
    PLATE_READS_COLUMNS,
    SPEED_VIOLATION_COLUMNS,
    VIOLATION_NOTICE_COLUMNS,
    apply_schema,
)
from .store import connect, ensure

CORPUS_RELATIVE = Path("var") / "corpus" / "anpr"


class LoadError(RuntimeError):
    """The anpr corpus slice is missing or not an object array."""


@dataclass(frozen=True)
class LoadReport:
    cameras: int
    plate_reads: int
    observed_vehicle: int
    speed_violation: int = 0
    violation_notice: int = 0


def app_root_from_this_file() -> Path:
    # src/sources/anpr/load.py → anpr → sources → src → app
    return Path(__file__).resolve().parents[3]


def load(*, db_path: Path, corpus_dir: Path) -> LoadReport:
    """Replace the three tables with this corpus slice. Idempotent."""
    cameras = _read_array(corpus_dir / "cameras.json")
    plate_reads = _read_array(corpus_dir / "plate_reads.json")
    observed = _read_array(corpus_dir / "observed_vehicle.json")
    # Part C extension relations are optional: an older corpus slice loads with them empty.
    violations = _read_optional_array(corpus_dir / "speed_violation.json")
    notices = _read_optional_array(corpus_dir / "violation_notice.json")
    conn = connect(db_path)
    try:
        with conn:
            apply_schema(conn)
            conn.execute("DELETE FROM anpr_image_versions")
            conn.execute("DELETE FROM violation_notice")
            conn.execute("DELETE FROM speed_violation")
            conn.execute("DELETE FROM observed_vehicle")
            conn.execute("DELETE FROM plate_reads")
            conn.execute("DELETE FROM cameras")
            n_cameras = _insert(conn, "cameras", CAMERAS_COLUMNS, cameras)
            n_reads = _insert(conn, "plate_reads", PLATE_READS_COLUMNS, plate_reads)
            n_observed = _insert(conn, "observed_vehicle", OBSERVED_VEHICLE_COLUMNS, observed)
            n_violations = _insert(conn, "speed_violation", SPEED_VIOLATION_COLUMNS, violations)
            n_notices = _insert(conn, "violation_notice", VIOLATION_NOTICE_COLUMNS, notices)
        return LoadReport(
            cameras=n_cameras,
            plate_reads=n_reads,
            observed_vehicle=n_observed,
            speed_violation=n_violations,
            violation_notice=n_notices,
        )
    finally:
        conn.close()


def load_app(app_root: Path, settings: Settings | None = None) -> LoadReport:
    """Load `var/corpus/anpr` into the provisioned anpr file."""
    cfg = settings if settings is not None else load_settings(app_root)
    ensure(app_root, cfg)
    return load(db_path=cfg.anpr_file(app_root), corpus_dir=app_root / CORPUS_RELATIVE)


def _read_optional_array(path: Path) -> list[dict[str, object]]:
    """A Part C extension file; absent in a corpus slice generated before Part C."""
    return _read_array(path) if path.is_file() else []


def _read_array(path: Path) -> list[dict[str, object]]:
    if not path.is_file():
        raise LoadError(f"anpr corpus file missing: {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise LoadError(f"anpr corpus file is not a JSON array: {path}")
    rows: list[dict[str, object]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise LoadError(f"{path} row {index} is not an object")
        rows.append(item)
    return rows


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
            payload.append(
                {
                    name: (row.get(name) if name in ("make_seen", "model_seen") else row[name])
                    for name in columns
                }
            )
        except KeyError as exc:
            raise LoadError(f"{table} row {index} missing {exc}") from exc
    conn.executemany(f"INSERT INTO {table} ({col_sql}) VALUES ({placeholders})", payload)
    return len(payload)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.sources.anpr",
        description="Load the anpr corpus slice into this source's SQLite file.",
    )
    parser.add_argument("--root", type=Path, default=None, help=argparse.SUPPRESS)
    parser.add_argument(
        "--corpus",
        type=Path,
        default=None,
        help="directory holding cameras.json, plate_reads.json, observed_vehicle.json",
    )
    return parser


def main(argv: Sequence[str] | None = None, *, out: TextIO = sys.stdout) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    root = args.root.resolve() if args.root is not None else app_root_from_this_file()
    settings = load_settings(root)
    corpus = args.corpus.resolve() if args.corpus is not None else root / CORPUS_RELATIVE
    report = load(db_path=settings.anpr_file(root), corpus_dir=corpus)
    out.write(
        "anpr loaded "
        f"cameras={report.cameras} "
        f"plate_reads={report.plate_reads} "
        f"observed_vehicle={report.observed_vehicle}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Load this source's corpus slice into its MariaDB database (`SETU-0007`, `§4.2`, `§6.3`).

Reads only `insurance` JSON. Writes only this source's database. Does not import
another source and does not turn `start_dt`/`end_dt` into DATE.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

from sources.settings import Settings, load_settings

from .schema import (
    CLAIM_ASSESSMENT_COLUMNS,
    CLAIM_COLUMNS,
    INSURER_COLUMNS,
    POLICY_COLUMNS,
    SURVEYOR_COLUMNS,
    apply_schema,
)
from .store import connect, ensure

CORPUS_RELATIVE = Path("var") / "corpus" / "insurance"


class LoadError(RuntimeError):
    """The insurance corpus slice is missing or not an object array."""


@dataclass(frozen=True)
class LoadReport:
    insurer: int
    policy: int
    claim: int
    surveyor: int = 0
    claim_assessment: int = 0


def app_root_from_this_file() -> Path:
    # src/sources/insurance/load.py → insurance → sources → src → app
    return Path(__file__).resolve().parents[3]


def load(*, settings: Settings, corpus_dir: Path) -> LoadReport:
    """Replace the three tables with this corpus slice. Idempotent."""
    insurers = _read_array(corpus_dir / "insurer.json")
    policies = _read_array(corpus_dir / "policy.json")
    claims = _read_array(corpus_dir / "claim.json")
    # Part C extension relations are optional: an older corpus slice loads with them empty.
    surveyors = _read_optional_array(corpus_dir / "surveyor.json")
    assessments = _read_optional_array(corpus_dir / "claim_assessment.json")
    conn = connect(settings)
    try:
        apply_schema(conn)
        with conn.cursor() as cur:
            cur.execute("DELETE FROM claim_assessment")
            cur.execute("DELETE FROM surveyor")
            cur.execute("DELETE FROM claim")
            cur.execute("DELETE FROM policy")
            cur.execute("DELETE FROM insurer")
            n_insurer = _insert(cur, "insurer", INSURER_COLUMNS, insurers)
            n_policy = _insert(cur, "policy", POLICY_COLUMNS, policies)
            n_claim = _insert(cur, "claim", CLAIM_COLUMNS, claims)
            n_surveyor = _insert(cur, "surveyor", SURVEYOR_COLUMNS, surveyors)
            n_assessment = _insert(
                cur, "claim_assessment", CLAIM_ASSESSMENT_COLUMNS, assessments
            )
        conn.commit()
        return LoadReport(
            insurer=n_insurer,
            policy=n_policy,
            claim=n_claim,
            surveyor=n_surveyor,
            claim_assessment=n_assessment,
        )
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def load_app(app_root: Path, settings: Settings | None = None) -> LoadReport:
    """Load `var/corpus/insurance` into the provisioned insurance database."""
    cfg = settings if settings is not None else load_settings(app_root)
    ensure(cfg)
    return load(settings=cfg, corpus_dir=app_root / CORPUS_RELATIVE)


def _read_optional_array(path: Path) -> list[dict[str, object]]:
    """A Part C extension file; absent in a corpus slice generated before Part C."""
    return _read_array(path) if path.is_file() else []


def _read_array(path: Path) -> list[dict[str, object]]:
    if not path.is_file():
        raise LoadError(f"insurance corpus file missing: {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise LoadError(f"insurance corpus file is not a JSON array: {path}")
    rows: list[dict[str, object]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise LoadError(f"{path} row {index} is not an object")
        rows.append(item)
    return rows


def _insert(
    cur: Any,
    table: str,
    columns: tuple[str, ...],
    rows: Sequence[Mapping[str, object]],
) -> int:
    placeholders = ", ".join("%(" + name + ")s" for name in columns)
    col_sql = ", ".join(columns)
    payload: list[dict[str, object]] = []
    for index, row in enumerate(rows):
        try:
            payload.append({name: row[name] for name in columns})
        except KeyError as exc:
            raise LoadError(f"{table} row {index} missing {exc}") from exc
    cur.executemany(
        f"INSERT INTO {table} ({col_sql}) VALUES ({placeholders})",
        payload,
    )
    return len(payload)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.sources.insurance",
        description="Load the insurance corpus slice into this source's MariaDB database.",
    )
    parser.add_argument("--root", type=Path, default=None, help=argparse.SUPPRESS)
    parser.add_argument(
        "--corpus",
        type=Path,
        default=None,
        help="directory holding insurer.json, policy.json, claim.json",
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
        "insurance loaded "
        f"insurer={report.insurer} "
        f"policy={report.policy} "
        f"claim={report.claim} "
        f"surveyor={report.surveyor} "
        f"claim_assessment={report.claim_assessment}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Create, destroy and reset the five isolated stores (`SETU-0004`, `§4`, `§6.3`).

No schema and no data yet — this is the ground the P01 loaders stand on.
Teardown is `docker compose -p setu down -v` plus the two SQLite files and the
morth directory. It never issues an un-scoped docker command.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TextIO

# `uv run python -m src.sources.provision` puts `app/` on sys.path, not `src/`.
# The path must be fixed before first-party imports; E402 is the cost of the
# owner-check command working without a wrapper (bin/setu already sets PYTHONPATH).
_SRC = Path(__file__).resolve().parents[1]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from manage.engines import engines_destroy, engines_up  # noqa: E402
from sources.anpr import store as anpr_store  # noqa: E402
from sources.insurance import store as insurance_store  # noqa: E402
from sources.morth import store as morth_store  # noqa: E402
from sources.rto import store as rto_store  # noqa: E402
from sources.settings import Settings, ensure_env_file, load_settings  # noqa: E402
from sources.theft import store as theft_store  # noqa: E402

StoreName = Literal["rto", "insurance", "anpr", "theft", "morth"]
Outcome = Literal["created", "already_present"]

RESET_DESTROYS = (
    "reset destroys: PostgreSQL database and role setu_rto, MariaDB database and "
    "user setu_insurance, var/db/anpr.sqlite, var/db/theft.sqlite, and var/db/morth/."
)
RESET_SPARES = (
    "reset does not touch: var/correspondences/, var/matview.sqlite, "
    "or any container or volume outside compose project setu."
)


@dataclass(frozen=True)
class StoreReport:
    name: StoreName
    outcome: Outcome
    engine: str
    location: str


def app_root_from_this_file() -> Path:
    # src/sources/provision.py → sources → src → app
    return Path(__file__).resolve().parents[2]


def provision(app_root: Path | None = None) -> tuple[StoreReport, ...]:
    """Bring engines up and ensure all five stores exist. Idempotent."""
    root = app_root if app_root is not None else app_root_from_this_file()
    ensure_env_file(root)
    settings = load_settings(root)
    engines_up(root)
    reports = (
        StoreReport(
            "rto",
            rto_store.ensure(settings),
            "postgresql",
            f"{settings.rto_database}@{settings.pg_host}:{settings.pg_port}",
        ),
        StoreReport(
            "insurance",
            insurance_store.ensure(settings),
            "mariadb",
            f"{settings.insurance_database}@{settings.mariadb_host}:{settings.mariadb_port}",
        ),
        StoreReport(
            "anpr",
            anpr_store.ensure(root, settings),
            "sqlite",
            settings.anpr_relpath,
        ),
        StoreReport(
            "theft",
            theft_store.ensure(root, settings),
            "sqlite",
            settings.theft_relpath,
        ),
        StoreReport(
            "morth",
            morth_store.ensure(root, settings),
            "filesystem",
            settings.morth_relpath,
        ),
    )
    return reports


def drop_logical_stores(settings: Settings, app_root: Path) -> None:
    """Remove the five Setu databases/files. Leaves unrelated databases on the engines."""
    rto_store.drop(settings)
    insurance_store.drop(settings)
    anpr_store.drop(app_root, settings)
    theft_store.drop(app_root, settings)
    morth_store.drop(app_root, settings)


def teardown(app_root: Path | None = None) -> None:
    """Remove the five Setu stores, then `docker compose -p setu down -v`."""
    root = app_root if app_root is not None else app_root_from_this_file()
    ensure_env_file(root)
    settings = load_settings(root)
    try:
        drop_logical_stores(settings, root)
    except Exception:
        # Engines may already be down; files and compose destroy still run.
        anpr_store.drop(root, settings)
        theft_store.drop(root, settings)
        morth_store.drop(root, settings)
    engines_destroy(root)


def reset(app_root: Path | None = None) -> tuple[StoreReport, ...]:
    """Destroy the five stores and recreate them. Spares correspondences and the matview."""
    root = app_root if app_root is not None else app_root_from_this_file()
    teardown(root)
    return provision(root)


def format_reports(reports: Sequence[StoreReport]) -> str:
    lines = [f"{'STORE':<12} {'STATE':<18} {'ENGINE':<12} LOCATION"]
    for item in reports:
        lines.append(
            f"{item.name:<12} {item.outcome:<18} {item.engine:<12} {item.location}"
        )
    created = sum(1 for item in reports if item.outcome == "created")
    present = sum(1 for item in reports if item.outcome == "already_present")
    if created and not present:
        lines.append("five stores created")
    elif present and not created:
        lines.append("five already present")
    else:
        lines.append(f"{created} created, {present} already present")
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.sources.provision",
        description="Create, destroy or reset Setu's five isolated stores.",
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=("provision", "teardown", "reset"),
        default="provision",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="destroy then recreate the five stores (same as the reset command)",
    )
    parser.add_argument("--root", type=Path, default=None, help=argparse.SUPPRESS)
    return parser


def main(argv: Sequence[str] | None = None, *, out: TextIO = sys.stdout) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    root = args.root.resolve() if args.root is not None else app_root_from_this_file()
    command = "reset" if args.reset else args.command
    if command == "teardown":
        teardown(root)
        out.write("teardown complete (compose project setu down -v)\n")
        return 0
    if command == "reset":
        out.write(RESET_DESTROYS + "\n")
        out.write(RESET_SPARES + "\n")
        reports = reset(root)
        out.write(format_reports(reports))
        return 0
    reports = provision(root)
    out.write(format_reports(reports))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

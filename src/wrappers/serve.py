"""`python -m wrappers.serve <source>` — run one wrapper (`SETU-0013`..`SETU-0017`).

One entry point rather than five, because the only thing that differs between them is
which :class:`WrapperSource` is built and which port it binds. `config/services.toml`
owns the ports and the wire formats; this module reads the source implementation and
serves it through :func:`wrappers.framework.create_app`.

A source is registered here by name. That registry is the only cross-source thing in the
wrapper layer, and it is a *dispatch table of constructors* — importing one entry does not
open another's store, and no wrapper module imports another.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TextIO

import uvicorn
from fastapi import FastAPI

from common.vocabulary import WireFormat

from .framework import create_app
from .source import WrapperSource

DEFAULT_BIND = "127.0.0.1"


def app_root_from_this_file() -> Path:
    # src/wrappers/serve.py → wrappers → src → app
    return Path(__file__).resolve().parents[2]


def _anpr(app_root: Path) -> WrapperSource:
    from .anpr import AnprSource

    return AnprSource(app_root)


def _insurance(app_root: Path) -> WrapperSource:
    from .insurance import InsuranceSource

    return InsuranceSource(app_root)


def _morth(app_root: Path) -> WrapperSource:
    from .morth import MorthSource

    return MorthSource(app_root)


def _theft(app_root: Path) -> WrapperSource:
    from .theft import TheftSource

    return TheftSource(app_root)


def _rto(app_root: Path) -> WrapperSource:
    from .rto import RtoSource

    return RtoSource(app_root)


BUILDERS: dict[str, tuple[Callable[[Path], WrapperSource], WireFormat, int]] = {
    "anpr": (_anpr, WireFormat.JSON, 7101),
    "insurance": (_insurance, WireFormat.XML, 7102),
    "rto": (_rto, WireFormat.JSON, 7103),
    "theft": (_theft, WireFormat.CSV, 7104),
    "morth": (_morth, WireFormat.JSON, 7105),
}
"""source id → (constructor, wire format, port). All five are registered.

Each entry imports its wrapper inside the function, so listing the registry does not
import five modules and open nothing — and so one source failing to import cannot stop
another from serving."""


def build(source_id: str, app_root: Path) -> FastAPI:
    """The application for one source, ready to serve."""
    if source_id not in BUILDERS:
        raise KeyError(
            f"no wrapper registered for {source_id!r}; known: {sorted(BUILDERS)}"
        )
    if source_id == "morth":
        # `morth` alone also serves the `§17.3` write, so it builds its own application
        # (the extra route lives with the source that has it, not in the shared
        # framework where four wrappers would carry a route they must refuse).
        from .morth import build_app

        return build_app(app_root)
    make, wire_format, _port = BUILDERS[source_id]
    return create_app(make(app_root), wire_format)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m wrappers.serve",
        description="Serve one §4.7 source wrapper.",
    )
    parser.add_argument("source", help=f"one of: {', '.join(sorted(BUILDERS))}")
    parser.add_argument("--port", type=int, default=None, help="override the assigned port")
    parser.add_argument("--host", default=DEFAULT_BIND, help=argparse.SUPPRESS)
    parser.add_argument("--root", type=Path, default=None, help=argparse.SUPPRESS)
    return parser


def main(argv: Sequence[str] | None = None, *, err: TextIO = sys.stderr) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    if args.source not in BUILDERS:
        err.write(f"unknown source {args.source!r}; known: {', '.join(sorted(BUILDERS))}\n")
        return 2
    root = args.root.resolve() if args.root is not None else app_root_from_this_file()
    _make, _wire, assigned = BUILDERS[args.source]
    uvicorn.run(
        build(args.source, root),
        host=args.host,
        port=args.port if args.port is not None else assigned,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

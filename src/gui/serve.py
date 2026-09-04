"""`python -m gui.serve` — bind the GUI on :7200 (`SETU-0038`)."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from typing import TextIO

import uvicorn

from .app import create_app

DEFAULT_BIND = "127.0.0.1"
DEFAULT_PORT = 7200


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m gui.serve",
        description="Serve the Setu operator GUI.",
    )
    parser.add_argument("--name", default="gui")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--host", default=DEFAULT_BIND, help=argparse.SUPPRESS)
    return parser


def main(argv: Sequence[str] | None = None, *, err: TextIO = sys.stderr) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    if args.name != "gui":
        err.write(f"this process is the gui, not {args.name!r}\n")
        return 2
    uvicorn.run(
        create_app(),
        host=args.host,
        port=args.port,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

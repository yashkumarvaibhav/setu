"""`python -m mediator.serve` — bind the mediator on :7100 (`SETU-0025`)."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

import uvicorn

from .app import create_app

DEFAULT_BIND = "127.0.0.1"
DEFAULT_PORT = 7100


def app_root_from_this_file() -> Path:
    return Path(__file__).resolve().parents[2]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m mediator.serve",
        description="Serve the Setu mediator (match review API, §8.3).",
    )
    parser.add_argument("--name", default="mediator")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--host", default=DEFAULT_BIND, help=argparse.SUPPRESS)
    parser.add_argument("--root", type=Path, default=None, help=argparse.SUPPRESS)
    return parser


def main(argv: Sequence[str] | None = None, *, err: TextIO = sys.stderr) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    if args.name != "mediator":
        err.write(f"this process is the mediator, not {args.name!r}\n")
        return 2
    root = args.root.resolve() if args.root is not None else app_root_from_this_file()
    uvicorn.run(
        create_app(root),
        host=args.host,
        port=args.port,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

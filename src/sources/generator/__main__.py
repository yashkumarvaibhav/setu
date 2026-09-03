"""`python -m src.sources.generator --out var/corpus` (`SETU-0005` owner check)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .build import emit_corpus, scale_line
from .catalog import SEED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.sources.generator",
        description="Emit the five isolated synthetic datasets and fixtures.json.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="directory to write (replaced if it already exists)",
    )
    args = parser.parse_args(argv)
    fixtures = emit_corpus(args.out)
    sys.stdout.write(f"seed={SEED} wrote {args.out} {scale_line(fixtures)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

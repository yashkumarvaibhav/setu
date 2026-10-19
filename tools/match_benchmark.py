#!/usr/bin/env python3
"""SETU-0068 matching benchmark: verify, validate+freeze, test once, dense, publish, reproduce.

    uv run python tools/match_benchmark.py verify
    uv run python tools/match_benchmark.py validate      # sweep, select, freeze
    uv run python tools/match_benchmark.py test          # held-out split, exactly once
    uv run python tools/match_benchmark.py dense         # ZZ0AAA0001 at the frozen threshold
    uv run python tools/match_benchmark.py publish       # docs/part-b/match-evidence.json
    uv run python tools/match_benchmark.py reproduce --out var/match-repro

Offline only: reads benchmarks/ labels, so it is absent from the runtime image.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tools")]

from matchbench import corpus, publish, run  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "command", choices=("verify", "validate", "test", "dense", "publish", "reproduce")
    )
    parser.add_argument("--out", type=Path, default=run.RESULTS)
    parser.add_argument(
        "--no-ocr", action="store_true", help="skip the OCR arm (mark it run locally)"
    )
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument(
        "--rerun-ocr",
        action="store_true",
        help="reproduce only: re-run Tesseract instead of reusing the committed raw OCR",
    )
    parser.add_argument(
        "--dry-run",
        type=Path,
        default=None,
        help="test command only: run the test-phase code on VALIDATION into this directory",
    )
    args = parser.parse_args(argv)
    out: Path = args.out
    if args.command == "verify":
        report = corpus.verify(ROOT)
        print(json.dumps({c["name"]: c["ok"] for c in report["checks"]}, indent=2))
        print(json.dumps(report["counts"], indent=2))
    elif args.command == "validate":
        frozen = run.validate(out, ocr=not args.no_ocr)
        print(json.dumps({k: frozen[k] for k in ("method", "policy", "threshold", "deciding")}))
        print(frozen["rationale"])
    elif args.command == "test":
        report = run.test(out, ocr=not args.no_ocr, dry_run=args.dry_run)
        print(json.dumps(report["separation"], indent=2))
    elif args.command == "dense":
        print(json.dumps(run.dense(out, rounds=args.rounds)["configs"], indent=2))
    elif args.command == "publish":
        path = publish.publish(out, ROOT / "docs/part-b/match-evidence.json")
        print(path)
    else:
        if out == run.RESULTS:
            parser.error("reproduce needs --out pointing at a new, empty directory")
        report = publish.reproduce(out, ocr=not args.no_ocr, rerun_ocr=args.rerun_ocr)
        print(json.dumps(report, indent=2))
        return 0 if report["match"] else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

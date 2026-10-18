#!/usr/bin/env python3
"""Offline fixture generation/inspection; intentionally absent from the runtime image."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sources.generator.part_b_artifacts import emit_offline, inspect_fixture  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("generate", "inspect"))
    parser.add_argument("fixture", nargs="?")
    parser.add_argument("--out", type=Path, default=ROOT / "benchmarks/part-b/v1")
    args = parser.parse_args()
    if args.command == "generate":
        manifest = emit_offline(args.out)
        print(
            json.dumps(
                {
                    "version": manifest["version"],
                    "seed": manifest["seed"],
                    "entities": len(manifest["entities"]),
                    "native_hash": manifest["native_hash"],
                },
                indent=2,
            )
        )
    elif not args.fixture:
        parser.error("inspect requires a FIXTURE_B_ name")
    else:
        print(json.dumps(inspect_fixture(args.out, args.fixture), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

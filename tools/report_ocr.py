#!/usr/bin/env python3
"""Summarise retained validation reads with the frozen hypothesis ordering."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import subprocess
from pathlib import Path

from ocr.models import VERSION, Hypothesis
from ocr.pipeline import order_hypotheses
from sources.generator.part_b import _distance
from sources.generator.plate_images import LEVELS


def summarise(directory: Path) -> dict:
    rows = json.loads((directory / "raw.json").read_text())
    hashes = {
        str(p): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(Path("src/ocr").glob("*.py"))
    }
    for r in rows:
        hs = order_hypotheses([Hypothesis.model_validate(h) for h in r["result"]["hypotheses"]])
        r["result"]["hypotheses"] = [h.model_dump(mode="json") for h in hs]
        after = list(dict.fromkeys(h.text for h in hs))
        r["after"] = after
        r["after_top1"] = bool(after and after[0] == r["truth"])
        r["after_top5"] = r["truth"] in after[:5]
        r["after_any"] = r["truth"] in after
        # This oracle box exists only in this offline report, never in runtime OCR.
        if r["recipe"]["scene"]:
            w = {"clean": 360, "mild": 360, "moderate": 310, "hard": 250, "severe": 155}[r["level"]]
            x = 480 - w // 2 + r["read_id"] % 23
            y = 326 + r["read_id"] % 13
            target = (x, y, w, w * 136 // 640)
        else:
            target = (0, 0, 640, 136)
        a, b, c, d = target
        best = 0
        for region in r["result"]["regions"]:
            x, y, w, h = region["box"]
            inter = max(0, min(x + w, a + c) - max(x, a)) * max(0, min(y + h, b + d) - max(y, b))
            best = max(best, inter / (w * h + c * d - inter))
        r["localisation_iou"] = best
        r["localisation_success"] = best >= 0.5
        r["manual_fallback_used"] = False
        # Character accuracy also credits partial reads. Whole-plate window recall
        # above intentionally retains the earlier image-v1 definition.
        strings = r["before"] + [
            "".join(c for c in s.upper() if c.isascii() and c.isalnum())
            for s in r["full_raw"].values()
        ]
        r["before_character_accuracy"] = max(
            0,
            1
            - min((_distance(r["truth"], s) for s in strings), default=len(r["truth"]))
            / len(r["truth"]),
        )
    summary = {
        "version": VERSION,
        "engine": subprocess.check_output(["tesseract", "--version"], text=True).splitlines()[0],
        "split": "validation only; same 30 vehicle entities across five levels; no held-out OCR",
        "source_sha256": hashes,
        "config_sha256": hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest(),
        "ranking": "soft common shape, region-local votes, confidence, stable region/variant/text",
        "latency": (
            "worker-inclusive wall ms; baseline full-frame three calls; descriptive local timings"
        ),
        "metric": (
            "whole-plate top1, exact expected string in first 5 distinct hypotheses; "
            "no character rewriting"
        ),
        "ranking_recomputed": (
            "frozen ordering applied to all retained TSV-derived hypotheses on validation"
        ),
        "levels": {},
    }
    for level in LEVELS:
        group = [r for r in rows if r["level"] == level]
        assert len(group) == 30
        times = sorted(r["result"]["elapsed_ms"] for r in group)
        summary["levels"][level] = {
            "n": len(group),
            **{
                k: sum(r[k] for r in group)
                for k in (
                    "before_top1",
                    "before_top5",
                    "before_any",
                    "after_top1",
                    "after_top5",
                    "after_any",
                    "localisation_success",
                    "manual_fallback_used",
                )
            },
            "before_character_accuracy": statistics.mean(
                r["before_character_accuracy"] for r in group
            ),
            "after_character_accuracy": statistics.mean(
                1
                - min((_distance(r["truth"], s) for s in r["after"]), default=len(r["truth"]))
                / len(r["truth"])
                for r in group
            ),
            "before_p50_ms": statistics.median(r["before_ms"] for r in group),
            "after_p50_ms": statistics.median(times),
            "after_p95_ms": times[math.ceil(0.95 * len(times)) - 1],
            "after_max_ms": max(times),
            "budget_hits": sum(r["result"]["budget_hit"] for r in group),
            "no_region": sum(not r["result"]["regions"] for r in group),
        }
    (directory / "raw.json").write_text(json.dumps(rows, indent=2) + "\n")
    (directory / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def main():
    p = argparse.ArgumentParser()
    p.add_argument("directory", type=Path)
    args = p.parse_args()
    print(json.dumps(summarise(args.directory), indent=2))


if __name__ == "__main__":
    main()
